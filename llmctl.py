#!/usr/bin/env python3
"""Control and query the hosted model. Stdlib only, so it runs anywhere.

Config comes from the environment, or from ~/.config/localllm.env when this is
run from outside the repo (see `install.sh`):

    LOCAL_LLM_URL=https://<your-domain>.ngrok-free.dev
    LOCAL_LLM_TOKEN=<the PROXY_TOKEN you chose>

    llmctl status
    llmctl ask "summarise this" --system prompts/summarizer.md
    llmctl bench --system prompts/summarizer.md
    llmctl up          # push the notebook, which queues a run of it on a GPU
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


def _load_env_file() -> None:
    """Read ~/.config/localllm.env so this works from any repo, not just this one.

    Real environment variables win, so a shell export still overrides the file.
    """
    path = pathlib.Path(os.environ.get(
        "LOCALLLM_ENV", pathlib.Path.home() / ".config" / "localllm.env"))
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


_load_env_file()

# resolve(): this file is meant to be symlinked onto PATH, and a bare .parent
# would then point at ~/bin and lose prompts/, bench/ and the kernel metadata.
ROOT = pathlib.Path(__file__).resolve().parent
DEFAULT_MODEL = os.environ.get("LLM_MODEL", "qwen3.8:27b-q4_K_M")
KERNEL = json.loads((ROOT / "kaggle" / "kernel-metadata.json").read_text())["id"]
SESSION_FILE = ROOT / ".llmctl-session"  # so `down` can cancel a session that never came up


class HostDown(Exception):
    """The endpoint did not answer. Usually means no kernel is running."""


def call(path: str, payload: dict | None = None, timeout: int = 600) -> dict:
    url, token = os.environ.get("LOCAL_LLM_URL"), os.environ.get("LOCAL_LLM_TOKEN")
    if not url or not token:
        sys.exit("set LOCAL_LLM_URL and LOCAL_LLM_TOKEN in ~/.config/localllm.env\n"
                 "  (run ./install.sh to create it; .env.example shows the keys)")
    # A bare domain is the obvious thing to paste into the config, and urllib
    # answers it with a twelve-frame "unknown url type" traceback. Assume https.
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if " " in url.strip():
        sys.exit(f"LOCAL_LLM_URL contains a space: {url!r}\n"
                 "  it should be just the host, e.g. https://your-domain.ngrok-free.dev")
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


def _kaggle_cli(*args: str, check: bool = False) -> int:
    """Run the Kaggle CLI, or explain what is wrong with it.

    `ask`, `bench` and `down` need nothing but the stdlib, so the CLI is a
    reasonable thing for a machine not to have -- and when it is there it still
    fails in two ordinary ways, a missing dependency and missing credentials.
    All three deserve a sentence rather than a traceback.
    """
    try:
        code = subprocess.run(["kaggle", *args]).returncode
    except FileNotFoundError:
        sys.exit("the kaggle CLI is not installed, so this command cannot run.\n"
                 "  install it:  pipx install kaggle\n"
                 "  then add a token: kaggle.com/settings/api > Generate New Token,\n"
                 "                    saved as ~/.kaggle/access_token (chmod 600)\n"
                 "  `llmctl ask`, `bench` and `down` do not need it.")
    if code and check:
        sys.exit(f"`kaggle {' '.join(args)}` failed (exit {code}); its output is above.\n"
                 "  ModuleNotFoundError: pipx isolates the venv and kaggle 2.2.5 does\n"
                 "    not declare every dependency -- `pipx inject kaggle six` fixes it.\n"
                 "  'Authentication required': kaggle 2.2.5 reads KAGGLE_API_TOKEN or\n"
                 "    ~/.kaggle/access_token -- NOT KAGGLE_USERNAME/KAGGLE_KEY, not\n"
                 "    kaggle.json. Generate one at kaggle.com/settings/api.")
    return code


def _kaggle_client():
    """The Kaggle SDK client, authenticated the way the CLI does."""
    try:
        from kaggle import api  # imported here so ask/bench/status stay stdlib-only
    except ImportError:
        sys.exit("the kaggle package is not installed, so this command cannot run.\n"
                 "  install it:  pipx install kaggle   (or: pip install --user kaggle)")
    return api.build_kaggle_client()


def up() -> None:
    """Start the host by pushing the notebook. Push IS the start button.

    There is no run-without-push endpoint. create-session allocates a GPU
    session but executes nothing -- it was tried, and it burns quota for no run.
    Push replaces the notebook and queues a run of it, which is what we want,
    but it also detaches any Kaggle Secrets: the save-kernel request has no
    field for them. The secrets therefore live in a private dataset attached
    through dataset_sources, which push does send. See kaggle/secrets-dataset/.
    """
    meta = json.loads((ROOT / "kaggle" / "kernel-metadata.json").read_text())
    if not meta.get("dataset_sources"):
        print("WARNING: kernel-metadata.json lists no dataset_sources, so the "
              "pushed run\nwill have no credentials -- push detaches Kaggle "
              "Secrets. Create the secrets\ndataset first: see "
              "kaggle/secrets-dataset/README.md.", file=sys.stderr)
        if input("push anyway? [y/N] ").strip().lower() != "y":
            sys.exit("cancelled")
    _kaggle_cli("kernels", "push", "-p", str(ROOT / "kaggle"), check=True)
    print("pushed; the run is queued.\n"
          "the model pull takes a few minutes -- `llmctl status` until it answers")


def down() -> None:
    """Ask the host to tear itself down; cancel the Kaggle session if it cannot.

    A push-started run records no session id -- the API does not hand one back,
    and no call reports the session of a running kernel. So the cancel fallback
    only fires for a session whose id something wrote to SESSION_FILE; otherwise
    a run that died before the proxy came up has to be stopped in the UI.
    """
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


def main() -> None:
    parser = argparse.ArgumentParser(prog="llmctl", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status")  # falls back to kernel status when the host is down
    sub.add_parser("down")    # /admin/shutdown, else cancel the Kaggle session
    sub.add_parser("up")      # push the notebook, which queues a run of it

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
            _kaggle_cli("kernels", "status", KERNEL)
            sys.exit(1)
    elif args.cmd == "down":
        down()
    elif args.cmd == "up":
        up()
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
