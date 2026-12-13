# Findings

Things that cost real time to establish, recorded so they do not have to be
re-established. Dated, because some of them will go stale.

## Starting a Kaggle notebook from the API (2026-12-03)

**Kaggle Secrets do not survive `kernels push`.** The save-kernel request has no field
for them. A pushed notebook comes back with none attached, and the only way to put them
back is the Add-ons → Secrets panel in the UI. Verified by direct comparison: a UI run
read all four, the very next pushed run reported none, same code, nothing else changed.
Kaggle's issue tracker says the same, and the request to add secrets to push was
declined on security grounds.

**There is no run-without-push endpoint.** The options, all tried:

| Route | Result |
|---|---|
| `create-session` | allocates a GPU session and executes nothing. Burns quota for no run. |
| a run/execute endpoint | does not exist |
| built-in scheduling | UI-only, time-based, no on-demand start |
| `kernels push` | **executes the notebook.** The start button. |

**So the start button is push, and credentials come from a private dataset.**
`dataset_sources` *is* part of the push request, so a private dataset carrying
`secrets.json` survives. `host.py` reads env → Kaggle Secrets → `/kaggle/input/*/secrets.json`,
so hand-started UI runs and pushed runs both work. Verified end to end on 2026-12-03:
push → run → secrets from the dataset → ollama → proxy → tunnel → inference, with
nobody touching the UI. Proxy was live 340 s after the push.

The trade-off: a dataset is weaker than Secrets. It can be downloaded via the API and
could be made public by mistake. Keep it private; Secrets remain the better path for
runs started by hand.

## Benchmarks (2026-12-03)

Same host, same session, `bench/cases.jsonl`, no system prompt.

| | qwen3.8:27b-q4_K_M | qwen3:8b |
|---|---|---|
| Scored cases passed | **8/8** | 6/8 |
| Median latency | **11.9 s** | 13.5 s |
| Total wall clock | **3m24s** | 6m19s |
| Worst case | 45.9 s / 571 tok | 153.5 s / **3622 tok** |

**The smaller model is both worse and slower.** It is 3.7× smaller and still loses on
wall clock, because it flails: 3622 reasoning tokens on one arithmetic question against
the 27B's 571. Do not reach for a small model to make bulk work faster — on this suite
it does the opposite.

Steady-state throughput of the 27B is ~12 tok/s, 100% resident in VRAM (19.1 GB).

**Cold start is slow and that is normal.** The first request after a run begins loads
19 GB into VRAM and took 2m49s. It is not a throughput problem, and `/admin/status`
showing `models: []` during that window is not a fault either — it reports ollama's
`/api/ps`, which lists models *loaded in VRAM*, not models installed. Since the pull
happens before the proxy starts, a proxy that answers at all means the pull finished.

## Models considered and rejected (2026-12-03)

- **Inkling** (Thinking Machines, open weights, Apache 2.0): 975 B total / 41 B active.
  The smallest sibling, Inkling-Small, is 276 B / 12 B active. Both are far beyond a
  Kaggle GPU session, and neither is in the ollama registry. Not an option here.
- **qwen3.8 small siblings**: do not exist. The registry has only `qwen3.8:27b`.
- `qwen3.6:27b-q4_K_M` (17.4 GB) and `gemma3:12b` (7.3 GB) do exist and are untested.

To probe the registry without a browser, stream `POST /api/pull` through the proxy and
abort once the manifest resolves — `/api/show` only reports models already installed,
so it answers 404 for everything in the registry and tells you nothing.

## Third-party "free subagents" skills

`bdytx5/opencode-subagents` runs free OpenCode models (GLM, DeepSeek) as parallel
workers. **Not recommended**, on inspection of its README and `install.sh`:

- 0 stars, 0 forks, 4 commits, no LICENSE file, no visible contributors.
- Its installer pipes a third-party script straight into a shell
  (`curl -fsSL https://opencode.ai/install | bash`), unpinned and unchecksummed.
