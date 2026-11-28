"""Module entrypoint: `python -m imager` (the service launch shape).

run.py stays as the human-facing shim. The service is deliberately launched as
a MODULE so its argv never contains "run.py" — every house app on this box runs
a file called run.py, and a neighbour's `pkill -f run.py` once killed the wrong
server (see long-running-services skill).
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
