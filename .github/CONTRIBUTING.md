# Contributing

Start with the [search flow](../README.md#how-the-search-works) and reproduce the issue with a small synthetic example. Changes to matching should include at least one unrelated profile that must remain unaffected.

## Run the checks

Use an isolated checkout with Python 3.13, Node 22, Deno 2 and Chromium. [CI](workflows/test.yml) uses disposable PostgreSQL 15 with a local `tester` role that can create roles in `testdb`. **Never point tests at a deployment.** The example assumes loopback port 5432. Change `TEST_DATABASE_URL` in your shell if needed, or unset it and report the skipped database cases.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
. ./.env.example
python -m oppbot validate
ruff check --select F oppbot tests scripts
DENO_BIN="$(command -v deno)" python -m unittest discover -v
deno test --no-lock tests/pilot_miniapp_server_test.ts
node tests/feedback.mjs
node tests/miniapp.mjs
node miniapp/build.mjs
npm install --ignore-scripts --no-save --no-package-lock playwright-core@1.58.2
CHROME_BIN="$(command -v chromium)" node tests/browser.mjs
CHROME_BIN="$(command -v chromium)" node tests/demo.mjs
```

For real inference, run [Verify MiniLM on CPU](workflows/model.yml) manually. It installs the pinned files and repeats the Python suite with inference enabled. The private publisher workflow checks live sites with fictional examples. Keep delivery disabled and use the synthetic tests above for development.

## What to include

| Change | Useful evidence |
|---|---|
| New publisher or parser | Small invented HTML or JSON fixture, expected result, missing fields, pagination and a closed listing |
| Matching or ranking | Positive and negative examples, an uncertain case, a hard conflict and behaviour without inference |
| Storage or delivery | Fresh and repeated startup, retry or replay, and preservation of existing delivery history |
| Mini App or callbacks | Owner checks, stale changes, a failure path and a narrow-screen browser check |

Keep each milestone in a focused commit with a readable summary. Include the problem, user-visible effect, tests run, skips and any migration steps in the review notes. Update the relevant guide.

Use synthetic data in screenshots and reports. Review the staged diff and commit identity before sharing. Run `python scripts/check_secrets.py` on the staged files or add `--history` in a full clone to include reachable commits. Check matches privately. The scanner only detects known patterns. Leave environment files, database dumps, model assets and generated reports out of Git. Follow [SECURITY.md](SECURITY.md) for private disclosures.
