"""Record what the customer brought: which shoe, inspiration pictures, a concept picture, a logo file.

Everything lands in the design folder and is listed in `01-concept/intake.json`.
Pictures are copied as PNG. Files are never overwritten. No Printful call is made.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

from PIL import Image, UnidentifiedImageError

import profiles
from cut_concept import _hex, cut, key_color
from printful_http import repo_root
from template_record import design_dir

MAX_SIDE = 6000
MAX_NOTE = 400
KEY_TOLERANCE = 40


def record_path(root: Path, slug: str) -> Path:
    return design_dir(root, slug) / "01-concept" / "intake.json"


def load(root: Path, slug: str) -> dict:
    """The intake record. Empty lists when the design has none yet."""
    path = record_path(root, slug)
    record = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    record.setdefault("shoe", None)
    record.setdefault("inspiration", [])
    record.setdefault("concepts", [])
    record.setdefault("logos", [])
    return record


def _save(root: Path, slug: str, record: dict) -> None:
    path = record_path(root, slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def _relative(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def open_picture(source) -> Image.Image:
    """Open a customer's picture from a path or a file object. Anything that is not a picture is refused."""
    try:
        with Image.open(source) as picture:
            picture.load()
            art = picture.convert("RGBA")
    except FileNotFoundError as exc:
        raise SystemExit(f"There is no file at {source}.") from exc
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise SystemExit(
            "That file is not a picture this skill can read. Use a PNG, JPG, or WebP. "
            "Export an SVG, PDF, or AI logo as a PNG first."
        ) from exc
    if max(art.size) > MAX_SIDE:
        art.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    return art


def _next_file(folder: Path, stem: str) -> Path:
    number = 1
    while (folder / f"{stem}-{number:02d}.png").exists():
        number += 1
    return folder / f"{stem}-{number:02d}.png"


def _entry(root: Path, out: Path, art: Image.Image, origin: str, note: str) -> dict:
    return {
        "file": _relative(root, out),
        "from": Path(origin).name,
        "pixels": list(art.size),
        "note": " ".join(note.split())[:MAX_NOTE],
        "added": date.today().isoformat(),
    }


# What the customer must be asked before any concept picture is made. Each answer is recorded with the customer's
# own words, so a forgotten question shows up as a missing answer and not as a name the agent made up.
ASKED = {
    "name": "What should we call the shoe?",
    "scene": "What is the story or scene on it (a person, place, memory, pet, mood)?",
    "sole": "What color sole and foxing?",
    "words": "Any words for the tongue or the sides, spelled exactly, or none?",
    "risk": "How bold: Safe, Bold or Wild? (Explain the three levels; Wild is the recommended first try.)",
    "logo": "Do you have a logo file, or none?",
}
TOE = "toe"  # asked later, once the scene is known: what happens at the toe end of a lace-up
TOE_QUESTION = ("What should happen at the toe end? Offer two or three ideas that fit this scene, "
                "say which you would pick, and let the customer choose or give their own.")
RISK_LEVELS = ("Safe", "Bold", "Wild")
LACE_UPS = ("high-top", "low-top")
# A pattern shoe has no scene to compose, so the chosen tile stands for the scene and the risk level.
PATTERN_ANSWERS = ("scene", "risk")
MAX_ANSWER = 600


def _brief_line(root: Path, slug: str, label: str, value: str) -> None:
    """Keep one 'Label: value' line in the brief, replacing an earlier one. Does nothing before the brief exists."""
    path = design_dir(root, slug) / "01-concept" / "brief.md"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    line = f"{label}: {value}"
    pattern = re.compile(rf"^{label}:.*$", re.M)
    text = pattern.sub(lambda _: line, text, count=1) if pattern.search(text) else text.rstrip("\n") + f"\n\n{line}\n"
    path.write_text(text, encoding="utf-8", newline="\n")


UNSAID = "Not said yet. Ask the customer."   # what new_shoe.py writes in the brief for an answer nobody has given


