"""Single entry point: ``python tools/moodboard.py <command>``."""

from __future__ import annotations

import argparse
import sys

from mb import __version__, build
from mb.config import Config


def _cmd_build(args: argparse.Namespace, cfg: Config) -> int:
    changed = build.run(cfg)
    print(f"build: {changed} file(s) updated in {cfg.public}")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="moodboard", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="publish site/ into public/")
    b.set_defaults(func=_cmd_build)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return args.func(args, Config.load())


if __name__ == "__main__":
    sys.exit(main())
