# LocalLLM

Self-hosted mini model on a free Kaggle GPU, reachable as a stable OpenAI-compatible
HTTPS endpoint. One host, many clients: OpenWebUI on the Raspberry Pi, `llmctl`, Claude
Code, Airflow DAGs, and any other repo that wants a cheap local model.

```
Kaggle GPU kernel                                  clients
┌──────────────────────────────┐                   ┌─────────────────────┐
│ ollama  :11434               │                   │ OpenWebUI (Pi)      │
│   └─ auth_proxy :11435 ──────┼── ngrok ────────► │ llmctl / Claude Code│
│      bearer auth, TTL,       │   reserved domain │ Airflow, Trading,   │
│      /admin/shutdown         │   (stable URL)    │ Kickbase, SmartHome │
└──────────────────────────────┘                   └─────────────────────┘
```

The contract is just **a URL and a bearer token**. Nothing imports anything from this
repo; sibling repos point the `openai` SDK at `LOCAL_LLM_URL` and are done.

## Layout

| Path | What |
|---|---|
| `kaggle/host.py` | brings up ollama + proxy + tunnel; `--down` tears it back down |
| `kaggle/auth_proxy.py` | bearer-auth reverse proxy, `/admin/status`, `/admin/shutdown`, wall-clock TTL |
| `kaggle/host.ipynb` | thin notebook: pulls this repo and runs `host.py` |
| `kaggle/kernel-metadata.json` | lets `kaggle kernels push` start the kernel headlessly |
| `llmctl.py` | stdlib-only CLI: `status`, `ask`, `bench`, `up`, `down` |
| `bench/` | `cases.jsonl` + results, for comparing models and system prompts |
| `prompts/` | system prompts for delegated work |
| `.claude/skills/local-llm/` | Skill telling Claude when and how to delegate |

Logic lives in `.py` files, not notebook cells, so it is reviewable and diffable. The
notebook only clones this repo and runs it — change the code here, re-run the UP cell.

## Secrets

Nothing secret is in this repo. Host side, as **Kaggle Secrets** (Add-ons → Secrets) or
Colab Secrets:

