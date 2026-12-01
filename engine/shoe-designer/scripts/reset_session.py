"""Delete one design folder."""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
from pathlib import Path

from printful_http import repo_root
from template_record import design_dir


def _clear_read_only(function, path, _error) -> None:
    # OneDrive can mark synced folders read-only, which stops a delete on Windows.
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    function(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--slug", required=True)
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required. Deletes designs/<slug>/ permanently.",
    )
    args = parser.parse_args(argv)
    if not args.confirm:
        raise SystemExit("Pass --confirm to delete the design folder.")
    folder = design_dir(repo_root(), args.slug)
    if folder.exists():
        shutil.rmtree(folder, onexc=_clear_read_only)
    print(f"Discarded {folder}.")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
