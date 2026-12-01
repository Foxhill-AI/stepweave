"""See how much room the designs take, remove a design's old iterations, or delete a whole design.

    cleanup.py list                         every design, its size, and what could be removed
    cleanup.py prune --slug <slug>          show which old iterations would be removed
    cleanup.py prune --slug <slug> --confirm    remove them
    cleanup.py delete --slug <slug>         show what deleting the whole design removes
    cleanup.py delete --slug <slug> --confirm   delete it

Nothing is removed without --confirm, and a removal cannot be undone. Close the designer
board for that design first.

prune keeps every iteration the design still stands on: the current one, the newest one, the
approved one, the newest saved copy of each print file for each shoe, the one the left shoe
rests on or mirrors, the one a board draft was started from, the one with the newest Printful
photos, and any the final files name. --keep-last N also keeps the N newest.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import board
import profiles
import showcase
from printful_http import repo_root
from reset_session import _clear_read_only
from scene import latest_with, scene_file
from template_record import ITERATION, design_dir, product_id_of


def size_of(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file()) if path.is_dir() else 0


def megabytes(count: int) -> str:
    return f"{count / 1e6:.1f} MB"


def iterations(root: Path, slug: str) -> list[str]:
    parent = design_dir(root, slug) / "03-iterations"
    if not parent.is_dir():
        return []
    return sorted(path.name for path in parent.iterdir() if path.is_dir() and ITERATION.fullmatch(path.name))


def _parts(root: Path, slug: str) -> list[str | None]:
    """The print files this shoe has: None is the main one."""
    try:
        product_id = product_id_of(root, slug)
        return [board._other_part(product_id, name) for name in profiles.part_names(product_id)]
    except (SystemExit, KeyError):
        return [None]


def keep_reasons(root: Path, slug: str, keep_last: int = 1) -> dict[str, list[str]]:
    """Each iteration that must stay, and why."""
    folder = design_dir(root, slug)
    names = iterations(root, slug)
    reasons: dict[str, list[str]] = {}

    def keep(name: str | None, why: str) -> None:
        if name in names and why not in reasons.setdefault(name, []):
            reasons[name].append(why)

    for name in names[-max(1, keep_last):]:
        keep(name, "newest")
    current = folder / "current-iteration.txt"
    if current.is_file():
        keep(current.read_text(encoding="utf-8").strip(), "the current iteration")
    stop = board.stop_record(root, slug) or {}
    keep(str(stop.get("iteration") or ""), "the approved iteration")
    for part in _parts(root, slug):
        label = f"the {part}" if part else "the main print file"
        for shoe, side in (("R", "right"), ("L", "left")):
            found = latest_with(root, slug, shoe, part)
            keep(found, f"newest {side} copy of {label}")
            if shoe == "L" and found:
                # The left shoe follows the right scene it was mirrored from.
                path = scene_file(folder / "03-iterations" / found, slug, found, "L", part)
                mirrors = json.loads(path.read_text(encoding="utf-8")).get("mirrors")
                keep(str(mirrors or ""), "the right shoe the left was mirrored from")
    left = folder / "board" / "left-iteration.txt"
    if left.is_file():
        keep(left.read_text(encoding="utf-8").strip(), "the left shoe rests on it")
    if (folder / "board").is_dir():
        for draft in (folder / "board").glob("draft_*.json"):
            try:
                keep(str(json.loads(draft.read_text(encoding="utf-8")).get("based_on") or ""), "a board draft was started from it")
            except ValueError:
                continue
    keep((board.latest_photos(root, slug) or {}).get("iteration"), "the newest Printful photos")
    source = folder / "04-final" / "source.md"
    if source.is_file():
        for name in re.findall(r"\bit\d{3}\b", source.read_text(encoding="utf-8")):
            keep(name, "the final files came from it")
    return reasons


def prune_plan(root: Path, slug: str, keep_last: int = 1) -> dict:
    folder = design_dir(root, slug)
    if not folder.is_dir():
        raise SystemExit(f"No design named {slug}.")
    reasons = keep_reasons(root, slug, keep_last)
    parent = folder / "03-iterations"
    rows = []
    for name in iterations(root, slug):
        rows.append({"iteration": name, "bytes": size_of(parent / name), "keep": name in reasons, "why": reasons.get(name, [])})
    return {
        "slug": slug,
        "iterations": rows,
        "remove": [row["iteration"] for row in rows if not row["keep"]],
        "frees": sum(row["bytes"] for row in rows if not row["keep"]),
        "total": size_of(folder),
    }


def prune(root: Path, slug: str, keep_last: int = 1, confirm: bool = False) -> dict:
    plan = prune_plan(root, slug, keep_last)
    plan["removed"] = []
    if not confirm:
        return plan
    parent = design_dir(root, slug) / "03-iterations"
    for name in plan["remove"]:
        target = (parent / name).resolve()
        # Only ever an itNNN folder directly inside this design's 03-iterations.
        if target.parent != parent.resolve() or not ITERATION.fullmatch(target.name):
            raise SystemExit(f"Refusing to remove {target}.")
        shutil.rmtree(target, onexc=_clear_read_only)
        plan["removed"].append(name)
    return plan


def overview(root: Path) -> list[dict]:
    parent = root / "designs"
    rows = []
    for folder in sorted(path for path in parent.iterdir() if path.is_dir()) if parent.is_dir() else []:
        slug = folder.name
        name, _ = showcase._brief(folder)
        plan = prune_plan(root, slug)
        stop = board.stop_record(root, slug)
        final = (folder / "04-final").is_dir() and any((folder / "04-final").glob("*_FINAL_*.png"))
        rows.append({
            "slug": slug,
            "name": name,
            "status": "finished" if final else "approved" if stop else "in progress" if name else "trial, no brief",
            "bytes": plan["total"],
            "iterations": len(plan["iterations"]),
            "removable": len(plan["remove"]),
            "frees": plan["frees"],
        })
    return rows


def _print_overview(rows: list[dict]) -> None:
    print(f"{'Design':<28} {'Status':<16} {'Size':>9}  {'Iterations':>10}  Old iterations that could go")
    for row in rows:
        could = f"{row['removable']} ({megabytes(row['frees'])})" if row["removable"] else "none"
        print(f"{row['slug']:<28} {row['status']:<16} {megabytes(row['bytes']):>9}  {row['iterations']:>10}  {could}")
    print(f"\nAll designs: {megabytes(sum(row['bytes'] for row in rows))}. "
          f"Pruning every design would free {megabytes(sum(row['frees'] for row in rows))}.")


def _print_plan(plan: dict, confirm: bool) -> None:
    for row in plan["iterations"]:
        verdict = "keep  " if row["keep"] else ("REMOVED" if confirm else "remove")
        print(f"  {row['iteration']}  {megabytes(row['bytes']):>9}  {verdict}  {'; '.join(row['why'])}")
    if not plan["remove"]:
        print(f"\nNothing to remove. Every iteration of {plan['slug']} is still in use.")
    elif confirm:
        print(f"\nRemoved {len(plan['removed'])} iterations of {plan['slug']} and freed {megabytes(plan['frees'])}.")
    else:
        print(f"\nThis would remove {len(plan['remove'])} iterations and free {megabytes(plan['frees'])} of {megabytes(plan['total'])}.")
        print("Their scenes, critiques, print files, and Printful photos would be gone for good. Nothing was removed. Add --confirm to remove them.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="Every design, its size, and what could be removed.")
    one = commands.add_parser("prune", help="Remove a design's old iterations.")
    one.add_argument("--slug", required=True)
    one.add_argument("--keep-last", type=int, default=1, help="Also keep this many of the newest iterations. Default 1.")
    one.add_argument("--confirm", action="store_true", help="Remove them. Without this, only show what would go.")
    gone = commands.add_parser("delete", help="Delete a whole design.")
    gone.add_argument("--slug", required=True)
    gone.add_argument("--confirm", action="store_true", help="Delete it. Without this, only show what would go.")
    args = parser.parse_args(argv)
    root = repo_root()
    if args.command == "list":
        _print_overview(overview(root))
        return 0
    if args.command == "prune":
        if args.keep_last < 1:
            raise SystemExit("--keep-last is 1 or more.")
        _print_plan(prune(root, args.slug, args.keep_last, args.confirm), args.confirm)
        return 0
    folder = design_dir(root, args.slug)
    parent = (root / "designs").resolve()
    if not folder.is_dir() or folder.resolve().parent != parent:
        raise SystemExit(f"No design named {args.slug}.")
    name, _ = showcase._brief(folder)
    final = (folder / "04-final").is_dir() and any((folder / "04-final").glob("*_FINAL_*.png"))
    described = f"{args.slug}{f' ({name})' if name else ''}: {megabytes(size_of(folder))}, {len(iterations(root, args.slug))} iterations"
    if not args.confirm:
        print(f"This would delete the whole design {described}.")
        if final:
            print("It has final print files. They would be deleted too.")
        print("Nothing was deleted. Add --confirm to delete it for good.")
        return 0
    shutil.rmtree(folder, onexc=_clear_read_only)
    print(f"Deleted {described}.")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
