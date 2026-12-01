"""Fork a shoe design: a new design that starts from the newest saved state of another one.

The same shoe and cut only. The fork copies the brief, concepts, pictures, fonts and template,
and takes the newest saved scene of every right-shoe print file (main file and tongue) as
its own it001, with new print files. The left shoe is not forked: it is made from the right by
mirroring when the board needs it, so it always matches. It leaves behind the old rounds, critique, Printful photos
and upload records, the finish record and the final files, so the new shoe is scored and
finished on its own. Unsaved board drafts are not carried over. The source is not changed.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import board
import profiles
import scene_board
from new_shoe import FIRST_PORT, free_port, slug_for  # noqa: F401  (FIRST_PORT kept for callers)
from printful_http import repo_root
from scene import export_scene, latest_with, load_scene
from template_record import design_dir, product_id_of

ITERATION = "it001"
COPIED = ("01-concept", "02-template", "assets", "fonts")
TEXT = {".md", ".json", ".txt", ".svg"}


def _swap(text: str, old: str, new: str, suffix: str) -> str:
    """Point a file's text at the new design. Markdown keeps its prose: only paths and file names change."""
    if suffix == ".md":
        return text.replace(f"designs/{old}/", f"designs/{new}/").replace(f"{old}_", f"{new}_").replace(f"# {old} ", f"# {new} ")
    return text.replace(old, new)


def _copy_tree(source: Path, target: Path, old: str, new: str) -> None:
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(source)
        out = target / relative.parent / relative.name.replace(old, new)
        out.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix.lower() in TEXT:
            out.write_text(_swap(path.read_text(encoding="utf-8"), old, new, path.suffix.lower()), encoding="utf-8", newline="\n")
        else:
            shutil.copy2(path, out)


def _title(text: str) -> str:
    import re

    found = re.search(r"^#\s+(.+)$", text, re.M)
    return found.group(1).strip() if found else ""


def _write_brief(path: Path, name: str, old: str, old_name: str, iteration_note: str, changes: list[str]) -> None:
    import re

    text = path.read_text(encoding="utf-8")
    text = re.sub(r"^#\s+.+$", f"# {name} — brief", text, count=1, flags=re.M)
    text = re.sub(
        r"^\*\*Summary\*\*:\s*(.+)$",
        lambda found: f"**Summary**: A fork of {old_name}. {found.group(1)}",
        text,
        count=1,
        flags=re.M,
    )
    text = re.sub(r"^\*\*Last updated\*\*:.*$", f"**Last updated**: {time.strftime('%Y-%m-%d')}", text, count=1, flags=re.M)
    lines = "\n".join(f"- {item}" for item in changes) or "- Nothing yet. Fill in what is different about this shoe."
    text = text.rstrip() + (
        f"\n\n## Forked from\n\n"
        f"Forked from `{old}` on {time.strftime('%Y-%m-%d')}, from {iteration_note}. "
        f"The sections above are the source design's brief, kept as the starting point. "
        f"Where they say \"the customer\", they mean the source design's customer.\n\n"
        f"What is different in this fork:\n\n{lines}\n"
    )
    path.write_text(text, encoding="utf-8", newline="\n")


