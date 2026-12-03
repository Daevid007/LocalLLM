# Open work

Deliberately deferred, not forgotten. Rough order of value.

## Make the host reachable from the other repos

Run `./install.sh` on the Pi, and on the Mac if Claude Code runs there too.
Symlinks `llmctl` into `~/.local/bin` and the `local-llm` skill into
`~/.claude/skills/`, then fill in `~/.config/localllm.env`.

Why it is not done: it has to run on those machines, and this cloud session cannot
reach them. Skills load only from the repo you are working in plus `~/.claude/skills/`,
so until this runs, a session in Trading or SmartHome does not know the mini model
exists. That was the point of the whole exercise, so this is first.

## Easier manual start

`llmctl up` already is the one-command start. What is missing is a way to start it
*without a terminal* — from a phone, or from OpenWebUI itself. Options, unexplored:

- A tiny web endpoint on the Pi that shells out to `llmctl up` / `down`, behind
  Tailscale. Smallest thing that could work; no public exposure.
- A Home Assistant / SmartHome button, since that stack is already there.
- An Airflow DAG with a manual trigger, if Airflow is going to run the schedule anyway.

Decide after the Airflow work, since that may make the other two redundant.

## Pi-side wiring

- Confirm `claude-remote-control` survives a reboot (`loginctl` says lingering is on;
  untested in practice).
- OpenWebUI beyond the manual connection — it works today, but the endpoint changes
  nothing automatically when the host restarts.
- A systemd timer, or Airflow DAG, to start and stop the host on a schedule so the
  weekly GPU budget is not spent idling.

## Smaller things

- `llmctl down` falls back to cancelling by session id, but a push-started run never
  yields one, so that path is effectively dead. Either find a way to discover the
  running session or drop the fallback and say "stop it in the UI".
- The ten benchmark cases are a skeleton. Add cases that mirror work actually
  delegated, or the numbers in `findings.md` stop meaning much.
- `qwen3.6:27b-q4_K_M` and `gemma3:12b` exist in the registry and are untested.
  Low priority: the 27B already scores 8/8, so there is little headroom to find.
