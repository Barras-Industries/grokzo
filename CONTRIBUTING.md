# Contributing

Thanks for looking. Grokzo is deliberately small; changes that keep it small and boring are the easiest to accept.

## Set up

```bash
uv sync                       # Python 3.13, dependencies from uv.lock
uv run pytest                 # the whole suite, no network, no real credentials
uv run ruff check src tests && uv run ruff format --check src tests
uv run pip-audit              # known vulnerabilities in dependencies
```

Run the server against invented data with `GROKZO_DEMO=1` (see the README).

## Rules

1. **Never add a write or money-moving capability.** No tool, method or HTTP call that moves money, touches pots,
   edits transactions, posts feed items, registers webhooks or uploads attachments. The Monzo transport allowlist in
   `src/grokzo/monzo/guard.py` is the enforcement point, and `tests/test_monzo_client.py` fails if it is widened or if
   the provider grows a write-looking method. Pull requests that change either will be declined.
2. **No real financial data** in issues, tests, fixtures, logs or screenshots. Use demo mode for screenshots.
3. **No secrets** in the repository. Configuration comes from the environment.
4. **Do not log financial content.** Log names, counts and timings, not amounts, merchants, descriptions or tokens.
   `tests/test_storage_privacy.py` checks this.
5. **The MCP layer stays bank-neutral.** Monzo-specific code lives in `src/grokzo/monzo/`; everything else uses the
   models in `src/grokzo/bank/`.
6. Add or update tests with every change; UK spelling in docs.
