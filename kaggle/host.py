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
import os
import pathlib
import subprocess
import sys
import time

PROXY_PORT = 11435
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


def _read_secret(name: str) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    try:
        from kaggle_secrets import UserSecretsClient
        return UserSecretsClient().get_secret(name)
    except Exception:
        pass
    try:
        from google.colab import userdata
        return userdata.get(name)
    except Exception:
        pass
    return None


def get_secret(name: str) -> str:
    value = _read_secret(name)
    if value:
        return value
    # Name what IS readable: on Kaggle the fix is ticking this secret for this
    # notebook, and knowing which others it already sees makes that unambiguous.
    visible = [n for n in SECRETS if n != name and _read_secret(n)]
    sys.exit(f"missing secret {name}\n"
             f"  this notebook can read: {', '.join(visible) or '(none)'}\n"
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
    from pyngrok import ngrok

    # All four, up front: a silent fallback here would mean benchmarking a
    # different model than the one you think is loaded.
    ngrok_token = get_secret("NGROK_TOKEN")
    proxy_token = get_secret("PROXY_TOKEN")
    domain = get_secret("NGROK_DOMAIN")
    model = get_secret("MODEL")

    workdir().mkdir(parents=True, exist_ok=True)
    stop_file().unlink(missing_ok=True)
    install()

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
        sys.exit(f"ollama pull {model} failed:\n{pull.stderr[-1000:]}")

    proxy_env = {**os.environ,
                 "PROXY_TOKEN": proxy_token,
                 "STOP_FILE": str(stop_file())}
    subprocess.Popen(["uvicorn", "auth_proxy:app", "--host", "0.0.0.0",
                      "--port", str(PROXY_PORT)],
                     cwd=str(pathlib.Path(__file__).parent), env=proxy_env,
                     stdout=open("/tmp/proxy.log", "w"), stderr=subprocess.STDOUT)
    time.sleep(4)

    ngrok.set_auth_token(ngrok_token)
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
    from pyngrok import ngrok
    stop_file().touch()
    ngrok.kill()
    for pattern in ("auth_proxy", "ollama serve"):
        subprocess.run(["pkill", "-f", pattern])
    print("down — now Stop Session in the Kaggle/Colab UI to stop the GPU clock")


if __name__ == "__main__":
    if "--down" in sys.argv:
        down()
    else:
        main()
        if "--wait" in sys.argv:
            wait()
