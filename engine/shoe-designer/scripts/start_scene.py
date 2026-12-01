"""Write a blank right-shoe scene for every print file the shoe has.

A slip-on has one print file per shoe. A lace-up has two: the quarters, and the
vamp with the tongue. Each blank scene holds the locked guide layer. The tongue
scene also starts with the logo, which the customer can remove. A print file
that already has a saved scene is left alone.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import board
from printful_http import repo_root


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True)
    parser.add_argument("--iteration", default="it001")
    args = parser.parse_args(argv)
    root = repo_root()
    written = board.start_scenes(root, args.slug, args.iteration)
    print(json.dumps({"iteration": args.iteration, "written": written}, indent=2))
    if not written:
        print("Every print file already has a saved scene. Nothing was written.")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
