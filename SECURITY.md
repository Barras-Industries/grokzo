# Security policy

Grokzo handles bank data. Please report security problems privately.

## Reporting

Email the maintainer (address in the repository profile) with "Grokzo security" in the subject. Include what you
found, how to reproduce it, and the version or commit. Please do not open a public issue for a vulnerability, and
never include real financial data or real tokens in a report.

You should get an acknowledgement within a few days. This is a one-person project, so fixes are best effort.

## Scope

In scope: anything that lets someone other than the owner read data through Grokzo, obtain or forge tokens, bypass
the owner consent step, make Grokzo call a Monzo endpoint outside its read-only allowlist, or leak financial data or
secrets into logs.

Out of scope: Monzo's and xAI's own services, and attacks that require control of the owner's server or `.env`.

## Summary of the design

- Read-only by construction: the Monzo HTTP transport allows only six GET endpoints and the token exchange
  (`src/grokzo/monzo/guard.py`).
- Single owner: OAuth codes are only issued after the owner signs in and approves (`src/grokzo/auth/`).
- Secrets only in the environment. Monzo tokens, which Grokzo must send to Monzo, are encrypted at rest (reversibly,
  with a key from the environment). OAuth tokens Grokzo issues and only verifies are stored as SHA-256 hashes.
- Logs carry method, path, status and tool names only.
- Dependencies are locked (`uv.lock`) and checked with `pip-audit`.

The full threat model, including exactly what Grok receives, is in [docs/SECURITY.md](docs/SECURITY.md).
