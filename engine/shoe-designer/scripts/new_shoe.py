"""Start a new shoe design in one step, from its name to an open designer board.

It records the shoe, copies the customer's pictures, writes the brief, fetches the
template from Printful, writes the blank scene for every print file, and opens the
designer board. Run it again with the same name to pick up where it stopped: a step
that is already done is skipped, and nothing is overwritten.

Run with no options in a terminal, or with --ask, and it asks for each answer.
"""

from __future__ import annotations

import argparse
import json
import re
import socket
import sys
import time
from pathlib import Path

import board
import catalog
import intake
import profiles
import scene_board
from printful_http import repo_root
from template_record import design_dir, write_design

FIRST_PORT = 8765
ITERATION = "it001"


def slug_for(name: str) -> str:
    """Becca's Christmas Shoe -> beccas-christmas-shoe."""
    text = re.sub(r"['’`]", "", name.lower())
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    if not slug:
        raise SystemExit("The name needs at least one letter or number.")
    return slug


def free_port(first: int = FIRST_PORT) -> int:
    """The first port from `first` up that no board is using."""
    for port in range(first, first + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise SystemExit(f"No free port between {first} and {first + 49}. Close a designer board and run again.")


def brief_text(name: str, shoe: dict, answers: dict, pictures: list[str], logo: str | None) -> str:
    """The brief, in the page format the vault uses. Blank answers are marked so they get filled in."""
    title = profiles.profile(int(shoe["product_id"]))["title"]
    unsaid = intake.UNSAID      # intake.py answer fills a section that still holds exactly this
    summary = answers.get("scene") or f"A new design on the {title}."
    summary = re.split(r"(?<=[.!?])\s+", summary.strip())[0]
    sources = "Customer request in chat, " + time.strftime("%Y-%m-%d") + "."
    sources += "".join(f" (source: {picture})" for picture in pictures)
    tongue = answers.get("tongue")
    lettering = answers.get("lettering") or ("None on the shoe's sides." if tongue else unsaid)
    if tongue:
        lettering += f"\n\nThe tongue says `{tongue}`, in place of the default logo."
    if logo:
        logo_words = f"The customer's logo file: `{logo}`."
    elif tongue:
        logo_words = f"No logo file was given. The tongue's logo spot carries the word `{tongue}`."
    else:
        logo_words = "No logo file was given. The shoe carries the default StepWeave wordmark until the customer says otherwise."
    taken = "\n".join(f"- `{Path(picture).name}`: reference only. It is never a print layer; the art is drawn new." for picture in pictures)
    return "\n".join([
        f"# {name} — brief",
        "",
        f"**Summary**: {summary}",
        f"**Sources**: {sources}",
        f"**Last updated**: {time.strftime('%Y-%m-%d')}",
        "",
        "---",
        "",
        "## Shoe",
        "",
        f"{title.capitalize()}, Printful product {shoe['product_id']}.",
        "",
        "## Who it is for",
        "",
        answers.get("who") or unsaid,
        "",
        "## Scene",
        "",
        answers.get("scene") or unsaid,
        "",
        "## Style",
        "",
        answers.get("style_words") or unsaid,
        "",
        "## Lettering",
        "",
        lettering,
        "",
        "## Logo",
        "",
        logo_words,
        "",
        "## Sole / foxing",
        "",
        (answers.get("sole") or "white").strip().capitalize() + ".",
        "",
        "## What was taken from each picture",
        "",
        taken or "No pictures were given.",
        "",
        "## Notes",
        "",
        "- Content rule: not checked yet. Check the idea and every picture against it before any art is made.",
        "",
    ])


def _set_tongue_word(root: Path, slug: str, word: str) -> str:
    """Put the customer's word on the default logo, as an unsaved board edit. Returns what happened."""
    product_id = int(intake.shoe_of(root, slug)["product_id"])
    for part in profiles.part_names(product_id):
        try:
            draft = board.load_draft(root, slug, ITERATION, "R", part)
        except SystemExit:
            continue
        logo = next((layer for layer in draft["scene"]["layers"] if layer["kind"] == "logo" and not layer.get("file")), None)
        if logo is None:
            continue
        if logo.get("text") == word:
            return f"The logo already says {word}."
        scene = draft["scene"]
        zone = board.logo_zone(root, slug, "R", logo.get("placement", "toe"), int(scene["print_px"]))
        notes: list[str] = []
        try:
            # Wording too wide for the spot makes the logo smaller, and says so in `notes`.
            board.update_layer(draft, logo["name"], {"text": word}, board.text_palette(root, slug), None, lambda spot: zone, notes)
        except SystemExit:
            return f"{word} does not fit the logo spot. Change the wording on the board."
        board.save_draft(root, slug, draft)
        size = ", made smaller to fit" if notes else ""
        return f"The logo says {word}{size}. It is an unsaved edit on the board; Save iteration keeps it."
    return "This shoe starts with no wordmark logo, so the word was not placed. Use + Logo on the board."


def start(root: Path, name: str, style: str, cut: str, answers: dict, pictures: list[Path], logo: Path | None, slug: str | None = None) -> dict:
    """Do every step that is not done yet. Returns the slug and one line per step."""
    slug = slug or slug_for(name)
    design = design_dir(root, slug)
    steps: list[str] = []

    shoe = intake.set_shoe(root, slug, style, cut)
    steps.append(f"Shoe: {profiles.profile(int(shoe['product_id']))['title']} (product {shoe['product_id']}).")

    record = intake.load(root, slug)
    have = {entry.get("from") for entry in record.get("inspiration", [])}
    for picture in pictures:
        if picture.name in have:
            steps.append(f"Picture {picture.name}: already copied.")
            continue
        entry = intake.add_inspiration(root, slug, intake.open_picture(picture), picture.name)
        steps.append(f"Picture {picture.name}: copied to {entry['file']}.")
    logo_path = intake.logo_file(root, slug)
    if logo and logo_path is None:
        intake.add_logo(root, slug, intake.open_picture(logo), logo.name)
        logo_path = intake.logo_file(root, slug)
        steps.append(f"Logo {logo.name}: copied.")

    brief = design / "01-concept" / "brief.md"
    if brief.is_file():
        steps.append("Brief: already written. Left as it is.")
    else:
        kept = [str(path.relative_to(root)).replace("\\", "/") for path in intake.inspiration_files(root, slug)]
        logo_words = str(logo_path.relative_to(root)).replace("\\", "/") if logo_path else None
        brief.parent.mkdir(parents=True, exist_ok=True)
        brief.write_text(brief_text(name, shoe, answers, kept, logo_words), encoding="utf-8", newline="\n")
        steps.append("Brief: written from your answers.")

    if (design / "02-template" / "catalog.json").is_file():
        steps.append("Template: already fetched.")
    else:
        write_design(root, slug, catalog.build_catalog(int(shoe["product_id"])))
        steps.append("Template: fetched from Printful.")

    written = board.start_scenes(root, slug, ITERATION)
    current = design / "current-iteration.txt"
    if not current.is_file():
        current.write_text(ITERATION + "\n", encoding="utf-8")
    steps.append(f"Blank print files: {', '.join(written)}." if written else "Blank print files: already there.")

    if answers.get("tongue"):
        steps.append("Tongue: " + _set_tongue_word(root, slug, answers["tongue"]))
    return {"slug": slug, "folder": str(design.relative_to(root)).replace("\\", "/"), "steps": steps}


def _ask(label: str, default: str = "") -> str:
    hint = f" [{default}]" if default else ""
    try:
        return input(f"{label}{hint}: ").strip() or default
    except EOFError:
        return default


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", help="The design's name, as the customer says it.")
    parser.add_argument("--style", choices=profiles.STYLES)
    parser.add_argument("--cut", choices=profiles.CUTS)
    parser.add_argument("--slug", help="Folder name. Made from the name when left out.")
    parser.add_argument("--picture", action="append", default=[], help="An inspiration picture. Repeatable. Copied, not moved.")
    parser.add_argument("--logo", help="The customer's logo file.")
    parser.add_argument("--who", default="", help="Who the shoe is for, and the occasion.")
    parser.add_argument("--scene", default="", help="What the customer wants on the shoe, in their words.")
    parser.add_argument("--look", default="", help="The art style, in the customer's words.")
    parser.add_argument("--lettering", default="", help="Words on the sides of the shoe, or that there are none.")
    parser.add_argument("--tongue", default="", help="A word for the logo spot, in place of the default logo.")
    parser.add_argument("--sole", default="white", help="Sole color. White unless the customer says otherwise.")
    parser.add_argument("--port", type=int, default=0, help="Board port. The first free one from 8765 when left out. Ignored when a board is already running: the design opens on it.")
    parser.add_argument("--no-board", action="store_true", help="Set the design up but do not open the board.")
    parser.add_argument("--no-browser", action="store_true", help="Serve the board without opening a browser window.")
    parser.add_argument("--ask", action="store_true", help="Ask for every answer that was not given as an option.")
    args = parser.parse_args(argv)

    given = sys.argv[1:] if argv is None else argv
    if hasattr(sys.stdout, "reconfigure"):
        # The board keeps this process running, so show each line as it is printed.
        sys.stdout.reconfigure(line_buffering=True)
    asking = args.ask or (not given and sys.stdin.isatty())
    if asking:
        args.name = args.name or _ask("Name of the design")
        args.style = args.style or _ask(f"Shoe style ({', '.join(profiles.STYLES)})")
        args.cut = args.cut or _ask(f"Cut ({', '.join(profiles.CUTS)})")
        args.who = args.who or _ask("Who is it for, and the occasion")
        args.scene = args.scene or _ask("What should be on the shoe")
        args.look = args.look or _ask("Art style")
        args.lettering = args.lettering or _ask("Words on the sides of the shoe", "none")
        args.tongue = args.tongue or _ask("A word for the logo spot (blank keeps the default logo)")
        args.sole = _ask("Sole color", args.sole)
        if not args.picture:
            more = _ask("Inspiration pictures, separated by ; (blank for none)")
            args.picture = [item.strip().strip('"') for item in more.split(";") if item.strip()]
    if not args.name or not args.style or not args.cut:
        raise SystemExit("Give --name, --style and --cut. There is no default shoe.")
    if args.style not in profiles.STYLES or args.cut not in profiles.CUTS:
        raise SystemExit(f"The style is one of {', '.join(profiles.STYLES)} and the cut is one of {', '.join(profiles.CUTS)}.")
    pictures = [Path(item) for item in args.picture]
    logo = Path(args.logo) if args.logo else None
    for path in [*pictures, *([logo] if logo else [])]:
        if not path.is_file():
            raise SystemExit(f"{path} is not a file.")

    root = repo_root()
    answers = {
        "who": args.who, "scene": args.scene, "style_words": args.look,
        "lettering": args.lettering, "tongue": args.tongue, "sole": args.sole,
    }
    result = start(root, args.name, args.style, args.cut, answers, pictures, logo, args.slug)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(
        "\nNext, with the designer: check the content rule, write the palette, and make the concept pictures.\n"
        "The board opens on blank print files; the art is placed after a concept is chosen."
    )
    if args.no_board:
        print(f"\nOpen the board later with:\n  python .cursor/skills/shoe-designer/scripts/scene_board.py --slug {result['slug']}")
        return 0
    running = scene_board.find_running()
    if running and not args.port:
        return scene_board.main(["--slug", result["slug"], "--iteration", ITERATION] + (["--no-browser"] if args.no_browser else []))
    port = args.port or free_port()
    print(f"\nDesigner board: http://127.0.0.1:{port}  (this window keeps it running; Ctrl+C stops it)")
    board_args = ["--slug", result["slug"], "--iteration", ITERATION, "--port", str(port)]
    return scene_board.main(board_args + (["--no-browser"] if args.no_browser else []))


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
