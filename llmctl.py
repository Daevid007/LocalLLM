#!/usr/bin/env python3
"""Control and query the hosted model. Stdlib only, so it runs anywhere.

    export LOCAL_LLM_URL=https://<your-domain>.ngrok-free.dev
    export LOCAL_LLM_TOKEN=<the PROXY_TOKEN you chose>

    llmctl status
    llmctl ask "summarise this" --system prompts/summarizer.md
    llmctl bench --system prompts/summarizer.md
    llmctl up          # start the Kaggle GPU session (does not touch the notebook)
    llmctl down        # tear the host down, or cancel the session if it never came up
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).parent
DEFAULT_MODEL = os.environ.get("LLM_MODEL", "qwen3:8b-q4_K_M")
KERNEL = json.loads((ROOT / "kaggle" / "kernel-metadata.json").read_text())["id"]
SESSION_FILE = ROOT / ".llmctl-session"  # so `down` can cancel a session that never came up


class HostDown(Exception):
    """The endpoint did not answer. Usually means no kernel is running."""


def call(path: str, payload: dict | None = None, timeout: int = 600) -> dict:
    url, token = os.environ.get("LOCAL_LLM_URL"), os.environ.get("LOCAL_LLM_TOKEN")
    if not url or not token:
        sys.exit("set LOCAL_LLM_URL and LOCAL_LLM_TOKEN (see .env.example)")
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url.rstrip("/") + path, data=data,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise HostDown(f"{exc.code} from host: {exc.read().decode()[:300]}") from exc
    except OSError as exc:
        raise HostDown(f"host unreachable: {exc}") from exc


def ask(prompt: str, system: str | None = None, model: str = DEFAULT_MODEL) -> tuple[str, dict]:
    messages = ([{"role": "system", "content": system}] if system else []) + \
               [{"role": "user", "content": prompt}]
    body = call("/v1/chat/completions", {"model": model, "messages": messages, "stream": False})
    return body["choices"][0]["message"]["content"], body.get("usage", {})


def score(case: dict, output: str) -> bool | None:
    """True/False when the case states an expectation, None when it is judge-only."""
    if "expect" in case:
        return case["expect"].strip().lower() in output.strip().lower()
    if "regex" in case:
        return re.search(case["regex"], output, re.I | re.S) is not None
    return None


def load_cases(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("//")]


def bench(args) -> None:
    cases = load_cases(pathlib.Path(args.cases))
    system = pathlib.Path(args.system).read_text() if args.system else None
    rows = []
    for case in cases:
        start = time.monotonic()
        output, usage = ask(case["prompt"], system, args.model)
        row = {"id": case["id"], "latency_s": round(time.monotonic() - start, 2),
               "tokens": usage.get("completion_tokens"), "passed": score(case, output),
               "output": output}
        rows.append(row)
        mark = {True: "pass", False: "FAIL", None: "----"}[row["passed"]]
        # flush: stdout is block-buffered when piped, which hides all progress
        # until a multi-minute benchmark finishes
        print(f"{mark}  {row['id']:<24} {row['latency_s']:>6.2f}s  {row['tokens'] or '?'} tok",
              flush=True)

    judged = [r for r in rows if r["passed"] is not None]
    passed = sum(r["passed"] for r in judged)
    print(f"\n{passed}/{len(judged)} scored cases passed "
          f"({len(rows) - len(judged)} judge-only), "
          f"median {sorted(r['latency_s'] for r in rows)[len(rows) // 2]}s")

    stamp = time.strftime("%Y%m%dT%H%M%S")
    tag = pathlib.Path(args.system).stem if args.system else "nosystem"
    out = ROOT / "bench" / "results" / f"{args.model.replace(':', '_')}-{tag}-{stamp}.json"
    out.write_text(json.dumps({"model": args.model, "system": args.system, "rows": rows}, indent=2))
    print(f"wrote {out}")


def _kaggle_client():
    """The Kaggle SDK client, authenticated the way the CLI does."""
    from kaggle import api  # imported here so ask/bench/status stay stdlib-only
    return api.build_kaggle_client()


def up() -> None:
    """Allocate a Kaggle session on the existing kernel.

    KNOWN BROKEN as a way to start the host: create-session allocates a session
    but does not execute the notebook -- observed burning GPU time with nothing
    run and no session logs. Its request has no execution-type field, so it is
    probably the interactive-session call.

    The working start today is Save & Run All in the Kaggle UI. `kernels push`
    is the API equivalent but appeared to detach the notebook's Secrets once,
    which is not yet confirmed. Resolve that before trusting this command.
    """
    print("WARNING: create-session allocates a GPU session but does not appear to "
          "run the notebook.\nUse Save & Run All in the Kaggle UI until this is "
          "resolved; `llmctl down` cancels what this starts.", file=sys.stderr)
    from kagglesdk.kernels.types.kernels_api_service import ApiCreateKernelSessionRequest

    request = ApiCreateKernelSessionRequest()
    request.slug = KERNEL
    request.machine_shape = os.environ.get("KAGGLE_MACHINE", "NvidiaTeslaT4")
    request.enable_internet = True
    with _kaggle_client() as client:
        operation = client.kernels.kernels_api_client.create_kernel_session(request)
    session_id = json.loads(str(operation)).get("metadata", {}).get("kernelSessionId")
    if session_id:
        SESSION_FILE.write_text(str(session_id))
    print(f"started session {session_id} on {KERNEL}\n"
          f"model pull takes a few minutes — `llmctl status` until it answers")


def down() -> None:
    """Ask the host to tear itself down; cancel the Kaggle session if it cannot."""
    try:
        print(json.dumps(call("/admin/shutdown", {}), indent=2))
        return
    except HostDown as exc:
        print(f"{exc}\nhost not answering — cancelling the Kaggle session instead",
              file=sys.stderr)

    if not SESSION_FILE.exists():
        sys.exit(f"no session id in {SESSION_FILE}; stop it in the Kaggle UI")
    from kagglesdk.kernels.types.kernels_api_service import ApiCancelKernelSessionRequest

    request = ApiCancelKernelSessionRequest()
    request.kernel_session_id = int(SESSION_FILE.read_text().strip())
    with _kaggle_client() as client:
        print(client.kernels.kernels_api_client.cancel_kernel_session(request))
    SESSION_FILE.unlink(missing_ok=True)


def deploy() -> None:
    """Push the notebook itself. Rarely needed, and it costs you the Secrets."""
    print("WARNING: push replaces the notebook and detaches its Kaggle Secrets.\n"
          "You must re-tick all four under Add-ons > Secrets afterwards.\n"
          "The notebook clones this repo at runtime, so code changes need no push.")
    if input("push anyway? [y/N] ").strip().lower() != "y":
        sys.exit("cancelled")
    subprocess.run(["kaggle", "kernels", "push", "-p", str(ROOT / "kaggle")], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(prog="llmctl", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status")  # falls back to kernel status when the host is down
    sub.add_parser("down")    # /admin/shutdown, else cancel the Kaggle session
    sub.add_parser("up")      # create-session on the existing kernel
    sub.add_parser("deploy")  # push the notebook; detaches Secrets, asks first

    p_ask = sub.add_parser("ask")
    p_ask.add_argument("prompt")
    p_ask.add_argument("--system")
    p_ask.add_argument("--model", default=DEFAULT_MODEL)

    p_bench = sub.add_parser("bench")
    p_bench.add_argument("--cases", default=str(ROOT / "bench" / "cases.jsonl"))
    p_bench.add_argument("--system")
    p_bench.add_argument("--model", default=DEFAULT_MODEL)

    args = parser.parse_args()
    if args.cmd == "status":
        try:
            print(json.dumps(call("/admin/status"), indent=2))
        except HostDown as exc:
            # The useful next question is always "is the kernel even running?"
            print(f"{exc}\n\nkernel {KERNEL}:", file=sys.stderr)
            subprocess.run(["kaggle", "kernels", "status", KERNEL])
            sys.exit(1)
    elif args.cmd == "down":
        down()
    elif args.cmd == "up":
        up()
    elif args.cmd == "deploy":
        deploy()
    elif args.cmd == "ask":
        system = pathlib.Path(args.system).read_text() if args.system else None
        output, usage = ask(args.prompt, system, args.model)
        print(output)
        if usage:
            print(f"\n[{usage.get('completion_tokens')} tok]", file=sys.stderr)
    elif args.cmd == "bench":
        bench(args)


if __name__ == "__main__":
    try:
        main()
    except HostDown as exc:
        sys.exit(f"{exc}\n(no kernel running? try: llmctl status)")
