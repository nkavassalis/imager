#!/usr/bin/env python3
"""Imager — entrypoint.

config -> create_app -> run. Binds 0.0.0.0 by default: Nick explicitly
approved the LAN/WireGuard bind on 2026-11-28 (the app has no auth; the
perimeter owns access — see AGENTS.md "Guardrails"). Tests still bind
loopback explicitly.
"""
import argparse

from imager.web import create_app

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8124


def main() -> None:
    ap = argparse.ArgumentParser(description="Imager")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--db", default="data/imager.sqlite")
    ap.add_argument("--data-dir", default="data/images")
    args = ap.parse_args()

    app = create_app(args.db, args.data_dir)
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()