def _brief_section(root: Path, slug: str, heading: str, value: str, only_if: str | None = None) -> None:
    """Replace the words under one '## heading' of the brief. With only_if, only when the section holds exactly that.

    The prompts and the photo request read the brief, not intake.json. An answer recorded after the folder was
    started stayed out of it: a lace-up's prompts were written from "Not said yet", and a black sole was photographed white.
    """
    path = design_dir(root, slug) / "01-concept" / "brief.md"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    match = re.search(rf"^## {re.escape(heading)}[ \t]*\n+(.*?)(?=^## |\Z)", text, re.S | re.M)
    if match is None or (only_if is not None and match.group(1).strip() != only_if):
        return
    text = text[:match.start(1)] + value.strip() + ("\n\n" if match.end(1) < len(text) else "\n") + text[match.end(1):]
    path.write_text(text, encoding="utf-8", newline="\n")


def set_answer(root: Path, slug: str, item: str, value: str, said: str, left_to_designer: bool = False) -> dict:
    """Record one intake answer with the customer's own words. Nothing is recorded for a question never asked."""
    if item not in ASKED and item != TOE:
        raise SystemExit(f"The item is one of {', '.join([*ASKED, TOE])}.")
    value, said = " ".join(str(value or "").split()), " ".join(str(said or "").split())
    if not value:
        raise SystemExit(f"Give --value: the answer for {item}. For none, write 'none'.")
    if not said:
        raise SystemExit("Give --said: the customer's own words from the chat, quoted. "
                         "If they have not been asked yet, ask them; do not fill it in for them.")
    if item == "risk":
        level = next((name for name in RISK_LEVELS if name.lower() == value.lower()), None)
        if level is None:
            raise SystemExit("The risk level is Safe, Bold or Wild. Confirm the level with the customer by name.")
        value = level
    record = load(root, slug)
    answer = {"value": value[:MAX_ANSWER], "said": said[:MAX_ANSWER],
              "left_to_designer": bool(left_to_designer), "added": date.today().isoformat()}
    record.setdefault("answers", {})[item] = answer
    _save(root, slug, record)
    if item == "name":
        brief = design_dir(root, slug) / "01-concept" / "brief.md"
        if brief.is_file():
            text = brief.read_text(encoding="utf-8")
            brief.write_text(re.sub(r"\A# .*", lambda _: f"# {value} — brief", text, count=1), encoding="utf-8", newline="\n")
    elif item == "scene":
        # A scene given when the folder was started is the fuller one and is kept; only an unanswered brief is filled.
        _brief_section(root, slug, "Scene", answer["value"], only_if=UNSAID)
    elif item == "sole":
        # The brief starts at white before anyone is asked, so the customer's answer always replaces it.
        _brief_section(root, slug, "Sole / foxing", answer["value"].rstrip(". ").capitalize() + ".")
    elif item == "risk":
        _brief_line(root, slug, "Risk", value)
    elif item == TOE:
        _brief_line(root, slug, "Toe", value)
    return {item: answer, "still_to_ask": [name for name, _ in missing(root, slug)]}


def score_path(root: Path, slug: str, iteration: str) -> Path:
    return design_dir(root, slug) / "03-iterations" / iteration / "score.json"


def set_score(root: Path, slug: str, iteration: str, score: float, said: str) -> dict:
    """Record the score the customer confirmed for one iteration, with their own words. Needs its photos."""
    folder = score_path(root, slug, iteration).parent
    if not (folder / "mockups" / "sheet.jpg").is_file():
        raise SystemExit(f"{iteration} has no photo sheet. A score is proposed from Printful's photos, so get those first.")
    if not 1 <= score <= 10:
        raise SystemExit("The score is from 1 to 10.")
    said = " ".join(str(said or "").split())
    if not said:
        raise SystemExit("Give --said: the customer's own words confirming the score. Propose the score with your "
                         "reasons and any failed check first; if they have not answered, wait.")
    record = {"iteration": iteration, "score": score, "said": said[:MAX_ANSWER], "added": date.today().isoformat()}
    score_path(root, slug, iteration).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def confirmed_score(root: Path, slug: str, iteration: str) -> dict | None:
    """The score the customer confirmed for this iteration, or None when nobody has asked them yet."""
    path = score_path(root, slug, iteration)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def answer_of(root: Path, slug: str, item: str) -> str | None:
    """The recorded answer's value, or None when the customer has not answered it."""
    return ((load(root, slug).get("answers") or {}).get(item) or {}).get("value")


