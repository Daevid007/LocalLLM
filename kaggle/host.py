"""Bring the model host up. Runs on Kaggle or Colab; the notebook just calls main().

Secrets are never in this repo. Set them as Kaggle Secrets (Add-ons > Secrets),
Colab Secrets, or plain env vars:

    NGROK_TOKEN    ngrok authtoken
    PROXY_TOKEN    bearer token every client uses -- choose once, keep it
    NGROK_DOMAIN   reserved ngrok domain, without https://
    MODEL          ollama model tag, e.g. qwen3.8:27b-q4_K_M
    HOST_TTL_HOURS optional, read by auth_proxy, defaults to 11

On Kaggle a secret is attached per notebook, not per account: a notebook sees the
secrets that existed when it was created, but a secret created later must be ticked
for it under Add-ons > Secrets. A missing one is reported with the list of those this
notebook can see, so you know which to tick.
"""
import functools
import importlib
import json
import os
import pathlib
import subprocess
import sys
import time

PROXY_PORT = 11435
INPUT_DIR = pathlib.Path("/kaggle/input")  # patched in tests
SECRETS = ("NGROK_TOKEN", "PROXY_TOKEN", "NGROK_DOMAIN", "MODEL")

# Tuned on a Kaggle T4x2 session: q8_0 KV cache and flash attention buy context,
# one model and one request at a time keep it resident instead of thrashing.
OLLAMA_ENV = {
    "OLLAMA_HOST": "0.0.0.0:11434",
    "OLLAMA_ORIGINS": "*",
    "OLLAMA_CONTEXT_LENGTH": "49152",
    "OLLAMA_NUM_PARALLEL": "1",
    "OLLAMA_KEEP_ALIVE": "30m",
    "OLLAMA_KV_CACHE_TYPE": "q8_0",
    "OLLAMA_FLASH_ATTENTION": "1",
    "OLLAMA_MAX_LOADED_MODELS": "1",
}


def workdir() -> pathlib.Path:
    """Where this platform lets us write."""
    for candidate in ("/kaggle/working", "/content"):
        if pathlib.Path(candidate).is_dir():
            return pathlib.Path(candidate)
    return pathlib.Path.home() / ".localllm"


def stop_file() -> pathlib.Path:
    return workdir() / "STOP"


def _clean(value: str | None) -> str | None:
    """Strip quotes and whitespace off a secret.

    Values pasted into a secrets UI routinely arrive wrapped in quotes. A single
    trailing double-quote on NGROK_DOMAIN turned the free static domain into a
    hostname ngrok did not recognise, and it answered "only paid plans may create
    endpoints with custom hostnames" -- which sends you looking in entirely the
    wrong place.
    """
    if not value:
        return None
    return value.strip().strip("\"'").strip() or None


@functools.lru_cache(maxsize=1)
def read_secrets() -> dict[str, str | None]:
    """Every secret, read once, with one client.

    Kaggle's UserSecretsClient does not survive being rebuilt and re-queried --
    a second pass returns nothing for secrets that read fine on the first. So
    read them all together and cache, or the diagnostics lie.
    """
    values: dict[str, str | None] = {n: os.environ.get(n) or None for n in SECRETS}
    for source in (_kaggle_secrets, _dataset_secrets, _colab_secrets):
        wanted = [n for n, v in values.items() if not v]
        if not wanted:
            break
        values.update(source(wanted))
    return {name: _clean(value) for name, value in values.items()}


def _kaggle_secrets(names: list[str]) -> dict[str, str | None]:
    try:
        from kaggle_secrets import UserSecretsClient
        client = UserSecretsClient()
    except Exception:
        return {}
    out: dict[str, str | None] = {}
    for name in names:
        try:
            out[name] = client.get_secret(name) or None
        except Exception:
            out[name] = None
    return out


def _dataset_secrets(names: list[str]) -> dict[str, str | None]:
    """Read an attached private dataset's secrets.json.

    Kaggle Secrets cannot survive `kernels push`: the save-kernel request has no
    field for them, so a pushed notebook comes back with none attached and someone
    has to reattach in the UI. That makes a headless start impossible. A dataset
    attached through `dataset_sources` in kernel-metadata.json is part of what push
    sends, so it does survive -- which is the whole point of this source.
    """
    out: dict[str, str | None] = {}
    for path in sorted(INPUT_DIR.glob("*/secrets.json")):
        try:
            data = json.loads(path.read_text())
        except Exception as exc:
            print(f"ignoring {path}: {exc}", flush=True)
            continue
        for name in names:
            if not out.get(name) and data.get(name):
                out[name] = data[name]
    return out


def _colab_secrets(names: list[str]) -> dict[str, str | None]:
    try:
        from google.colab import userdata
    except Exception:
        return {}
    out: dict[str, str | None] = {}
    for name in names:
        try:
            out[name] = userdata.get(name) or None
        except Exception:
            out[name] = None
    return out


