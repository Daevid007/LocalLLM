"""Bring the model host up. Runs on Kaggle or Colab; the notebook just calls main().

Secrets are never in this repo. Set them as Kaggle Secrets (Add-ons > Secrets),
Colab Secrets, or plain env vars:

    NGROK_TOKEN    required   ngrok authtoken
    PROXY_TOKEN    required   bearer token every client uses -- choose once, keep it
    NGROK_DOMAIN   required   reserved ngrok domain, without https://
    MODEL          optional   ollama model tag, defaults to MODEL_FALLBACK below
    HOST_TTL_HOURS optional   read by auth_proxy, defaults to 11
"""
import os
import pathlib
import subprocess
import sys
import time

MODEL_FALLBACK = "qwen3:8b-q4_K_M"
PROXY_PORT = 11435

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


def get_secret(name: str, default: str | None = None) -> str:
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
    if default is not None:
        return default
    sys.exit(f"missing secret {name}: add it in Kaggle Add-ons > Secrets, "
             f"Colab Secrets, or export {name}=...")


def install() -> None:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                    "fastapi", "uvicorn", "httpx", "pyngrok"], check=True)
    if not subprocess.run(["which", "ollama"], capture_output=True).stdout:
        subprocess.run("apt-get install -y -qq zstd", shell=True, check=True)
        subprocess.run("curl -fsSL https://ollama.com/install.sh | sh",
                       shell=True, check=True)


def main() -> str:
    from pyngrok import ngrok

    ngrok_token = get_secret("NGROK_TOKEN")
    proxy_token = get_secret("PROXY_TOKEN")
    domain = get_secret("NGROK_DOMAIN")
    model = get_secret("MODEL", MODEL_FALLBACK)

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