def missing(root: Path, slug: str) -> list[tuple[str, str]]:
    """The intake questions that have no recorded answer yet, with the question to ask."""
    record = load(root, slug)
    answers = record.get("answers") or {}
    # A pattern shoe, and a low-top on a ground (01-concept/ground.json), have no scene to compose.
    on_ground = (design_dir(root, slug) / "01-concept" / "ground.json").is_file()
    skipped = PATTERN_ANSWERS if record.get("pattern") or on_ground else ()
    return [(item, question) for item, question in ASKED.items() if item not in answers and item not in skipped]


def pattern_of(root: Path, slug: str) -> dict | None:
    """The repeating tile the customer chose for a pattern shoe (pattern_shoe.py choose), or None."""
    pattern = load(root, slug).get("pattern")
    return pattern if pattern and (root / pattern["file"]).is_file() else None


def _started_before_answers(root: Path, slug: str) -> bool:
    """A design whose pictures were already being made before answers were recorded keeps going as it was."""
    answers = load(root, slug).get("answers") or {}
    if any(item in answers for item in ASKED):
        return False
    stages = design_dir(root, slug) / "picture-stages.json"
    if not stages.is_file():
        return False
    data = json.loads(stages.read_text(encoding="utf-8"))
    return any(item.get("done") for entry in data.values() for item in entry.get("items", []))


def chosen_concept(root: Path, slug: str) -> Path | None:
    """The concept the customer picked (named in 01-concept/selected.md), or None before the pick."""
    folder = design_dir(root, slug) / "01-concept"
    selected = folder / "selected.md"
    if not selected.is_file():
        return None
    for name in re.findall(r"`([^`]+\.(?:png|jpe?g))`", selected.read_text(encoding="utf-8")):
        if (folder / Path(name).name).is_file():
            return folder / Path(name).name
    return None


def register_concept(root: Path, slug: str, source: Path, note: str = "") -> dict:
    """Give a generated concept its number: copy it to 01-concept/<slug>_concept-NN.png and list it. Done once per picture."""
    record = load(root, slug)
    origin = _relative(root, source)
    for entry in record["concepts"]:
        if entry.get("origin") == origin and (root / entry["file"]).is_file():
            return entry
    folder = design_dir(root, slug) / "01-concept"
    folder.mkdir(parents=True, exist_ok=True)
    out = _next_file(folder, f"{slug}_concept")
    art = open_picture(source)
    art.save(out, "PNG")
    entry = dict(_entry(root, out, art, source.name, note), uploaded=False, origin=origin)
    record["concepts"].append(entry)
    _save(root, slug, record)
    return entry


def concept_number(entry: dict) -> int:
    return int(re.search(r"_concept-(\d+)\.png$", entry["file"]).group(1))


def pick(root: Path, slug: str, number: int, said: str) -> dict:
    """Record the customer's pick of a numbered concept. It can be changed until the panel pictures are made."""
    said = " ".join(str(said or "").split())
    if not said:
        raise SystemExit("Give --said: the customer's own words picking the concept. If they have not picked, show the sheet and ask.")
    record = load(root, slug)
    entry = next((item for item in record["concepts"] if concept_number(item) == number and (root / item["file"]).is_file()), None)
    if entry is None:
        have = sorted(concept_number(item) for item in record["concepts"]) or "none yet"
        raise SystemExit(f"There is no concept {number}. Numbered concepts: {have}. Run contact_sheet.py concepts --slug {slug} "
                         "to number the generated ones, or intake.py concept for a picture the customer supplied.")
    today = date.today().isoformat()
    name = Path(entry["file"]).name
    where = "The customer supplied this picture." if entry.get("uploaded") else "It was generated for this design."
    (design_dir(root, slug) / "01-concept" / "selected.md").write_text(
        "# Selected concept\n\n"
        f"**Summary**: The customer picked concept {number}.\n"
        f"**Sources**: (source: {entry['file']})\n"
        f"**Last updated**: {today}\n\n---\n\n"
        f"`{name}` is the chosen concept, picked on {today}. {where} The customer's words: \"{said[:MAX_ANSWER]}\"\n\n"
        "It is inspiration for the panels, not a print file.\n",
        encoding="utf-8", newline="\n")
    record.setdefault("answers", {})["concept"] = {"value": entry["file"], "said": said[:MAX_ANSWER],
                                                   "left_to_designer": False, "added": today}
    _save(root, slug, record)
    result = {"chosen": entry["file"]}
    if (record["shoe"] or {}).get("style") in LACE_UPS and not answer_of(root, slug, TOE):
        result["next"] = "The toe: " + TOE_QUESTION
    return result


