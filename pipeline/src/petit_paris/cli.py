"""`petit-paris {ingest,bake,publish} --area NAME`."""

from __future__ import annotations

import argparse
import logging
from datetime import date

from .areas import AREAS, get_area


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="petit-paris")
    sub = p.add_subparsers(dest="cmd", required=True)
    ing = sub.add_parser("ingest", help="download and normalize sources")
    ing.add_argument("--area", default="m1-slice", choices=sorted(AREAS))
    ing.add_argument("--only", nargs="*", help="source ids (default: all)")
    bk = sub.add_parser("bake", help="bake out/v{build}/ from data/work/{area}/")
    bk.add_argument("--area", default="m1-slice", choices=sorted(AREAS))
    bk.add_argument("--build", help="build id (default: now + git sha)")
    bk.add_argument("--only", nargs="*", help="stages (default: all)")
    bk.add_argument("--day", type=date.fromisoformat, help="first service day (default: today)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    area = get_area(args.area)
    if args.cmd == "ingest":
        from . import ingest

        ingest.run(area, args.only)
    elif args.cmd == "bake":
        from . import bake

        bake.run(area, build=args.build, only=args.only, day=args.day)


if __name__ == "__main__":
    main()
