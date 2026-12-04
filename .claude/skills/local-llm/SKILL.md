---
name: local-llm
description: Delegate bulk or mechanical text work to the self-hosted mini model (Ollama on a Kaggle GPU, reached over a bearer-authed ngrok endpoint) instead of doing it yourself, and start, check or stop that host. Use when a task means running the same small transformation over many inputs — summarising, classifying, extracting fields, rewriting, triaging logs or diffs — or when the user mentions the local model, the mini model, the Kaggle host, llmctl, or asks to benchmark or compare local models and system prompts. Not for tasks needing judgement, correctness you must stand behind, or the repo's own code reasoning.
---

# Local mini model

The model is **not** a Claude Code subagent — subagents run Claude models only. It is a
tool you call. Treat it as a cheap, fast, unreliable junior: good at volume, bad at judgement.

## Delegate / don't

| Delegate | Keep yourself |
|---|---|
| Same transformation over 10+ inputs | One-off reasoning |
| Summarising logs, diffs, docs for your own consumption | Anything the user reads verbatim |
| First-pass classification or field extraction | Security, money, destructive calls |
| Draft text you will then check | Code you will commit unreviewed |

Always verify structured output before acting on it. The model will confidently
invent fields; the prompts in `prompts/` push back on that but do not prevent it.

## Use it

Requires `LOCAL_LLM_URL` and `LOCAL_LLM_TOKEN`, which live in
`~/.config/localllm.env` and are picked up from any directory. From any repo:

```bash
llmctl status                                    # is the host up, how long until its TTL
llmctl ask "<prompt>" --system prompts/extractor.md
```

Pick the system prompt by shape of work: `prompts/summarizer.md`,
`prompts/extractor.md`, `prompts/classifier.md`. Write a new one in `prompts/` rather
than inlining a long system message, so it can be benchmarked.

For many inputs, loop in Bash and keep each call small — one input per call beats one
giant prompt, because a mini model's quality falls off fast with context length.

## Start and stop the host

```bash
llmctl up      # starts the Kaggle GPU session (model pull takes a few minutes)
llmctl down    # host tears itself down, or the session is cancelled
```

`up` pushes the notebook, which is the only way to make Kaggle execute one from the
API — `create-session` allocates a GPU and runs nothing. Push detaches any Kaggle
Secrets the notebook had, so credentials come from a private dataset attached through
`dataset_sources`; `host.py` reads Secrets first and that dataset second, so UI runs
and pushed runs both work. Code changes need no push — the notebook clones the repo at
runtime — but pushing is harmless, and it is how a run gets started.

`down` asks the host to tear itself down, which ends the Kaggle session cleanly, and
falls back to cancelling the session if the host never came up. The host also
self-destructs after `HOST_TTL_HOURS` (default 5, just under Kaggle's 6h-per-session cap; ~30h/week total) as a backstop.

If `llmctl status` says the host is unreachable, say so and ask before starting one —
starting a kernel spends the user's limited weekly GPU hours.

## Which model

`qwen3.8:27b-q4_K_M`, the default. Measured 2026-12-03 against `qwen3:8b` on
`bench/cases.jsonl`: the 27B scored 8/8 with an 11.9s median, the 8B scored 6/8 with a
13.5s median and twice the wall clock. A smaller model is **not** the way to make bulk
work faster here — it burns far more reasoning tokens flailing. Do not switch models to
chase speed without a benchmark showing it helps; `docs/findings.md` has the numbers.

First call after a start takes ~3 min while 19GB loads into VRAM. That is normal, not a
hang. Steady state is ~12 tok/s.

## Compare models and prompts

```bash
llmctl bench --system prompts/summarizer.md --model qwen3.8:27b-q4_K_M
```

Runs `bench/cases.jsonl`, scores by substring or regex where a case states one, and
writes a result file under `bench/results/`. Cases with no expectation are recorded for
you to judge. When comparing, change one of (model, system prompt) at a time and compare
result files; add cases that mirror the real work being delegated.
