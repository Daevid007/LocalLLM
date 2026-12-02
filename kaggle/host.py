"""Bring the model host up. Runs on Kaggle or Colab; one cell calls main().

Secrets are never in this repo. Set NGROK_TOKEN, NGROK_DOMAIN and PROXY_TOKEN as
Kaggle Secrets (Add-ons > Secrets), Colab Secrets, or plain env vars.

PROXY_TOKEN must be a value you choose once and keep: every client (OpenWebUI,
llmctl, Airflow) is configured with it, so a fresh one per session would mean
reconfiguring all of them.
"""
import os
import pathlib
import subprocess
import sys
import time

MODEL = os.environ.get("LLM_MODEL", "qwen3:8b-q4_K_M")
PROXY_PORT = 11435
SECRETS = ("NGROK_TOKEN", "NGROK_DOMAIN", "PROXY_TOKEN")


def workdir() -> pathlib.Path:
    """Where this platform lets us write."""
    for candidate in ("/kaggle/working", "/content"):
        if pathlib.Path(candidate).is_dir():
            return pathlib.Path(candidate)
    return pathlib.Path.home() / ".localllm"


def get_secret(name: str) -> str:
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
    sys.exit(f"missing secret {name}: add it in Kaggle Add-ons > Secrets, "
             f"Colab Secrets, or export {name}=...")


def install() -> None:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                    "fastapi", "uvicorn", "httpx", "pyngrok"], check=True)
    if not subprocess.run(["which", "ollama"], capture_output=True).stdout:
        subprocess.run("apt-get install -y -qq zstd", shell=True, check=True)
        subprocess.run("curl -fsSL https://ollama.com/install.sh | sh",
                       shell=True, check=True)


def main(model: str = MODEL) -> str:
    from pyngrok import ngrok

    secrets = {name: get_secret(name) for name in SECRETS}
    work = workdir()
    work.mkdir(parents=True, exist_ok=True)
    install()

    for pattern in ("ollama serve", "auth_proxy"):
        subprocess.run(["pkill", "-f", pattern])
    ngrok.kill()
    time.sleep(2)

    env = {**os.environ,
           "OLLAMA_HOST": "0.0.0.0:11434",
           "OLLAMA_ORIGINS": "*",
           "OLLAMA_CONTEXT_LENGTH": os.environ.get("OLLAMA_CONTEXT_LENGTH", "16384"),
           "OLLAMA_KEEP_ALIVE": "-1",
           "OLLAMA_MODELS": str(work / "ollama-models")}
    subprocess.Popen(["ollama", "serve"], env=env,
                     stdout=open("/tmp/ollama.log", "w"), stderr=subprocess.STDOUT)
    time.sleep(5)
    subprocess.run(["ollama", "pull", model], env=env, check=True)

    proxy_env = {**os.environ, "PROXY_TOKEN": secrets["PROXY_TOKEN"]}
    subprocess.Popen(["uvicorn", "auth_proxy:app", "--host", "0.0.0.0",
                      "--port", str(PROXY_PORT)],
                     cwd=str(pathlib.Path(__file__).parent), env=proxy_env,
                     stdout=open("/tmp/proxy.log", "w"), stderr=subprocess.STDOUT)
    time.sleep(4)

    ngrok.set_auth_token(secrets["NGROK_TOKEN"])
    tunnel = ngrok.connect(PROXY_PORT, "http", domain=secrets["NGROK_DOMAIN"],
                           host_header=f"localhost:{PROXY_PORT}")
    print(f"up: {tunnel.public_url}  model={model}")
    return tunnel.public_url


def down() -> None:
    from pyngrok import ngrok
    ngrok.kill()
    for pattern in ("auth_proxy", "ollama serve"):
        subprocess.run(["pkill", "-f", pattern])
    print("down — now Stop Session in the Kaggle/Colab UI to stop the GPU clock")


if __name__ == "__main__":
    down() if "--down" in sys.argv else main()