class MissingSecret(RuntimeError):
    """Raised, not sys.exit'd: IPython's %run swallows SystemExit, so an exit here
    let the notebook sail past a fatal failure and report an unrelated error from a
    later cell instead."""


def get_secret(name: str) -> str:
    values = read_secrets()
    if values.get(name):
        return values[name]  # type: ignore[return-value]
    # Name what IS readable: on Kaggle the fix is ticking this secret for this
    # notebook, and knowing which others it already sees makes that unambiguous.
    have = [n for n, v in values.items() if v]
    raise MissingSecret(
        f"missing secret {name}\n"
        f"  this notebook can read: {', '.join(have) or '(none)'}\n"
        f"  fix: open the notebook > Add-ons > Secrets and tick {name} "
        f"(or export {name}=...)")


def install() -> None:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                    "fastapi", "uvicorn", "httpx", "pyngrok"], check=True)
    if not subprocess.run(["which", "ollama"], capture_output=True).stdout:
        subprocess.run("apt-get install -y -qq zstd", shell=True, check=True)
        subprocess.run("curl -fsSL https://ollama.com/install.sh | sh",
                       shell=True, check=True)


def main() -> str:
    # Secrets first: a missing one should fail in seconds, before we spend a
    # minute installing and several more pulling a model.
    # All four, because a silent fallback would mean benchmarking a different
    # model than the one you think is loaded.
    ngrok_token = get_secret("NGROK_TOKEN")
    proxy_token = get_secret("PROXY_TOKEN")
    domain = (get_secret("NGROK_DOMAIN")
              .removeprefix("https://").removeprefix("http://").rstrip("/"))
    model = get_secret("MODEL")

    workdir().mkdir(parents=True, exist_ok=True)
    stop_file().unlink(missing_ok=True)
    install()

    # Only now: install() is what puts pyngrok on the path.
    importlib.invalidate_caches()
    from pyngrok import ngrok

    for pattern in ("ollama serve", "auth_proxy"):
        subprocess.run(["pkill", "-f", pattern])
    ngrok.kill()
    time.sleep(2)

    # No OLLAMA_MODELS override: the default cache is on fast local disk, while
    # /kaggle/working is size-capped and gets saved as notebook output.
    env = {**os.environ, **OLLAMA_ENV}
    subprocess.Popen(["ollama", "serve"], env=env,
                     stdout=open("/tmp/ollama.log", "w"), stderr=subprocess.STDOUT)
    time.sleep(5)
    pull = subprocess.run(["ollama", "pull", model], env=env,
                          capture_output=True, text=True)
    if pull.returncode != 0:
        raise RuntimeError(f"ollama pull {model} failed:\n{pull.stderr[-1000:]}")

    proxy_env = {**os.environ,
                 "PROXY_TOKEN": proxy_token,
                 "STOP_FILE": str(stop_file())}
    subprocess.Popen(["uvicorn", "auth_proxy:app", "--host", "0.0.0.0",
                      "--port", str(PROXY_PORT)],
                     cwd=str(pathlib.Path(__file__).parent), env=proxy_env,
                     stdout=open("/tmp/proxy.log", "w"), stderr=subprocess.STDOUT)
    time.sleep(4)

    ngrok.set_auth_token(ngrok_token)
    # ngrok replaced agent "tunnels" with "endpoints": `domain` and `host_header`
    # collapsed into one `url`. pyngrok installs whatever agent is current, so
    # accept either schema instead of pinning a version. host_header is not needed
    # in the new form -- auth_proxy already strips Host before forwarding.
    try:
        tunnel = ngrok.connect(PROXY_PORT, "http", url=f"https://{domain}")
    except Exception as exc:
        print(f"endpoint-style tunnel refused ({exc});\ntrying the legacy domain form",
              flush=True)
        tunnel = ngrok.connect(PROXY_PORT, "http", domain=domain,
                               host_header=f"localhost:{PROXY_PORT}")
    print(f"up: {tunnel.public_url}  model={model}")
    return tunnel.public_url


def wait() -> None:
    """Block so the kernel stays alive. Needed for `kaggle kernels push`, which
    ends the session as soon as the notebook's last cell returns."""
    print(f"serving — touch {stop_file()} or POST /admin/shutdown to stop")
    while not stop_file().exists():
        if not subprocess.run(["pgrep", "-f", "auth_proxy"], capture_output=True).stdout:
            print("proxy gone — stopping")
            return
        time.sleep(10)
    print("STOP seen — stopping")


def down() -> None:
    # Must work even when the session never came up, so pyngrok may be absent.
    stop_file().touch()
    try:
        from pyngrok import ngrok
        ngrok.kill()
    except Exception as exc:
        print(f"pyngrok unavailable ({exc}); killing by name instead")
    for pattern in ("auth_proxy", "ollama serve", "ngrok"):
        subprocess.run(["pkill", "-f", pattern])
    print("down — now Stop Session in the Kaggle/Colab UI to stop the GPU clock")


if __name__ == "__main__":
    if "--down" in sys.argv:
        down()
    else:
        main()
        if "--wait" in sys.argv:
            wait()