def gate_problems(root: Path, slug: str, stage: str) -> list[str]:
    """Why a picture stage may not be staged yet: an intake question nobody asked, no chosen concept, an undecided toe.

    Concepts and panels need every ASKED answer. Panels also need the customer's concept pick, and on a lace-up
    the toe decided with the customer. A folder with no recorded shoe is not a customer design and is not checked.
    """
    if stage not in ("concepts", "panels") or not record_path(root, slug).is_file():
        return []
    shoe = load(root, slug)["shoe"]
    if not shoe:
        return []
    command = f"intake.py answer --slug {slug} --item <item> --value \"<the answer>\" --said \"<the customer's words>\""
    problems: list[str] = []
    if not _started_before_answers(root, slug):
        gaps = missing(root, slug)
        if gaps:
            problems.append(
                "The customer has not answered these. Ask all of them in one warm message, then record each with\n  "
                + command + "\n  (add --left-to-designer when they said 'you choose'; then propose one and get their yes):\n"
                + "\n".join(f"  - {item}: {question}" for item, question in gaps))
    if stage == "panels" and chosen_concept(root, slug) is None and not (design_dir(root, slug) / "01-concept" / "ground.json").is_file():
        problems.append(
            "The customer has not picked a concept. Show the numbered sheet (contact_sheet.py concepts --slug "
            f"{slug}), then record the pick: intake.py pick --slug {slug} --number <N> --said \"<the customer's words>\"")
    # A low-top on a ground (01-concept/ground.json) has no painted toe end, so no toe to decide.
    on_ground = (design_dir(root, slug) / "01-concept" / "ground.json").is_file()
    if stage == "panels" and shoe.get("style") in LACE_UPS and not on_ground and not answer_of(root, slug, TOE):
        problems.append(
            "The toe end is not decided with the customer. " + TOE_QUESTION + "\n  Then record it: "
            + command.replace("<item>", TOE).replace("<the answer>", "<what happens at the toe>"))
    return problems


def build_problems(root: Path, slug: str) -> list[str]:
    """Why a shoe may not be built yet: an intake question the customer has not answered.

    The build scripts ask this themselves (auto_scene.build, pattern_shoe.build), so a build started by hand is
    refused exactly as run_design.py would refuse it. A folder with no recorded shoe is not a customer design,
    and a design whose pictures were made before answers were recorded keeps going as it was."""
    if not record_path(root, slug).is_file() or not load(root, slug)["shoe"] or _started_before_answers(root, slug):
        return []
    return [f"{item}: {question}" for item, question in missing(root, slug)]


def refuse_build(root: Path, slug: str) -> None:
    gaps = build_problems(root, slug)
    if gaps:
        raise SystemExit(
            "This shoe cannot be built yet, and nothing was built. The customer has not answered these. Ask all of them "
            f"in one warm message, then record each with\n  intake.py answer --slug {slug} --item <item> --value "
            "\"<the answer>\" --said \"<the customer's words>\"\n" + "\n".join(f"  - {gap}" for gap in gaps))


def note_shoe_said(root: Path, slug: str, said: str) -> None:
    """Keep the customer's own words choosing the style and the cut beside the recorded shoe."""
    record = load(root, slug)
    if record["shoe"]:
        record["shoe"]["said"] = " ".join(str(said).split())[:MAX_ANSWER]
        _save(root, slug, record)


