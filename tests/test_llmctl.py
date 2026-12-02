"""One runnable check: the bench scoring and case file are sane.

    python3 tests/test_llmctl.py
"""
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import llmctl

cases = llmctl.load_cases(pathlib.Path(__file__).parent.parent / "bench" / "cases.jsonl")

assert cases, "no cases loaded — comment stripping too greedy?"
assert all("id" in c and "prompt" in c for c in cases), "every case needs id and prompt"
assert len({c["id"] for c in cases}) == len(cases), "duplicate case ids"
for case in cases:
    if "regex" in case:
        re.compile(case["regex"])

assert llmctl.score({"expect": "UNKNOWN"}, "  unknown  ") is True
assert llmctl.score({"expect": "UNKNOWN"}, "I think it is 42") is False
assert llmctl.score({"regex": r"^\W*negative\W*$"}, "negative") is True
assert llmctl.score({"regex": r"^\W*negative\W*$"}, "it is negative overall") is False
assert llmctl.score({"prompt": "x"}, "anything") is None, "judge-only cases must not score"

# the real case regexes must match a plausible good answer and reject a bad one
by_id = {c["id"]: c for c in cases}
assert llmctl.score(by_id["extract-json"], '{"name": "Andy Hunt", "year": 1999}') is True
assert llmctl.score(by_id["extract-json"], '{"name": "Andy Hunt", "year": 2001}') is False
assert llmctl.score(by_id["follow-format"], "- red\n- yellow\n- blue") is True
assert llmctl.score(by_id["follow-format"], "red, yellow, blue") is False

print(f"ok — {len(cases)} cases, {sum('expect' in c or 'regex' in c for c in cases)} scored")

# host.wait() must return as soon as the STOP file exists, or a pushed kernel
# would keep billing GPU after a remote shutdown.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "kaggle"))
import tempfile
import host

work = pathlib.Path(tempfile.mkdtemp())
host.workdir = lambda: work
(work / "STOP").touch()
host.wait()  # returns immediately, or this test hangs
assert host.stop_file() == work / "STOP"

print("ok — host.wait() honours the STOP file")

# Secrets pasted through a UI arrive quoted; one stray quote on NGROK_DOMAIN cost
# several GPU runs and produced a misleading "paid plans only" error from ngrok.
assert host._clean('"example.ngrok-free.dev"') == "example.ngrok-free.dev"
assert host._clean('example.ngrok-free.dev"') == "example.ngrok-free.dev"
assert host._clean("  'tok-123'  ") == "tok-123"
assert host._clean("") is None and host._clean(None) is None
assert host._clean('""') is None, "a value that is only quotes is not a secret"
assert host._clean("plain") == "plain"

print("ok — secret cleaning")
