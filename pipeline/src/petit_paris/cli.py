"""`petit-paris {ingest,bake,publish} --area NAME [--layer world|transit]`, and `world-digest`."""

from __future__ import annotations

import argparse
import logging
from datetime import date

from .areas import AREAS, get_area

LAYERS = ("world", "transit")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="petit-paris")
    sub = p.add_subparsers(dest="cmd", required=True)
    ing = sub.add_parser("ingest", help="download and normalize sources")
    ing.add_argument("--area", default="m1-slice", choices=sorted(AREAS))
    ing.add_argument("--only", nargs="*", help="source ids (default: those of --layer, or all)")
    ing.add_argument("--layer", choices=LAYERS, help="only the sources this layer reads")
    bk = sub.add_parser("bake", help="bake out/{world,transit}/v{build}/ from data/work/{area}/")
    bk.add_argument("--area", default="m1-slice", choices=sorted(AREAS))
    bk.add_argument("--build", help="build id (default: now + git sha)")
    bk.add_argument("--only", nargs="*", help="stages (default: those of --layer, or all)")
    bk.add_argument("--layer", choices=LAYERS, help="only this layer's stages")
    bk.add_argument("--day", type=date.fromisoformat, help="first service day (default: today)")
    pb = sub.add_parser(
        "publish", help="upload out/{layer}/v{build}/ to S3, then point assets/current.json at it"
    )
    pb.add_argument("--layer", required=True, choices=LAYERS)
    pb.add_argument("--build", help="build id (default: latest in out/{layer}/ with a manifest)")
    pb.add_argument("--bucket", help="S3 bucket (default: $PETIT_PARIS_BUCKET)")
    pb.add_argument("--keep", type=int, default=7, help="builds to keep in S3 (0: never prune)")
    pb.add_argument("--dry-run", action="store_true", help="plan and compress, upload nothing")
    sub.add_parser("world-digest", help="print a digest of the sources that trigger a world bake")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if args.cmd == "ingest":
        from . import ingest

        ingest.run(get_area(args.area), args.only, layer=args.layer)
    elif args.cmd == "bake":
        from . import bake

        bake.run(get_area(args.area), build=args.build, only=args.only, day=args.day,
                 layer=args.layer)  # fmt: skip
    elif args.cmd == "publish":
        from . import publish

        publish.run(args.layer, args.build, args.bucket, keep=args.keep, dry_run=args.dry_run)
    elif args.cmd == "world-digest":
        from .ingest.sources import world_digest

        print(world_digest())


if __name__ == "__main__":
    main()
