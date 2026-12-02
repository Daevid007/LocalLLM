"""Bearer-auth reverse proxy in front of Ollama, with remote shutdown and a TTL.

The TTL exists so a forgotten Kaggle session cannot burn the weekly GPU quota.
"""
import os
import pathlib
import signal
import subprocess
import threading
import time

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

TOKEN = os.environ["PROXY_TOKEN"]
UPSTREAM = os.environ.get("OLLAMA_URL", "http://localhost:11434")
TTL_HOURS = float(os.environ.get("HOST_TTL_HOURS", "11"))
STOP_FILE = os.environ.get("STOP_FILE")

app = FastAPI()
client = httpx.AsyncClient(base_url=UPSTREAM, timeout=None)
STARTED = time.time()


def require_token(request: Request) -> None:
    if request.headers.get("authorization") != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail="unauthorized")


def teardown(reason: str) -> None:
    print(f"teardown: {reason}", flush=True)
    if STOP_FILE:  # releases host.wait(), so the Kaggle session can end
        pathlib.Path(STOP_FILE).touch()
    for pattern in ("ollama serve", "ngrok"):
        subprocess.run(["pkill", "-f", pattern])
    os.kill(os.getpid(), signal.SIGTERM)


# ponytail: wall-clock TTL only. It does not notice an idle-but-loaded GPU;
# add an idle timer driven by request timestamps if quota still leaks.
_ttl = threading.Timer(TTL_HOURS * 3600, teardown, args=(f"ttl {TTL_HOURS}h reached",))
_ttl.daemon = True
_ttl.start()


@app.get("/admin/status")
async def status(request: Request):
    require_token(request)
    uptime = time.time() - STARTED
    try:
        loaded = (await client.get("/api/ps")).json()
    except Exception as exc:  # upstream down is a valid answer, not a 500
        loaded = {"error": str(exc)}
    return {
        "uptime_s": round(uptime),
        "ttl_remaining_s": round(TTL_HOURS * 3600 - uptime),
        "ollama": loaded,
    }


@app.post("/admin/shutdown")
async def shutdown(request: Request):
    require_token(request)
    threading.Timer(1.0, teardown, args=("admin request",)).start()
    return JSONResponse({"status": "shutting down"})


@app.api_route("/{path:path}", methods=["GET", "POST", "DELETE", "HEAD", "OPTIONS"])
async def proxy(request: Request, path: str):
    require_token(request)

    body = await request.body()
    headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in ("host", "authorization", "content-length")
    }
    req = client.build_request(
        request.method, f"/{path}",
        content=body, headers=headers, params=request.query_params,
    )
    upstream = await client.send(req, stream=True)

    async def body_iter():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        except Exception as exc:  # client hung up mid-stream: normal, not an error
            print(f"stream aborted: {exc}", flush=True)
        finally:
            await upstream.aclose()

    excluded = {"content-length", "content-encoding", "transfer-encoding", "connection"}
    out_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in excluded}
    return StreamingResponse(body_iter(), status_code=upstream.status_code, headers=out_headers)