def set_shoe(root: Path, slug: str, style: str, cut_name: str) -> dict:
    """Record the style and the cut. A shoe that is not built yet stops here, before any art is made."""
    product_id = profiles.product_for(style, cut_name)
    record = load(root, slug)
    old = record["shoe"]
    if old and int(old["product_id"]) != product_id:
        raise SystemExit(
            f"This design is already a {old['cut']} {old['style']} (product {old['product_id']}). "
            "Start a new design for a different shoe."
        )
    record["shoe"] = {"style": style, "cut": cut_name, "product_id": product_id}
    _save(root, slug, record)
    return record["shoe"]


def shoe_of(root: Path, slug: str) -> dict | None:
    return load(root, slug)["shoe"]


def add_inspiration(root: Path, slug: str, art: Image.Image, origin: str, note: str = "") -> dict:
    """Keep a picture the customer brought for mood, theme, or colors. It is not the concept."""
    folder = design_dir(root, slug) / "01-concept" / "inspiration"
    folder.mkdir(parents=True, exist_ok=True)
    out = _next_file(folder, f"{slug}_inspiration")
    art.save(out, "PNG")
    record = load(root, slug)
    entry = _entry(root, out, art, origin, note)
    record["inspiration"].append(entry)
    _save(root, slug, record)
    return entry


def add_concept(root: Path, slug: str, art: Image.Image, origin: str, note: str = "", select: bool = False) -> dict:
    """Keep the customer's own picture of a concept shoe beside the generated concepts."""
    folder = design_dir(root, slug) / "01-concept"
    folder.mkdir(parents=True, exist_ok=True)
    selected = folder / "selected.md"
    if select and selected.exists():
        raise SystemExit("This design already has a chosen concept. Edit 01-concept/selected.md to change it.")
    out = _next_file(folder, f"{slug}_concept")
    art.save(out, "PNG")
    record = load(root, slug)
    entry = dict(_entry(root, out, art, origin, note), uploaded=True)
    record["concepts"].append(entry)
    _save(root, slug, record)
    if select:
        today = date.today().isoformat()
        selected.write_text(
            "# Selected concept\n\n"
            "**Summary**: The customer supplied this picture of a concept shoe and chose it as the concept.\n"
            f"**Sources**: (source: {entry['file']})\n"
            f"**Last updated**: {today}\n\n---\n\n"
            f"`{out.name}` is the chosen concept. The customer uploaded it on {today}."
            + (f" Their note: {entry['note']}" if entry["note"] else "")
            + "\n\nIt is inspiration for the panels, not a print file.\n",
            encoding="utf-8",
        )
    return entry


def _see_through(art: Image.Image) -> bool:
    return art.getchannel("A").getextrema()[0] < 250


