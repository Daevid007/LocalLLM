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

**Secrets are per notebook, attached only in the UI, and `kernels push` detaches
them.** The Kaggle API has no secrets field at all — not in the push request, not in
the kernel metadata it returns — so a push replaces the notebook and leaves it with
nothing attached, with no way to put them back programmatically.

This is why `llmctl up` uses **create-session** rather than push: it starts a run on
the notebook as it already is, so attachments survive. The notebook clones this repo at
runtime, so code changes need no push either. Push only if the notebook's own structure
changes, and re-tick all four afterwards.

A missing secret reports which ones the notebook *can* read, so there is nothing to
guess.

`PROXY_TOKEN` is deliberately fixed, not generated per session: every client is
configured with it, so rotating it means reconfiguring all of them.

Client side: `LOCAL_LLM_URL`, `LOCAL_LLM_TOKEN` — see `.env.example`.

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

## Start, stop, deploy

| Command | API call | Touches the notebook? |
|---|---|---|
| `llmctl up` | `create-session` | no — Secrets survive |
| `llmctl down` | `/admin/shutdown`, else `cancel-session` | no |
| `llmctl deploy` | `kernels push` | **yes — detaches Secrets**, asks first |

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

## From other repos

```bash
pip install openai
export LOCAL_LLM_URL=... LOCAL_LLM_TOKEN=...
```

```python
from openai import OpenAI
llm = OpenAI(base_url=f"{os.environ['LOCAL_LLM_URL']}/v1",
             api_key=os.environ["LOCAL_LLM_TOKEN"])
```

To give Claude Code the Skill in every repo on the Pi:

```bash
ln -s ~/repos/LocalLLM/.claude/skills/local-llm ~/.claude/skills/local-llm
```

## Benchmarking

```bash
llmctl bench --system prompts/summarizer.md --model qwen3:8b-q4_K_M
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

On the Pi, once: `kaggle auth login` (OAuth, nothing to store), or export real
`KAGGLE_USERNAME` / `KAGGLE_KEY`.

`llmctl status` shells out to the CLI when the host does not answer, so it needs these
too.

In a Claude Code cloud session the real token lives in the environment's network
secrets and is injected by the proxy, so the CLI only needs placeholders:

```bash
export KAGGLE_USERNAME=proxy-injected KAGGLE_KEY=proxy-injected
```

The CLI's newer `KAGGLE_API_TOKEN` path does **not** work there: it introspects the
token by sending it in the request *body*, which the proxy cannot rewrite. The legacy
variables skip that check and put the credential in a header, which it can.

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
