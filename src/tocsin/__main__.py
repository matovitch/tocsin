"""``python -m tocsin "title" "message"``."""

from __future__ import annotations

import argparse
import sys

import tocsin


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tocsin", description="Send a notification.")
    parser.add_argument("title")
    parser.add_argument("message")
    parser.add_argument("-p", "--priority", type=int, default=0)
    parser.add_argument("-c", "--config", help="TOML config path")
    parser.add_argument("--source")
    parser.add_argument("--url")
    parser.add_argument("--url-title")
    args = parser.parse_args(argv)
    results = tocsin.Tocsin.load(args.config, source=args.source).send(
        args.title,
        args.message,
        priority=args.priority,
        url=args.url,
        url_title=args.url_title,
    )
    if not results:
        print("tocsin: no backends configured", file=sys.stderr)
        return 2
    if not results.ok:
        for name, error in results.items():
            if error:
                print(f"tocsin: {name}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
