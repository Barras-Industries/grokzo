"""grokzo command line.

grokzo serve                 run the server
grokzo gen-secrets           print fresh values for .env
grokzo sync [--full]         sync transactions now (--full: whole history; only works in Monzo's 5-minute window)
grokzo status                print the health report
grokzo revoke-all            revoke every OAuth grant (Grok must reconnect)
grokzo monzo-disconnect      forget the stored Monzo tokens
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import secrets
import sys


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )
    # httpx logs full URLs at INFO, which would include query strings: keep it quiet.
    for noisy in ("httpx", "httpx2", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="grokzo", description="Read-only Monzo MCP server.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sub.add_parser("gen-secrets")
    sp = sub.add_parser("sync")
    sp.add_argument("--full", action="store_true")
    sub.add_parser("status")
    sub.add_parser("revoke-all")
    sub.add_parser("monzo-disconnect")
    args = ap.parse_args(argv)

    if args.cmd == "gen-secrets":
        print(f"GROKZO_SECRET_KEY={secrets.token_urlsafe(48)}")
        print(f"GROKZO_OWNER_PASSWORD={secrets.token_urlsafe(24)}")
        print(f"GROKZO_STATIC_TOKENS={secrets.token_urlsafe(32)}")
        print(f"GROKZO_HEALTH_TOKEN={secrets.token_urlsafe(32)}")
        return 0

    _setup_logging()
    from grokzo import config
    from grokzo.server.app import build_state, create_app, health_report

    try:
        settings = config.load()
    except config.ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2

    if args.cmd == "serve":
        import uvicorn

        app, _ = create_app(settings)
        uvicorn.run(
            app,
            host=settings.host,
            port=settings.port,
            proxy_headers=False,  # client IPs come from EdgeMiddleware when GROKZO_TRUST_PROXY_HEADERS=1
            server_header=False,
            access_log=False,  # EdgeMiddleware logs method, path, status, ms (no query strings)
            log_config=None,
        )
        return 0

    state = build_state(settings)
    if args.cmd == "sync":
        res = asyncio.run(state.sync.backfill() if args.full else state.sync.refresh())
        print(json.dumps(res.as_dict()))
    elif args.cmd == "status":
        print(json.dumps(asyncio.run(health_report(state)), indent=2, default=str))
    elif args.cmd == "revoke-all":
        print(f"revoked {state.oauth.revoke_all()} grants/codes")
    elif args.cmd == "monzo-disconnect":
        if hasattr(state.provider, "disconnect"):
            state.provider.disconnect()
        print("Monzo tokens removed. Stored transactions are kept.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
