# Secrets dataset

Kaggle Secrets cannot survive `kernels push` — the save-kernel request has no field
for them, so a pushed notebook comes back with none attached and someone has to
reattach them in the UI by hand. That makes a headless start impossible.

A **private dataset** attached via `dataset_sources` in `kernel-metadata.json` *is*
part of what push sends, so it survives. `host.py` reads any
`/kaggle/input/*/secrets.json` it finds.

## Create it once

Fill in the real values locally — **never commit the result**, `secrets.json` is
gitignored:

```bash
cd kaggle/secrets-dataset
cp secrets.example.json secrets.json
```

Edit `secrets.json`, then:

```bash
kaggle datasets create -p . --private --dir-mode skip
```

Then add it to `kaggle/kernel-metadata.json`:

```json
"dataset_sources": ["davidsarris11/localllm-secrets"]
```

## Rotating a value

```bash
kaggle datasets version -p . -m "rotate PROXY_TOKEN" --dir-mode skip
```

## Trade-off

This is less protected than Kaggle Secrets: a dataset can be downloaded with the
API and could be made public by mistake. Keep it private, and prefer Kaggle Secrets
for runs you start by hand in the UI — `host.py` checks Secrets first and only falls
back to this file, so both work side by side.