- It offers, and recommends, writing a blanket permission grant
  (`bash`/`edit`/`webfetch`/`external_directory` all `allow`) that applies to *every*
  OpenCode session on the machine, not just its own.
- Background workers run with `--auto`, i.e. no permission prompts, and send whatever
  code they read to models whose hosting, retention and training terms the README does
  not name.
- Visible mode is macOS-only; Linux/ARM is undocumented.

On a Pi that also holds Trading and SmartHome repos, that is a poor trade for free
inference. The Kaggle host in this repo already provides the same capability with
credentials you control.

## Claude Code subagents cannot be the local model

Subagents run Claude models. There is no way to point one at an OpenAI-compatible
third-party endpoint. The local model is reached as a *tool* instead — see the
`local-llm` skill. This is the better split regardless: Claude keeps the judgement,
the mini model does the bulk transformation.

## Installing the Kaggle CLI with pipx (2026-12-04)

`kaggle` 2.2.5 imports `six` without declaring it, so a pipx install -- which is
correctly isolated -- dies with `ModuleNotFoundError: No module named 'six'` on every
invocation. A `pip install` into a shared environment usually gets away with it because
something else already pulled `six` in.

```bash
pipx install kaggle && pipx inject kaggle six
```

Debian 13 (Raspberry Pi OS trixie) marks system Python as externally managed, so plain
`pip install --user kaggle` is refused. Use pipx, or a venv with a symlink onto PATH.
Avoid `--break-system-packages`.

`llmctl` needs the CLI only for `up` (and the `status` fallback when the host is down).
`ask`, `bench` and `down` are stdlib-only, so a machine that merely uses the model needs
none of this.

## Kaggle credentials: only KAGGLE_API_TOKEN (2026-12-04)

`kaggle` 2.2.5 reads **only** `KAGGLE_API_TOKEN` (a value, or a path to a file holding
one), then `~/.kaggle/access_token`, then `~/.kaggle/access_token.txt`, plus OAuth via
`kaggle auth login`. `KAGGLE_USERNAME` / `KAGGLE_KEY` and `~/.kaggle/kaggle.json` are
the pre-2.2 scheme and are gone: the strings do not appear anywhere in the installed
SDK. `kagglesdk/kaggle_env.py:get_access_token_from_env` is the whole story.

This was mis-documented here for a while, because in a Claude Code cloud session
`KAGGLE_USERNAME=proxy-injected KAGGLE_KEY=proxy-injected` *appears* to authenticate.
It does not. The environment's network secrets inject a real `Authorization` header for
kaggle.com and the CLI's own auth never runs; the variables are ignored placeholders.
That arrangement does not transfer to a real machine.

Conversely `KAGGLE_API_TOKEN` is the wrong choice inside such a session: the SDK
introspects that token by sending it in the request *body*, which a header-rewriting
proxy cannot substitute.

## Do not re-push a queued run (2026-12-13)

Kaggle runs one session per kernel, so `kernels push` while a run is `QUEUED`
**cancels the pending run and forfeits its place in the queue**. Observed directly: a
run that had been queued 55 minutes was re-pushed to "unstick" it, and the kernel went
to `CANCEL_ACKNOWLEDGED` with nothing queued or running afterwards. The wait starts over
from the back of the line.

So once `llmctl up` reports the run queued, leave it alone. A long `QUEUED` is not a
stuck run, it is GPU scarcity, and there is nothing to unstick.

Queueing is free: `timeUsed` and `timeReserved` both stay at 0s for as long as a run
waits, so the only cost of a long queue is waiting.

Queue times seen so far, all for the same kernel and metadata: ~25 min, >55 min,
>29 min. Any scheduler built on this must poll for readiness rather than sleep a fixed
interval after `up`, and "I want the host now" is not reliably achievable on a free
Kaggle GPU.
