# Secrets dataset

Kaggle Secrets cannot survive `kernels push` — the save-kernel request has no field
for them, so a pushed notebook comes back with none attached and someone has to
reattach them in the UI by hand. That makes a headless start impossible.

A **private dataset** attached via `dataset_sources` in `kernel-metadata.json` *is*
part of what push sends, so it survives. `host.py` reads any
`/kaggle/input/*/secrets.json` it finds.

## Create it once — browser, no CLI needed

1. Copy `secrets.example.json` into a scratch file called `secrets.json` and put
   the four real values in it. Do this outside the repo, or in
   `kaggle/secrets-dataset/` where it is gitignored. **Never commit it.**
2. kaggle.com → Datasets → New Dataset. Drop `secrets.json` in, title it
   `localllm-secrets`, set visibility to **Private**, create.
3. Check the slug is `davidsarris11/localllm-secrets`. If Kaggle picked a
   different one, say so and it goes in `kernel-metadata.json` instead.

To rotate a value later: open the dataset → New Version → upload the edited file.

## Or with the CLI

```bash
cd kaggle/secrets-dataset
cp secrets.example.json secrets.json   # then edit it
kaggle datasets create -p . --private --dir-mode skip
```

```bash
kaggle datasets version -p . -m "rotate PROXY_TOKEN" --dir-mode skip
```

## Then wire it up

`kaggle/kernel-metadata.json` needs the dataset listed, or the pushed notebook
will not see it:

```json
"dataset_sources": ["davidsarris11/localllm-secrets"]
```

It is deliberately **not** there yet — a push naming a dataset that does not
exist fails.

## Trade-off

This is less protected than Kaggle Secrets: a dataset can be downloaded with the
API and could be made public by mistake. Keep it private, and prefer Kaggle Secrets
for runs you start by hand in the UI — `host.py` checks Secrets first and only falls
back to this file, so both work side by side.