| Name | What |
|---|---|
| `NGROK_TOKEN` | ngrok authtoken |
| `PROXY_TOKEN` | the bearer token clients use — **choose once and keep it** |
| `NGROK_DOMAIN` | your reserved ngrok domain, no `https://` |
| `MODEL` | ollama model tag, e.g. `qwen3.8:27b-q4_K_M` |
| `HOST_TTL_HOURS` | optional, default 5 (just under Kaggle's 6h session cap) |

All four are required — none has a fallback, because silently substituting a different
model would mean benchmarking something other than what you think is loaded.

**Kaggle Secrets do not survive `kernels push`.** The save-kernel request has no
field for them, so a pushed notebook comes back with none attached and someone has to
reattach in the UI. Verified here by direct comparison — a UI run read them, the very
next pushed run reported none, and nothing else changed — and confirmed by Kaggle's
own issue tracker, where the request to add them to push was declined on security
grounds.

That rules out a headless start on Secrets alone. The fix is a **private dataset**
attached through `dataset_sources`, which *is* part of what push sends: see
`kaggle/secrets-dataset/`. `host.py` checks env, then Kaggle Secrets, then any
`/kaggle/input/*/secrets.json`, so UI runs and pushed runs both work.

A missing secret reports which sources the notebook *can* read, so there is nothing to
guess.

`PROXY_TOKEN` is deliberately fixed, not generated per session: every client is
configured with it, so rotating it means reconfiguring all of them.

Client side: `LOCAL_LLM_URL`, `LOCAL_LLM_TOKEN`, in `~/.config/localllm.env`
(created by `./install.sh`; `.env.example` lists the keys but is never read).

## Runbook

**Manually.** Open `kaggle/host.ipynb` on Kaggle with GPU + Internet on, run the UP
cells, run DOWN when finished, then **Stop Session** in the Kaggle UI — DOWN stops the
processes but only Stop Session stops the GPU clock.

The Keepalive cell blocks on a STOP file. That is not decoration: Kaggle ends a pushed
run the moment the last cell returns, so without it a headless `llmctl up` would come
up and immediately die. `llmctl down` and the proxy's TTL both drop that file.

**Programmatically.**

```bash
llmctl up        # kaggle kernels push → starts the GPU kernel
llmctl status    # up? which model loaded? how long until the TTL?
llmctl ask "classify this" --system prompts/classifier.md
llmctl down      # host tears itself down
```

Two separate limits: **6 hours per session** (`totalTimeAllowed: 21600s` from the
quota API, enforced by Kaggle) and **~30 hours per week** across sessions. The TTL
default of 5h ends a run cleanly just under the session cap; the old 11h default could
never have been reached. Current usage:

```bash
python3 -c "from kaggle import api; from kagglesdk.kernels.types.kernels_api_service import ApiGetAcceleratorQuotaStatisticsRequest as Q; print(api.build_kaggle_client().__enter__().kernels.kernels_api_client.get_accelerator_quota_statistics(Q()))"
```

## Start and stop

| Command | API call | Notes |
|---|---|---|
| `llmctl up` | `kernels push` | the only way to *execute* a notebook from the API |
| `llmctl down` | `/admin/shutdown`, else `cancel-session` | leaves the notebook alone |

There is no run-without-push endpoint. `create-session` exists but only allocates a
session — it burns GPU and executes nothing, which cost several runs to establish.
Kaggle's built-in scheduling is UI-only and time-based. So push *is* the start button,
and the secrets dataset is what makes that survivable.

`down` prefers the host's own shutdown route because that releases `host.wait()` and
lets the notebook finish cleanly. It falls back to `cancel-session` using the id saved
in `.llmctl-session`, which is the only way to stop a session that died before the
proxy came up — during a long model pull, for instance.

## OpenWebUI on the Pi

Settings → Connections → **OpenAI API** (not the Ollama connection — this endpoint wants
a bearer token):

| Field | Value |
|---|---|
| Base URL | `https://<your-domain>.ngrok-free.dev/v1` |
| API key | your `PROXY_TOKEN` |

Because `PROXY_TOKEN` and the reserved domain are both fixed, this is configured once and
survives every restart of the Kaggle kernel.

## From other repos, and from other machines

One command makes `llmctl` and the Claude Code skill available everywhere on a
machine. It only makes symlinks, so `git pull` here updates both:

```bash
./install.sh
```

It links `llmctl` into `~/.local/bin`, links the skill into `~/.claude/skills/`, and
writes `~/.config/localllm.env` for you to fill in. `llmctl` reads that file from any
directory, so no repo needs its own `.env`. Real environment variables still win, so
a shell `export` overrides it.

Pure `ln` and `mkdir` — no downloads, no package manager — so it behaves the same on
macOS and on Linux/ARM (the Pi).

**Scope of the skill.** A skill under this repo's `.claude/skills/` is only visible to
sessions working *in this repo*. The symlink into `~/.claude/skills/` is what makes it
load in every project on that machine — Trading, Kickbase, SmartHome, Airflow. It does
**not** follow you to other machines or to Claude Code cloud sessions; run
`./install.sh` once per machine.

For code rather than Claude, the endpoint is plain OpenAI-compatible:

```bash
pip install openai
```

```python
import os
from openai import OpenAI
llm = OpenAI(base_url=f"{os.environ['LOCAL_LLM_URL']}/v1",
             api_key=os.environ["LOCAL_LLM_TOKEN"])
```

## Can the hosted model be a Claude Code subagent?

No, and the distinction matters.

A Claude Code **subagent** is a Claude model with its own context window, spawned by
the Agent tool. You cannot point one at a third-party endpoint — subagents run Claude,
full stop.

What this repo gives you instead is a **tool**: the `local-llm` skill teaches Claude
when to shell out to `llmctl ask`, so Claude keeps the judgement and hands the mini
model the bulk mechanical work. That is the right split anyway. The mini model is
roughly 100x cheaper per token and good enough for "classify these 400 log lines";
it is not good enough to be trusted with the reasoning about what to do with them.

So: *delegation to a local model* — yes, that is what the skill is for.
*A subagent that is the local model* — not a thing Claude Code supports.

## Benchmarking

Measured results and the reasoning behind the current setup live in
[`docs/findings.md`](docs/findings.md). Read that before changing the model or
re-litigating how the host is started. Deferred work is in
[`docs/todo.md`](docs/todo.md).


```bash
llmctl bench --system prompts/summarizer.md --model qwen3.8:27b-q4_K_M
```

Scores `bench/cases.jsonl` by substring or regex where a case states an expectation, and
records the rest for a human or Claude to judge. Results land in `bench/results/`.
Change one of (model, system prompt) at a time and compare files. Add cases that mirror
work you actually delegate — the shipped ten are a starting skeleton, not a real suite.

```bash
python3 tests/test_llmctl.py      # bench scoring, the case file, host.wait()
python3 tests/test_auth_proxy.py  # bearer auth, route order, shutdown, STOP file
```

Neither test needs a running host, a GPU or network.

## Kaggle API auth

**`kaggle` 2.2.5 does not read `KAGGLE_USERNAME` / `KAGGLE_KEY`, and does not read
`~/.kaggle/kaggle.json`.** Those are the pre-2.2 scheme and they are gone. Grep the
installed SDK if you doubt it: `kagglesdk/kaggle_env.py` names only the paths below,
and the CLI's own auth error lists only these too.

What it reads, in this order:

1. `KAGGLE_API_TOKEN` — the token itself, *or* a path to a file holding it.
2. `~/.kaggle/access_token`
3. `~/.kaggle/access_token.txt`

Plus `kaggle auth login`, an OAuth flow that caches credentials for you. Nothing to
store, but it wants a browser, which is awkward over SSH to a Pi.

So on the Pi: generate a token at <https://www.kaggle.com/settings/api> → *Generate New
Token*, then either put it at `~/.kaggle/access_token` (every caller sees it) or set
`KAGGLE_API_TOKEN` in `~/.config/localllm.env` (only `kaggle` run *through* `llmctl`
sees it, since llmctl loads that file into its own environment and subprocesses inherit
it). Pick one — two live credentials is how you end up unsure which is in use. `chmod
600` either way.

`llmctl up` needs this, and so does the `status` fallback when the host is down.
`ask`, `bench` and `down` are stdlib-only and need no Kaggle credentials at all.

### In a Claude Code cloud session

Different mechanism entirely: the real credential lives in the environment's network
secrets and the agent proxy injects it as an `Authorization` header on requests to
kaggle.com. The CLI's own auth never runs, so placeholders are enough:

```bash
export KAGGLE_USERNAME=proxy-injected KAGGLE_KEY=proxy-injected
```

Those variable names are arbitrary leftovers — the SDK ignores them, and the proxy is
doing the authenticating. Do not copy this pattern to a real machine; it only works
where something upstream rewrites the header. `KAGGLE_API_TOKEN` is the wrong choice
there, because the SDK introspects that token by sending it in the request *body*,
which the proxy cannot rewrite.

## Gotchas

- **The notebook clones to `/tmp`, not `/kaggle/working`.** Everything under
  `working/` is uploaded as notebook output after every run, so a clone there means
  re-uploading this whole repo, `.git` included, each time.
- Ollama's tuning in `host.py` (`OLLAMA_KV_CACHE_TYPE=q8_0`, flash attention,
  `NUM_PARALLEL=1`, `MAX_LOADED_MODELS=1`, `KEEP_ALIVE=30m`) was arrived at by
  measurement on a real session. `OLLAMA_MODELS` is deliberately *not* redirected to
  `/kaggle/working`: that path is size-capped and gets saved as notebook output.
- `enable_internet` needs a phone-verified Kaggle account.
- A manual DOWN cell run stops the processes but not the GPU clock — use Stop Session
  in the Kaggle UI, or `llmctl down`, which cancels the session properly.