def _flat_background(art: Image.Image) -> tuple[int, int, int] | None:
    """The corner color, when all four corners agree. A photo has no flat background to clear."""
    rgb = art.convert("RGB")
    w, h = rgb.size
    corners = [rgb.getpixel(point) for point in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    key = key_color(art)
    if all(max(abs(a - b) for a, b in zip(corner, key)) <= KEY_TOLERANCE for corner in corners):
        return key
    return None


def add_logo(root: Path, slug: str, art: Image.Image, origin: str, key: str = "auto", note: str = "") -> dict:
    """Keep the customer's logo as a cut-out. The newest logo is the one the board places."""
    cleared = None
    if key == "auto":
        cleared = None if _see_through(art) else _flat_background(art)
    elif key != "none":
        cleared = _hex(key)
    if cleared is not None:
        art = cut(art, cleared, KEY_TOLERANCE, 0.6)
    box = art.getchannel("A").getbbox()
    if box is None:
        raise SystemExit("Nothing was left of the logo after its background was cleared. Try --key none.")
    art = art.crop(box)
    folder = design_dir(root, slug) / "assets" / "logo"
    folder.mkdir(parents=True, exist_ok=True)
    out = _next_file(folder, f"{slug}_logo")
    art.save(out, "PNG")
    record = load(root, slug)
    entry = _entry(root, out, art, origin, note)
    entry["background_cleared"] = None if cleared is None else "#%02X%02X%02X" % cleared
    record["logos"].append(entry)
    _save(root, slug, record)
    return entry


def logo_file(root: Path, slug: str) -> Path | None:
    """The customer's newest logo file, or None when the design has none."""
    for entry in reversed(load(root, slug)["logos"]):
        path = root / entry["file"]
        if path.is_file():
            return path
    return None


def inspiration_files(root: Path, slug: str) -> list[Path]:
    folder = design_dir(root, slug) / "01-concept" / "inspiration"
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.iterdir() if path.suffix.lower() == ".png")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    shoe = commands.add_parser("shoe", help="Record the style and the cut.")
    shoe.add_argument("--style", choices=profiles.STYLES, required=True)
    shoe.add_argument("--cut", choices=profiles.CUTS, required=True)

    inspiration = commands.add_parser("inspiration", help="Add a picture for mood, theme, or colors.")
    concept = commands.add_parser("concept", help="Add the customer's own picture of a concept shoe.")
    concept.add_argument("--select", action="store_true", help="Also make it the chosen concept.")
    logo = commands.add_parser("logo", help="Add the customer's logo file.")
    logo.add_argument("--key", default="auto", help="auto, none, or a #RRGGBB background color to clear.")
    for command in (inspiration, concept, logo):
        command.add_argument("--image", required=True, help="The customer's file. It is copied, not moved.")
        command.add_argument("--note", default="", help="What the customer said about it.")
    commands.add_parser("show", help="Print the intake record.")
    answer = commands.add_parser("answer", help="Record one intake answer, with the customer's own words.")
    answer.add_argument("--item", required=True, choices=[*ASKED, TOE])
    answer.add_argument("--value", required=True, help="The answer. 'none' when the customer wants none.")
    answer.add_argument("--said", required=True, help="The customer's own words from the chat, quoted.")
    answer.add_argument("--left-to-designer", action="store_true",
                        help="The customer was asked and said 'you choose'. The value is the choice they agreed to.")
    commands.add_parser("missing", help="List the intake questions the customer has not answered yet.")
    picked = commands.add_parser("pick", help="Record the customer's pick of a numbered concept.")
    picked.add_argument("--number", type=int, required=True, help="The concept's number on the sheet.")
    picked.add_argument("--said", required=True, help="The customer's own words picking it.")
    scored = commands.add_parser("score", help="Record the score the customer confirmed, before the finish.")
    scored.add_argument("--iteration", required=True)
    scored.add_argument("--score", type=float, required=True, help="1 to 10, as you proposed it and they agreed.")
    scored.add_argument("--said", required=True, help="The customer's own words confirming the score.")
    for command in commands.choices.values():
        command.add_argument("--slug", required=True)

    args = parser.parse_args(argv)
    root = repo_root()
    if args.command == "shoe":
        result = set_shoe(root, args.slug, args.style, args.cut)
    elif args.command == "show":
        result = load(root, args.slug)
    elif args.command == "answer":
        result = set_answer(root, args.slug, args.item, args.value, args.said, args.left_to_designer)
    elif args.command == "pick":
        result = pick(root, args.slug, args.number, args.said)
    elif args.command == "score":
        result = set_score(root, args.slug, args.iteration, args.score, args.said)
    elif args.command == "missing":
        gaps = dict(missing(root, args.slug))
        if (load(root, args.slug)["shoe"] or {}).get("style") in LACE_UPS and not answer_of(root, args.slug, TOE):
            gaps[TOE] = TOE_QUESTION + " (Needed before the panel pictures, not before the concepts.)"
        result = {"still_to_ask": gaps}
    else:
        art = open_picture(args.image)
        if args.command == "inspiration":
            result = add_inspiration(root, args.slug, art, args.image, args.note)
        elif args.command == "concept":
            result = add_concept(root, args.slug, art, args.image, args.note, args.select)
        else:
            result = add_logo(root, args.slug, art, args.image, args.key, args.note)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
