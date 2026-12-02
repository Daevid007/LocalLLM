"""The proxy's auth and admin routes, without ollama or a port.

    python3 tests/test_auth_proxy.py

Skips if fastapi is not installed — it is a host-side dependency, not a client one.
"""
import os
import pathlib
import sys
import tempfile
import time

try:
    from fastapi.testclient import TestClient
except ImportError:
    sys.exit("skipped — pip install fastapi httpx to run this")

STOP = pathlib.Path(tempfile.mkdtemp()) / "STOP"
os.environ["PROXY_TOKEN"] = "testtoken"
os.environ["STOP_FILE"] = str(STOP)

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "kaggle"))
import auth_proxy

client = TestClient(auth_proxy.app)
auth = {"Authorization": "Bearer testtoken"}

# every route is behind the bearer check, including the catch-all
for path in ("/admin/status", "/admin/shutdown", "/v1/models", "/api/tags"):
    assert client.get(path).status_code == 401, f"{path} answered without a token"
    assert client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401, path

# /admin/* must be matched before /{path:path}, which is declared last
body = client.get("/admin/status", headers=auth).json()
assert "uptime_s" in body, f"/admin/status got swallowed by the proxy route: {body}"
assert body["ttl_remaining_s"] > 0
# ollama being down is an answer, not a 500
assert "error" in body["ollama"], body["ollama"]

calls = []
_real_teardown = auth_proxy.teardown
auth_proxy.teardown = lambda reason: calls.append(reason)
assert client.post("/admin/shutdown", headers=auth).json() == {"status": "shutting down"}
time.sleep(1.5)  # teardown is deferred so the response goes out first
assert calls == ["admin request"], f"teardown not called: {calls}"

# The real teardown must drop the STOP file, or a pushed kernel never ends: it
# would sit in host.wait() long after the model is gone. Stub out only the two
# calls that would kill this test process.
import subprocess
auth_proxy.teardown = _real_teardown
auth_proxy.subprocess = type("S", (), {"run": staticmethod(lambda *a, **k: None)})
auth_proxy.os = type("O", (), {"kill": staticmethod(lambda *a: None),
                               "getpid": staticmethod(lambda: 0)})
assert not STOP.exists()
auth_proxy.teardown("test")
assert STOP.exists(), "teardown did not create the STOP file"

print("ok — auth, route order, status, deferred shutdown, STOP file")
