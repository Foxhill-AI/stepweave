"""Rename a design's folder, for a shoe that got its name after its folder.

    rename_shoe.py --slug zelij-step-high-top --to zahra            what would change; nothing is touched
    rename_shoe.py --slug zelij-step-high-top --to zahra --confirm  do it

The design is copied to designs/<new>/ with the old slug swapped for the new one in file names
(`<old>_it002_R.png`) and in stored paths (`designs/<old>/...`), then the old folder is removed.
Prose is left alone: only paths and file-name prefixes change. If the copy fails, nothing is removed.

It does not commit. In a repository the old files show as deleted and the new ones as added; commit
them together. Files outside the design that name the old folder are listed for you to correct.
Close the designer board for the design first.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

from printful_http import repo_root
from template_record import design_dir

TEXT = {".md", ".json", ".txt", ".svg", ".html"}
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
LOOK_IN = ("brands", "docs", "designs")   # where other files may name the old folder


def _swap(text: str, old: str, new: str) -> str:
    """Paths, file-name prefixes, a stored `"slug"`, and a first-line title that is the slug. Prose is left alone."""
    text = text.replace(f"designs/{old}/", f"designs/{new}/").replace(f"{old}_", f"{new}_")
    text = text.replace(f'"slug": "{old}"', f'"slug": "{new}"')
    return re.sub(rf"\A# {re.escape(old)}(?=\s)", f"# {new}", text)


def _plan(source: Path, old: str, new: str) -> tuple[list[tuple[Path, Path]], int]:
    """Every file with where it goes, and how many text files have a path to change."""
    moves, edits = [], 0
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(source)
        moves.append((path, relative.parent / relative.name.replace(f"{old}_", f"{new}_")))
        if path.suffix.lower() in TEXT:
            text = path.read_text(encoding="utf-8")
            edits += _swap(text, old, new) != text
    return moves, edits


def mentions(root: Path, old: str) -> list[str]:
    """Text files outside the design that name its folder."""
    found = []
    for top in LOOK_IN:
        for path in sorted((root / top).rglob("*")) if (root / top).is_dir() else []:
            if not path.is_file() or path.suffix.lower() not in TEXT or (root / "designs" / old) in path.parents:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if f"designs/{old}" in text or f"`{old}`" in text:
                found.append(path.relative_to(root).as_posix())
    return found


def _remove(folder: Path) -> int:
    """Remove the old folder. Returns how many folders are left when another program holds them; files left are an error."""
    for _ in range(4):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return 0
        time.sleep(1)
    files = [path for path in folder.rglob("*") if path.is_file()]
    if files:
        raise SystemExit(f"The copy is complete, but {len(files)} file(s) in {folder.name} could not be removed (the first: "
                         f"{files[0].name}). Close whatever has them open and delete designs/{folder.name} by hand.")
    return 1 + sum(1 for _ in folder.rglob("*"))


def rename(root: Path, old: str, new: str, confirm: bool = False) -> dict:
    source, target = design_dir(root, old), design_dir(root, new)
    if not source.is_dir():
        raise SystemExit(f"There is no design at designs/{old}.")
    if not SLUG.fullmatch(new):
        raise SystemExit("The new folder name is lowercase letters and numbers joined by hyphens, like night-watchman.")
    if new == old:
        raise SystemExit("That is the name it already has.")
    if target.exists():
        raise SystemExit(f"designs/{new} already exists. Pick another name.")
    moves, edits = _plan(source, old, new)
    report = {"from": f"designs/{old}", "to": f"designs/{new}", "files": len(moves),
              "file_names_changed": sum(1 for path, out in moves if path.name != out.name),
              "files_with_paths_changed": edits, "also_names_the_old_folder": mentions(root, old), "done": False}
    if not confirm:
        report["next"] = "Nothing was changed. Run it again with --confirm."
        return report
    try:
        for path, relative in moves:
            out = target / relative
            out.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix.lower() in TEXT:
                out.write_text(_swap(path.read_text(encoding="utf-8"), old, new), encoding="utf-8", newline="\n")
            else:
                shutil.copy2(path, out)
        copied = sum(1 for path in target.rglob("*") if path.is_file())
        if copied != len(moves):
            raise SystemExit(f"The copy holds {copied} files, not {len(moves)}.")
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    left = _remove(source)
    report["done"] = True
    if left:
        report["old_folder"] = (f"Every file moved, but {left} empty folder(s) under designs/{old} are held by another program "
                                "(a file sync, or an open window). Remove the empty designs/" + old + " folder by hand.")
    report["next"] = "Not committed. Correct the files listed under also_names_the_old_folder, then commit the rename."
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True, help="The folder name the design has now.")
    parser.add_argument("--to", required=True, help="The folder name it should have.")
    parser.add_argument("--confirm", action="store_true", help="Do it. Without this, only what would change is printed.")
    args = parser.parse_args(argv)
    print(json.dumps(rename(repo_root(), args.slug, args.to, args.confirm), indent=2))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