def fork(root: Path, source: str, name: str, slug: str | None = None, changes: list[str] | None = None) -> dict:
    """Make the fork. Returns what was done. A failed fork leaves no new folder behind."""
    slug = slug or slug_for(name)
    folder = design_dir(root, source)
    target = design_dir(root, slug)
    if not (folder / "02-template" / "catalog.json").is_file():
        raise SystemExit(f"{source} is not a design with a template: there is nothing to fork.")
    if slug == source:
        raise SystemExit("The fork needs its own name. This one gives the source's folder name.")
    if target.exists():
        raise SystemExit(f"designs/{slug} already exists. Give the fork another name or --slug.")
    product_id = product_id_of(root, source)
    steps: list[str] = []
    try:
        target.mkdir(parents=True)
        for name_ in COPIED:
            if (folder / name_).is_dir():
                _copy_tree(folder / name_, target / name_, source, slug)
        (target / "04-final").mkdir(exist_ok=True)
        (target / "03-iterations" / ITERATION).mkdir(parents=True, exist_ok=True)
        steps.append("Copied the brief, concepts, pictures, fonts and template.")

        prompts = folder / "picture-prompts.md"
        if prompts.is_file():
            text = _swap(prompts.read_text(encoding="utf-8"), source, slug, ".md")
            head, _, rest = text.partition("\n")
            note = f"\n\n> Forked from `{source}`. The entries below are the source design's, kept so a picture can be made again.\n"
            (target / "picture-prompts.md").write_text(head + note + rest, encoding="utf-8", newline="\n")

        taken: dict[str, str] = {}
        for shoe in ("R",):
            for part in profiles.part_names(product_id):
                other = board._other_part(product_id, part)
                found = latest_with(root, source, shoe, other)
                if not found:
                    continue
                scene = load_scene(folder / "03-iterations" / found, source, found, shoe, other)
                scene = json.loads(json.dumps(scene).replace(source, slug))
                if scene.get("mirrors"):
                    scene["mirrors"] = ITERATION
                export_scene(root, slug, ITERATION, scene)
                taken[f"{shoe}{'-' + other if other else ''}"] = found
        board.start_scenes(root, slug, ITERATION)
        iteration_folder = target / "03-iterations" / ITERATION
        for key in taken:
            shoe, _, other = key.partition("-")
            note = {"based_on": ITERATION, "edited_on": f"forked from {source} {taken[key]}", "shoe": shoe}
            if other:
                note["part"] = other
            name_ = f"board_{shoe}-{other}.json" if other else ("board_L.json" if shoe == "L" else "board.json")
            (iteration_folder / name_).write_text(json.dumps(note, indent=2), encoding="utf-8")
        (target / "current-iteration.txt").write_text(ITERATION + "\n", encoding="utf-8")
        if "L" in taken:
            (target / "board").mkdir(exist_ok=True)
            (target / "board" / "left-iteration.txt").write_text(ITERATION + "\n", encoding="utf-8")
        steps.append("Scenes taken from the source: " + ", ".join(f"{key} (from {value})" for key, value in sorted(taken.items())) + ".")

        brief = target / "01-concept" / "brief.md"
        old_name = slug_for(source)
        if brief.is_file():
            old_name = _title(brief.read_text(encoding="utf-8")).removesuffix(" — brief").removeprefix("Brief: ") or source
            _write_brief(brief, name, source, old_name, f"{source}'s newest saved scenes ({', '.join(sorted(set(taken.values())))})", changes or [])
            steps.append("Brief: retitled, with a Forked from section.")
        (target / "README.md").write_text(f"# {slug}\n\nStatus: forked from {source}\nCurrent best iteration: none\n", encoding="utf-8")
        record = {"forked_from": source, "date": time.strftime("%Y-%m-%d"), "scenes_from": taken, "name": name}
        (target / "01-concept" / "fork.json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return {"slug": slug, "folder": f"designs/{slug}", "forked_from": source, "steps": steps}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", help="The slug of the design to fork.")
    parser.add_argument("--name", required=True, help="The new design's name.")
    parser.add_argument("--slug", help="Folder name. Made from the name when left out.")
    parser.add_argument("--change", action="append", default=[], help="One thing that is different in this fork. Repeatable. Written into the brief.")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-board", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    result = fork(repo_root(), args.source, args.name, args.slug, args.change)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("\nNext: say what is different in the brief's Forked from section, then change the art on the board.")
    if args.no_board:
        print(f"\nOpen the board later with:\n  python .cursor/skills/shoe-designer/scripts/scene_board.py --slug {result['slug']}")
        return 0
    quiet = ["--no-browser"] if args.no_browser else []
    if scene_board.find_running() and not args.port:
        return scene_board.main(["--slug", result["slug"], "--iteration", ITERATION] + quiet)
    port = args.port or free_port()
    print(f"\nDesigner board: http://127.0.0.1:{port}  (this window keeps it running; Ctrl+C stops it)")
    return scene_board.main(["--slug", result["slug"], "--iteration", ITERATION, "--port", str(port)] + quiet)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
