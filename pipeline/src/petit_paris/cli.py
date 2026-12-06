"""`petit-paris {ingest,bake,publish} --area NAME`."""

from __future__ import annotations

import argparse
import logging

from .areas import AREAS, get_area


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="petit-paris")
    sub = p.add_subparsers(dest="cmd", required=True)
    ing = sub.add_parser("ingest", help="download and normalize sources")
    ing.add_argument("--area", default="m1-slice", choices=sorted(AREAS))
    ing.add_argument("--only", nargs="*", help="source ids (default: all)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    area = get_area(args.area)
    if args.cmd == "ingest":
        from . import ingest

        ingest.run(area, args.only)


if __name__ == "__main__":
    main()
