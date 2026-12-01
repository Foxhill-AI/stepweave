"""Run a design from intake to finished, stopping only where the customer decides.

Run the same command again and again. Each run looks at what the design already has, does every
step it is allowed to, and stops at the first decision that is the customer's. It prints what it
did, how long each step took, and what it is waiting for.

    run_design.py --slug S --name "..." --style high-top --cut mens --picture f.png --who "..." \
                  --scene "..." --look "..." --tongue "Words" --sole Black --subject "a red-cloaked figure"
        Start: records the shoe, the brief and the template. Stops if the content rule blocks the idea.
    ... --concept chosen.png
        A concept picture the customer supplied and chose. A pick from the generated concepts is
        recorded with intake.py pick, not here.
    ... --approve-pictures
        The customer's one yes to send the staged prompts and their reference pictures to Google Gemini.
    ... --approve-send
        The customer's yes to host the print files at a public address and ask Printful for photos.
    ... --approve-finish [--reason "the customer's words"] [--attribution "Co-Authored-By: ..."]
        The customer's Approve: writes the critique, confirms the stop, writes the final files,
        rebuilds the collection page and commits the design. Nothing is pushed. It is refused until
        the score the customer confirmed is recorded: intake.py score --slug S --iteration itNNN
        --score 8 --said "their words".

The order, and where it can stop:
 1. start            (needs --style --cut; --name can wait)           content rule checked
 2. concept          WAITS until the customer has picked a concept (intake.py pick, or --concept)
 3. palette          sampled from the pictures
 4. panels           WAITS for --approve-pictures; then the backdrops and the subject are generated
 5. build            auto_scene.py: scenes, tongue wording, print files, build sheet; measure_checks.py
                     (--rebuild builds again as a new iteration; --mirror yes and --heel-band-mm N adjust it)
 6. photos           WAITS for --approve-send; then one photo sheet (mockups/sheet.jpg)
 7. finish           WAITS for the confirmed score (intake.py score), then --approve-finish

A pattern shoe (one repeating tile over the whole shoe) skips steps 2 and 4. Once the customer's tile is
recorded with pattern_shoe.py choose, step 3 samples the palette from the tile and step 5 lays the tile
with pattern_shoe.py. The two customer gates that remain are the same: --approve-send and --approve-finish.

--iteration itNNN names the iteration for the photos and the finish when it is not the one this run built,
for example after the customer saved a newer one on the board.

A slip-on takes the same steps. It has no tongue, so --tongue is not used: words for the side of the shoe go in
with --side-text "WORDS", spelled exactly, and --subject-on is toe (the default) or outside. Its concept is not
read under the lace-up grid.

Any shoe with a --subject needs --setting "...": the background in words, without the subject. Its background
prompts are written from the setting alone. It also needs --colors "...": the background's colors in your own
words, each with its thing, read off the chosen concept. No hex values are sent.

Low-top, high-top and slip-on. The designer board stays available at any point.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import re
import sys
import time
from pathlib import Path

from PIL import Image

import agent_runs
import auto_scene
import board
import board_mockup
import concept_overlay
import contact_sheet
import gen_image
import intake
import measure_checks
import new_shoe
import pattern_shoe
from printful_http import repo_root
from template_record import design_dir, iteration_dir

RUN_FILE = "run.json"
NOT_NAMED = "Not named yet"
PALETTE_SIZE = 9
ACCENTS = 3


# ---------------------------------------------------------------- run record

def _run_path(root: Path, slug: str) -> Path:
    return design_dir(root, slug) / "01-concept" / RUN_FILE


def _load(root: Path, slug: str) -> dict:
    path = _run_path(root, slug)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _save(root: Path, slug: str, run: dict) -> None:
    path = _run_path(root, slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


class Waiting(Exception):
    """The run needs the customer to decide something."""

    def __init__(self, what: str, show: list[str], then: str):
        super().__init__(what)
        self.what, self.show, self.then = what, show, then


# ---------------------------------------------------------------- palette

_HUES = ((15, "red"), (40, "orange"), (65, "yellow"), (95, "lime"), (150, "green"), (185, "teal"),
         (205, "cyan"), (255, "blue"), (290, "violet"), (335, "magenta"), (361, "red"))


def _color_name(rgb: tuple[int, int, int]) -> str:
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    shade = "deep " if v < 0.35 else "dark " if v < 0.55 else "pale " if (v > 0.85 and s < 0.45) else ""
    if s < 0.2 and v < 0.5 or s < 0.12:
        return {"deep ": "black", "dark ": "charcoal", "pale ": "white"}.get(shade, "gray")
    hue = next(name for limit, name in _HUES if h * 360 < limit)
    if hue == "orange" and shade in ("deep ", "dark "):
        return "dark brown" if shade == "deep " else "brown"     # a dark orange is what anyone would call brown
    return f"{shade}{hue}"


CANVAS_TOLERANCE = 22          # how far (per channel, summed by Pillow) a studio background may drift from the picture's edge
CANVAS_SHARE = (0.08, 0.92)    # the shoe is between these shares of a concept picture, or the picture is not a studio shot
CANVAS_MIN_SHARE = 0.012       # a color family this large on the canvas is one of the shoe's colors
NO_COLOR = ("black", "charcoal", "gray", "white")   # outlines, shadows, the sole and the lining edge: not canvas colors


def printed_canvas(picture: Image.Image):
    """Which pixels of a concept picture are the shoe's printed canvas: true/false per pixel, or None.

    A concept is a studio shot: a shoe on a plain background. The background is flooded in from the picture's
    edges, and the sole, the elastic and the shadow (pale or gray, with almost no color) are dropped. None when
    the picture has no plain background round a shoe, so the caller reads all of it.
    """
    import numpy as np
    from PIL import ImageDraw

    work = picture.convert("RGB").copy()
    width, height = work.size
    key = (255, 0, 254)
    for x, y in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1),
                 (width // 2, 0), (width // 2, height - 1), (0, height // 2), (width - 1, height // 2)):
        if work.getpixel((x, y)) != key:
            ImageDraw.floodfill(work, (x, y), key, thresh=CANVAS_TOLERANCE)
    shoe = ~(np.asarray(work) == np.array(key)).all(axis=2)
    if not CANVAS_SHARE[0] < float(shoe.mean()) < CANVAS_SHARE[1]:
        return None
    rgb = np.asarray(picture.convert("RGB"), dtype=float) / 255
    high, low = rgb.max(axis=2), rgb.min(axis=2)
    saturation = np.where(high > 0, (high - low) / np.maximum(high, 1e-6), 0)
    return shoe & ~((saturation < 0.15) & (high > 0.5))


def canvas_palette(picture: Path, count: int = PALETTE_SIZE + ACCENTS) -> list[tuple[int, int, int]] | None:
    """The colors printed on a concept shoe's canvas, or None when the picture is not a studio shot of a shoe.

    Median cut over the whole picture averaged a concept's colors with its studio background and its sole: both
    sloth shoes got a gray "yellow" and no purple. Here only the canvas is read, its pixels are grouped by the
    name of their color (deep blue, violet, magenta, yellow), and each family gives its own middle color.
    """
    import numpy as np

    with Image.open(picture) as source:
        small = source.convert("RGB").resize((320, max(1, 320 * source.height // max(1, source.width))), Image.Resampling.BOX)
    canvas = printed_canvas(small)
    if canvas is None or not canvas.any():
        return None
    pixels = np.asarray(small)[canvas]
    families: dict[str, list] = {}
    for rgb in pixels:
        families.setdefault(_color_name(tuple(int(v) for v in rgb)), []).append(rgb)
    kept = [(len(group), name, group) for name, group in families.items()
            if name not in NO_COLOR and len(group) >= CANVAS_MIN_SHARE * len(pixels)]
    # Small bright colors (yellow stars, a red nose cone) carry a picture on few pixels: count them three times over.
    def weight(item) -> float:
        _h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in np.median(item[2], axis=0)))
        return item[0] * (3 if s > 0.5 and v > 0.6 else 1)

    kept.sort(key=lambda item: -weight(item))
    colors = [tuple(int(round(v)) for v in np.median(group, axis=0)) for _, _, group in kept[:count]]
    # How much of the canvas each color covers, for the page: the prompts say which colors are the ground of the
    # picture and which are accents (auto_scene._color_words).
    CANVAS_SHARES.clear()
    CANVAS_SHARES.update({color: len(group) / len(pixels) for color, (_, _, group) in zip(colors, kept[:count])})
    return sorted(colors, key=lambda rgb: colorsys.rgb_to_hsv(*(c / 255 for c in rgb))[2]) or None


CANVAS_SHARES: dict[tuple[int, int, int], float] = {}   # the last canvas_palette's colors and their share of the canvas


def sample_palette(pictures: list[Path], count: int = PALETTE_SIZE) -> list[tuple[int, int, int]]:
    """The main colors of the pictures. Near-white and gray studio backgrounds and soles are left out."""
    from measure_checks import _lab
    import numpy as np

    pixels = []
    for path in pictures:
        with Image.open(path) as source:
            small = source.convert("RGB").resize((160, 160 * source.height // max(1, source.width) or 1), Image.Resampling.BOX)
        pixels.append(small.quantize(colors=28, method=Image.Quantize.MEDIANCUT).convert("RGB"))
    counts: dict[tuple[int, int, int], int] = {}
    for image in pixels:
        for n, rgb in image.getcolors(maxcolors=100000):
            h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
            if s < 0.12 and v > 0.55:
                continue   # a studio background or a white sole
            counts[rgb] = counts.get(rgb, 0) + n
    def apart(rgb, others) -> bool:
        return all(np.linalg.norm(_lab(np.array(rgb)) - _lab(np.array(other))) > 14 for other in others)

    chosen: list[tuple[int, int, int]] = []
    for rgb, _ in sorted(counts.items(), key=lambda item: -item[1]):
        if apart(rgb, chosen):
            chosen.append(rgb)
        if len(chosen) == count:
            break
    # Small bright accents (a glow, a cloak, lit moss) cover few pixels but carry the picture. Median cut
    # averages them away, so find them in the raw pixels: saturated, bright, grouped by hue.
    bins: dict[int, list] = {}
    for path in pictures:
        with Image.open(path) as source:
            raw = np.asarray(source.convert("RGB").resize((200, 200), Image.Resampling.BOX)).reshape(-1, 3) / 255
        hsv = np.array([colorsys.rgb_to_hsv(*px) for px in raw])
        keep = (hsv[:, 1] > 0.6) & (hsv[:, 2] > 0.6)
        for px, h in zip(raw[keep], hsv[keep, 0]):
            bins.setdefault(int(h * 24) % 24, []).append(px)
    for _, pxs in sorted(bins.items(), key=lambda item: -len(item[1])):
        if len(pxs) < 12 or len(chosen) >= count + ACCENTS:
            continue
        rgb = tuple(int(round(v * 255)) for v in np.mean(pxs, axis=0))
        if apart(rgb, chosen):
            chosen.append(rgb)
    return sorted(chosen, key=lambda rgb: colorsys.rgb_to_hsv(*(c / 255 for c in rgb))[2])


def write_palette(root: Path, slug: str, name: str, sole: str, pictures: list[Path], concept: Path | None = None) -> Path:
    """Write palette.md. With `concept`, a scene shoe's chosen concept, the colors are read from that picture's
    printed canvas alone; a picture that is not a studio shot of a shoe, and a pattern shoe's tile, are read whole."""
    colors = canvas_palette(concept) if concept is not None else None
    from_canvas = colors is not None     # false when the concept is not a studio shot and was read whole
    shares: dict[str, float] = {}
    if colors is not None:
        pictures = [concept]
        shares = {"#%02X%02X%02X" % rgb: share for rgb, share in CANVAS_SHARES.items()}
    else:
        colors = sample_palette(pictures)
    names: dict[str, int] = {}
    rows = []
    for rgb in colors:
        label = _color_name(rgb)
        names[label] = names.get(label, 0) + 1
        rows.append(((label.capitalize() if names[label] == 1 else f"{label.capitalize()} {names[label]}"), "#%02X%02X%02X" % rgb))
    refs = ", ".join(f"(source: {p.resolve().relative_to(root.resolve()).as_posix()})" for p in pictures)
    lines = [
        f"# {name} — palette", "",
        "**Summary**: Shoe colors sampled from the customer's pictures, plus the only colors lettering may use.",
        f"**Sources**: {refs}",
        f"**Last updated**: {time.strftime('%Y-%m-%d')}", "", "---", "",
        "## Shoe colors", "",
        ("Hex values were sampled by `run_design.py` from the printed canvas of the chosen concept alone: its studio "
         "background, sole and outlines were left out." if from_canvas else
         "Hex values were sampled from the pictures by `run_design.py`. Studio backgrounds and white soles were left out."), "",
        "| Role | Hex | Where it shows |", "|---|---|---|",
        *[f"| {label} | `{hexa}` | " + (f"{shares[hexa] * 100:.0f}% of the printed canvas." if hexa in shares
                                          else "Sampled from the pictures.") + " |" for label, hexa in rows],
        f"| Sole and foxing | `{'#000000' if 'black' in sole.lower() else '#FFFFFF'}` | {sole or 'White'}, as the customer asked. Shown by the mockup variant, not printed. |",
        "", "## Text color template", "",
        "Lettering may use only these colors.", "", "| Hex | Drawn from |", "|---|---|",
        "| `#FFFFFF` | White |", "| `#000000` | Black |",
        *[f"| `{hexa}` | {label} |" for label, hexa in rows if hexa not in ("#FFFFFF", "#000000")],
        "", "## Related pages", "", "- [[brief]]", ""]
    path = design_dir(root, slug) / "01-concept" / "palette.md"
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return path


# ---------------------------------------------------------------- the steps

def _timed(run: dict, name: str, seconds: float, note: str = "") -> None:
    run.setdefault("log", []).append({"step": name, "seconds": round(seconds, 1), "note": note, "at": time.strftime("%Y-%m-%d %H:%M:%S")})


def _approve_and_run(root: Path, slug: str, stage: str, say) -> list[str]:
    gen_image.approve_stage(root, slug, stage)
    return gen_image.run_stage(root, slug, stage, gen_image.DEFAULT_MODEL, say)


def _unmade(root: Path, slug: str) -> list[str]:
    """Pictures of the staged panels stage that were never made: listed, not done, and with no file in assets/raw.

    The backdrops are sent first and the subject and a side object after them. A run that stopped between the two
    left every backdrop in place, and the next run built a shoe with no subject. A picture asked for again
    (--redo) has its earlier file, so it is not counted here."""
    stage = gen_image._stages(root, slug).get("panels") or {}
    return [item["name"] for item in stage.get("items", [])
            if not item.get("done") and auto_scene.newest_raw(root, slug, item["name"]) is None]


def _prompt_inputs(run: dict, concept: Path | None, subject_on: str) -> dict:
    """Everything the automatic panel prompts are written from. When it changes, the staged prompts are stale."""
    words = {key: run.get(key) or "" for key in ("subject", "subject_ref", "side_object", "setting", "colors", "toe_only",
                                             "feature")}
    return {**words, "subject_on": subject_on, "concept": concept.name if concept else "",
            "ground": run.get("ground") or "", "inside_subject": run.get("inside_subject") or "",
            "front_subject": run.get("front_subject") or ""}


def _write_ground(root: Path, slug: str, run: dict) -> None:
    """Keep a low-top's ground and its three subjects where the prompts and the build read them."""
    subjects = {"outside": run.get("subject") or "", "inside": run.get("inside_subject") or "",
                "front": run.get("front_subject") or ""}
    path = design_dir(root, slug) / "01-concept" / auto_scene.GROUND_FILE
    path.write_text(json.dumps({"ground": run["ground"], "subjects": subjects}, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8", newline="\n")


def _blocked_words(root: Path, slug: str, run: dict, args: argparse.Namespace) -> str | None:
    """The content rule over every word that reaches a prompt or the shoe: the brief, what the run was given
    (subject, setting, colors, words), the note for a picture asked for again, and each recorded intake answer."""
    said = [run.get(key) for key in ("subject", "setting", "colors", "toe_only", "feature", "side_object", "side_text",
                                    "tongue_text")]
    said.append(getattr(args, "redo_note", None))
    said += [answer.get("value") for answer in (intake.load(root, slug).get("answers") or {}).values()
             if isinstance(answer, dict)]
    return board_mockup.blocked(root, slug) or agent_runs.content_rule_hit("\n".join(str(item) for item in said if item))


def _photo_sheet(folder: Path) -> bool:
    """True when the iteration has its photo sheet. Photos saved without one get theirs made here, from the files."""
    mockups = folder / "mockups"
    if not (mockups / "sheet.jpg").is_file() and any(mockups.glob("*.jpg")):
        try:
            contact_sheet.photo_sheet(mockups)
        except (SystemExit, OSError):
            pass
    return (mockups / "sheet.jpg").is_file()


def advance(root: Path, slug: str, args: argparse.Namespace) -> dict:
    run = _load(root, slug)
    done: list[str] = []
    design = design_dir(root, slug)
    say = lambda text: None  # noqa: E731

    def step(name: str, started: float, note: str = "") -> None:
        _timed(run, name, time.time() - started, note)
        _save(root, slug, run)
        done.append(f"{name}" + (f": {note}" if note else ""))

    try:
        # 1. start
        if not (design / "01-concept" / "brief.md").is_file():
            t = time.time()
            missing = [flag for flag, value in (("--style", args.style), ("--cut", args.cut)) if not value]
            if missing:
                raise SystemExit(f"A new design needs {', '.join(missing)}.")
            shoe_said = " ".join(str(getattr(args, "shoe_said", None) or "").split())
            if not shoe_said:
                # The shoe is the customer's first decision. A brand's earlier shoes, or the likeliest cut, do not answer it.
                raise SystemExit("A new design needs --shoe-said: the customer's own words choosing the style and the cut "
                                 "(\"a men's slip-on\"). If they have not said men's or women's, or which style, ask; "
                                 "never take the cut from a brand's earlier shoes. Nothing was started.")
            # A shoe may start before it has a name: the folder takes the working slug, the brief says so, and
            # nothing is built until the customer's name is recorded with intake.py answer --item name.
            call = ["--name", args.name or NOT_NAMED, "--style", args.style, "--cut", args.cut, "--slug", slug,
                    "--no-board", "--no-browser"]
            for flag in ("who", "scene", "look", "lettering", "tongue", "sole", "logo"):
                if getattr(args, flag):
                    call += [f"--{flag}", getattr(args, flag)]
            for picture in args.picture or []:
                call += ["--picture", picture]
            if new_shoe.main(call):
                raise SystemExit("new_shoe.py did not finish.")
            intake.note_shoe_said(root, slug, shoe_said)
            run.update({"started": time.strftime("%Y-%m-%d %H:%M:%S"), "name": args.name or slug, "sole": args.sole or "White",
                        "tongue_text": args.tongue or "", "subject": args.subject or "", "mirror": "no"})
            if args.subject_picture:
                before = set((design / "01-concept" / "inspiration").glob("*.png"))
                intake.main(["inspiration", "--slug", slug, "--image", args.subject_picture, "--note", "Reference for drawing the main subject only."])
                added = sorted(set((design / "01-concept" / "inspiration").glob("*.png")) - before)
                if added:
                    run["subject_ref"] = added[0].resolve().relative_to(root.resolve()).as_posix()
            step("start", t)
        run.setdefault("name", slug)
        named = intake.answer_of(root, slug, "name")
        if named:
            run["name"] = named
        sole = intake.answer_of(root, slug, "sole")
        if sole:
            run["sole"] = sole      # the customer's recorded answer, over the start's default of white
        if args.subject:
            run["subject"] = args.subject
        if args.tongue:
            run["tongue_text"] = args.tongue
        if args.subject_on:
            run["subject_on"] = args.subject_on
        if args.side_text:
            run["side_text"] = args.side_text
        # getattr: callers that build their own arguments (the step checks) predate these.
        for flag in ("setting", "colors", "toe_only", "feature", "ground", "inside_subject", "front_subject"):
            if getattr(args, flag, None):
                run[flag] = " ".join(str(getattr(args, flag)).split())
        # getattr: callers that build their own arguments (the step checks) predate these two.
        if getattr(args, "side_object", None):
            run["side_object"] = args.side_object
        if getattr(args, "side_object_at", None):
            auto_scene.place_of(args.side_object_at)        # refused here when it is not two shares
            run["side_object_at"] = args.side_object_at
        slip_on = auto_scene.is_slip_on(root, slug)
        low_top = not slip_on and "vamp" in auto_scene.tongue_pieces(root, slug)
        if run.get("ground") and not low_top:
            raise SystemExit("--ground is for a low-top: one ground on every piece, with a subject on each. "
                             "A slip-on and a high-top take a painted scene.")
        if run.get("ground"):
            _write_ground(root, slug, run)
        if slip_on and run.get("tongue_text"):
            raise SystemExit("A slip-on has no tongue. Give the words for the side of the shoe with --side-text, "
                             "or leave the words out.")
        if not slip_on and run.get("side_text"):
            raise SystemExit("--side-text is for a slip-on. A lace-up's words go on the tongue: --tongue.")
        subject_on = run.get("subject_on") or ("toe" if slip_on else "outside")
        if subject_on not in (("toe", "outside") if slip_on else ("outside", "vamp")):
            raise SystemExit(f"--subject-on {subject_on} is not a place on this shoe. "
                             + ("A slip-on takes toe or outside." if slip_on else "A lace-up takes outside or vamp."))
        hit = _blocked_words(root, slug, run, args)
        if hit:
            raise SystemExit(f"The content rule blocks this idea ({hit}). Change the brief, the words given to this run "
                             "or the recorded answer that names it, before any picture is made.")

        # 2. concept
        if args.concept and intake.chosen_concept(root, slug) is None:
            t = time.time()
            said = " ".join(str(getattr(args, "concept_said", None) or "").split())
            intake.main(["concept", "--slug", slug, "--image", args.concept, "--select", "--note",
                         f"Chosen by the customer: \"{said}\"" if said else "Chosen by the customer."])
            step("concept", t, Path(args.concept).name)
        concept = intake.chosen_concept(root, slug)
        pattern = intake.pattern_of(root, slug) if concept is None else None
        asked = [item for item, _ in intake.missing(root, slug)]
        # A low-top on a ground needs no concept: a uniform shoe is a ground and a logo, and nothing is composed.
        grounded = auto_scene.ground_spec(root, slug) is not None
        if grounded and concept is None and pattern is None and asked:
            raise Waiting(f"Ask the customer for: {', '.join(asked)} (intake.py missing --slug {slug}).", [],
                          f"record each with intake.py answer, then run_design.py --slug {slug}")
        if pattern is not None and asked:
            raise Waiting(f"Ask the customer for: {', '.join(asked)} (intake.py missing --slug {slug}).", [],
                          f"record each with intake.py answer, then run_design.py --slug {slug}")
        if concept is None and pattern is None and not grounded:
            # Four ways on from here. Each is its own numbered line, because the last three were once buried in one
            # sentence and two test shoes had to find them in a docstring.
            pattern_asks = [item for item in asked if item not in intake.PATTERN_ANSWERS]
            raise Waiting(
                "The kind of shoe is settled and the customer picks: a concept, their own concept picture, or a pattern."
                + (f" First ask the customer for: {', '.join(asked)} (intake.py missing --slug {slug})."
                   + (f" A pattern shoe is not asked for {' or '.join(intake.PATTERN_ANSWERS)}: for one, ask only "
                      f"{', '.join(pattern_asks) or 'nothing more'}." if set(asked) & set(intake.PATTERN_ANSWERS) else "")
                   if asked else ""),
                ["styles/slip-on.md" if slip_on else "lace-up-prompt-checklist.md",
                 f"designs/{slug}/01-concept/{slug}_concepts-sheet.jpg (once made)"],
                "one of these four.\n"
                f"  1. Concepts made here: write and stage the concept prompts (gen_image.py stage/approve/run --stage concepts), "
                f"contact_sheet.py concepts --slug {slug}, then intake.py pick --slug {slug} --number <N> --said \"<their words>\".\n"
                f"  2. The customer's own picture of a concept shoe (no concepts are made): run_design.py --slug {slug} "
                f"--concept <their file> --concept-said \"<their words choosing it>\".\n"
                f"  3. A repeating tile, no scene. From a brand: pattern_shoe.py pick --slug {slug} --brand <brand>. A tile the "
                f"customer brings: pattern_shoe.py bring --slug {slug} --tile <their file> --name \"<what they call it>\" "
                f"--motifs-across <N> --motif <star>, then pattern_shoe.py trial --slug {slug} --tile <the copy> --scale <inches...> "
                f"(the picker needs two tiles or more; one brought tile goes straight to the scale sheet). Then record it: "
                f"pattern_shoe.py choose --slug {slug} --tile <file> --scale <inches, the width of one motif> --said \"<their words>\".\n"
                f"  4. One large picture laid once, not tiled (a sky): pattern_shoe.py trial --slug {slug} --untiled --tile <picture> "
                f"--picture-in <widths>, then choose with --untiled --picture-in <inches>.")

        # 3. palette
        palette = design / "01-concept" / "palette.md"
        if not palette.is_file():
            t = time.time()
            inspiration = sorted((design / "01-concept" / "inspiration").glob("*.png"))
            first = concept if pattern is None else root / pattern["file"]
            pictures = [picture for picture in (first, *inspiration, intake.logo_file(root, slug)) if picture is not None]
            write_palette(root, slug, run["name"], run.get("sole", ""), pictures, concept if pattern is None else None)
            step("palette", t, "sampled from the pictures")

        # 4. panels
        on_ground = auto_scene.ground_spec(root, slug) is not None
        if low_top and pattern is None and not on_ground and not any(
                auto_scene.newest_raw(root, slug, name) for name in auto_scene.BACKDROPS.values()):
            # Decided by Reid on 2026-11-23, after six rounds of low-top scenes that never agreed at the seams.
            raise SystemExit(
                "A low-top is pattern-first: one ground on every piece, and small accents on top of it if the customer "
                "wants them. Give --ground \"<a quiet all-over pattern in words, small things from the story scattered "
                "evenly; or one color with its hex value>\". The accents are optional and stay small: --subject \"<one "
                "thing for the outside>\", --inside-subject \"<one for the inside>\", --front-subject \"<one for the "
                "front, seen from above>\". The tongue carries the ground and the logo. Nothing was staged.")
        raw = design / "assets" / "raw"
        have = pattern is not None or (all(
            auto_scene.newest_raw(root, slug, name) for name in auto_scene.backdrop_names(root, slug).values())
            and not _unmade(root, slug))
        redo = list(getattr(args, "redo", None) or [])
        if have and redo:
            if pattern is not None:
                raise SystemExit("--redo asks for a scene shoe's panel picture again. A pattern shoe has none.")
            # One picture again, from the automatic prompt as it is now (the setting, the colors and --toe-only may have
            # changed), with one sentence saying what was wrong. The others are kept. Nothing is sent before the yes.
            staged = auto_scene.cmd_prompts(root, slug, run.get("subject") or None, None,
                                            (root / run["subject_ref"]) if run.get("subject_ref") else None,
                                            subject_on, run.get("side_object") or None,
                                            run.get("setting") or None, run.get("colors") or None,
                                            run.get("toe_only") or None, redo, getattr(args, "redo_note", None),
                                            run.get("feature") or None)
            run["redo"] = staged["staged"]
            run["prompt_notes"] = staged.get("notes") or []
            _save(root, slug, run)
        if have and run.get("redo"):
            if not args.approve_pictures or redo:
                raise Waiting(f"The customer approves sending the prompts for {', '.join(run['redo'])} again to Google Gemini. "
                              "Each new picture is saved beside the old one, which is kept.",
                              [gen_image._rel(root, gen_image.prompts_page(root, slug, "panels"))],
                              f"run_design.py --slug {slug} --approve-pictures")
            t = time.time()
            made = _approve_and_run(root, slug, "panels", say)
            step("panels", t, f"{len(made)} generated again: {', '.join(run.pop('redo'))}")
            args.rebuild = True                      # the new picture is built as a new iteration
            _save(root, slug, run)
        if not have:
            stage = gen_image._stages(root, slug).get("panels")
            inputs = _prompt_inputs(run, concept, subject_on)
            # Prompts this program staged are written again when what they were written from has changed (the
            # setting, the colors, the subject, the concept). Prompts staged by hand carry no record and are left.
            stale = bool(stage) and run.get("prompt_inputs") is not None and run["prompt_inputs"] != inputs
            if not stage or stale:
                # The grid reading is of a lace-up's outside view. A slip-on's pictures are written without it.
                missing = None if slip_on or on_ground else concept_overlay.reading_problem(root, slug, concept)
                if missing:
                    raise Waiting("A helper reads the chosen concept under the grid, so the panels are written from where "
                                  "things sit in it. " + missing, [], f"run_design.py --slug {slug}")
                staged = auto_scene.cmd_prompts(root, slug, run.get("subject") or None, None,
                                                (root / run["subject_ref"]) if run.get("subject_ref") else None,
                                                subject_on, run.get("side_object") or None,
                                                run.get("setting") or None, run.get("colors") or None,
                                                run.get("toe_only") or None, feature=run.get("feature") or None)
                run["prompt_notes"] = staged.get("notes") or []
                run["prompt_inputs"] = inputs
                _save(root, slug, run)
            if stale:
                # The customer's yes covers the page they saw. These prompts are new, so they see the page again.
                raise Waiting("The panel prompts were written again, because what they are written from changed. "
                              "The customer approves sending these prompts and their pictures to Google Gemini."
                              + "".join(f" {note}" for note in run.get("prompt_notes") or []),
                              [gen_image._rel(root, gen_image.prompts_page(root, slug, "panels"))],
                              f"run_design.py --slug {slug} --approve-pictures")
            if not args.approve_pictures:
                raise Waiting("The customer approves sending the panel prompts and their pictures to Google Gemini."
                              + "".join(f" {note}" for note in run.get("prompt_notes") or []),
                              [gen_image._rel(root, gen_image.prompts_page(root, slug, "panels"))],
                              f"run_design.py --slug {slug} --approve-pictures")
            t = time.time()
            made = _approve_and_run(root, slug, "panels", say)
            step("panels", t, f"{len(made)} generated")
            if run.get("built"):
                args.rebuild = True     # new pictures on a shoe built before (its prompts changed): build them, as a new iteration

        # 5. build
        if args.mirror:
            run["mirror"] = args.mirror
        if not run.get("built") or args.rebuild:
            t = time.time()
            iteration = board.next_iteration(root, slug)
            if pattern is not None:
                report = pattern_shoe.build(root, slug, iteration)
            else:
                report = auto_scene.build(root, slug, iteration, run.get("mirror", "no"), run.get("tongue_text") or None,
                                          subject_on, args.heel_band_mm, run.get("side_text") or None,
                                          auto_scene.place_of(run.get("side_object_at")))
                if report.get("side_refit"):
                    run["side_refit"] = {"iteration": iteration, **report["side_refit"]}
                run["side_faults"] = {"iteration": iteration, "faults": report.get("side_faults") or []}
            measured = measure_checks.measure(root, slug, iteration)
            heel = (measured["checks"].get("inside-seam") or {}).get("heel_delta_e")
            if (pattern is None and not slip_on and args.heel_band_mm is None and heel is not None
                    and heel > measure_checks.HEEL_DE):
                # A dark side beside a pale one: the usual fade leaves a hard line at the heel (Fox Orchard: 13.5 at
                # 18 mm, 5.4 at 45 mm). Built once more with the wide fade, as the next iteration; the first is kept.
                # The wide fade costs a plain stretch at the heel end of each side, so it is used only when measured.
                narrow, iteration = iteration, board.next_iteration(root, slug)
                report = auto_scene.build(root, slug, iteration, run.get("mirror", "no"), run.get("tongue_text") or None,
                                          subject_on, auto_scene.HEEL_WIDE_MM, run.get("side_text") or None,
                                          auto_scene.place_of(run.get("side_object_at")))
                measured = measure_checks.measure(root, slug, iteration)
                report.setdefault("warnings", []).append(
                    f"The two sides differed in color at the heel in {narrow} (the seam measured {heel:g}), so {iteration} "
                    f"fades each to one shared color over {auto_scene.HEEL_WIDE_MM:g} mm in place of "
                    f"{auto_scene.HEEL_BAND_MM:g} mm. The heel end of each side is plainer for it.")
            run["build_warnings"] = report.get("warnings") or []     # a pattern shoe's too: a tile whose edges do not join
            run["built"] = iteration
            run["build_sheet"] = report["sheet"]     # before the step is saved: a stop straight after once lost it
            step("build", t, f"{iteration}; measured failures: {measured['failed'] or 'none'}")
        iteration = args.iteration or run["built"]
        folder = iteration_dir(root, slug, iteration)
        if not folder.is_dir():
            raise SystemExit(f"There is no iteration {iteration} in designs/{slug}/03-iterations.")

        # 6. photos
        if not _photo_sheet(folder):
            if any((folder / "mockups").glob("*.jpg")):
                raise SystemExit(f"{iteration} has Printful's photos in designs/{slug}/03-iterations/{iteration}/mockups, "
                                 "but none of them is a named view (outside, inside, front, heel), so there is no photo "
                                 "sheet. Nothing was asked for again. Look at the files there; to ask Printful again, "
                                 "move them out of that folder first.")
            refuse_side_faults(run, slug, iteration, getattr(args, "faults_said", None))
            if not args.approve_send:
                raise Waiting("The customer approves hosting the print files at a public address and asking Printful for photos. "
                              "They have seen the build sheet, and heard about "
                              + ("any failed check." if slip_on or pattern is not None else "the toe and any failed seam check.")
                              + (" Pass these build warnings on first: " + " | ".join(run["build_warnings"])
                                 if run.get("build_warnings") else ""),
                              [run["build_sheet"]] if run.get("build_sheet") else [],
                              f"run_design.py --slug {slug} --approve-send")
            t = time.time()
            board_mockup.send(root, slug, iteration, None)
            if not _photo_sheet(folder):
                raise SystemExit(f"Printful's photos for {iteration} were saved in designs/{slug}/03-iterations/{iteration}"
                                 "/mockups, but none of them is a named view (outside, inside, front, heel), so no photo "
                                 "sheet could be made. Look at the files there.")
            step("photos", t, "sheet.jpg")

        # 7. finish
        if not args.approve_finish:
            raise Waiting("The customer looks at the photo sheet and approves, or asks for changes on the board.",
                          [f"designs/{slug}/03-iterations/{iteration}/mockups/sheet.jpg"],
                          f"write designs/{slug}/showcase.json (name, tagline, starter_prompt; the finish is refused "
                          "without it), "
                          f"propose a score with your reasons, record the one they confirm (intake.py score --slug {slug} "
                          f"--iteration {iteration} --score <1 to 10> --said \"their words\"), then "
                          f"run_design.py --slug {slug} --approve-finish [--reason \"their words\"]")
        scored = intake.confirmed_score(root, slug, iteration) or board_score(root, slug, iteration)
        if scored is None:
            raise SystemExit(
                f"The customer has not confirmed a score for {iteration}. Propose one from 1 to 10 with your reasons: how close "
                "the printed areas are to the concept (for a pattern shoe, to the tile at the scale they chose). When they "
                f"agree, record it: intake.py score --slug {slug} --iteration {iteration} --score <N> --said \"<their words>\"")
        if args.score is not None and args.score != scored["score"]:
            raise SystemExit(f"--score {args.score:g} is not the score the customer confirmed for {iteration} "
                             f"({scored['score']:g}). Leave --score out, or record the new one with intake.py score.")
        import finish

        finish.collection_ready(root, slug)
        t = time.time()
        if not scored.get("on_board"):
            write_critique(root, slug, iteration, scored["score"], pattern is not None)
        # The run record is written before the finish commits, so the commit holds it and the file is not left
        # changed afterwards. The commit's number is in git, not here. A finish that fails puts the record back.
        record_path = _run_path(root, slug)
        before = record_path.read_text(encoding="utf-8") if record_path.is_file() else None
        kept = json.loads(json.dumps(run))
        run["finished"] = iteration
        _timed(run, "finish", time.time() - t, "timed up to the commit; the commit is in git log")
        run["total_seconds"] = round(sum(item["seconds"] for item in run["log"]), 1)
        _save(root, slug, run)
        try:
            result = finish.finish(root, slug, iteration, args.reason or "", args.replace, not args.no_commit, args.attribution)
        except BaseException:
            run.clear()
            run.update(kept)
            if before is None:
                record_path.unlink(missing_ok=True)
            else:
                record_path.write_text(before, encoding="utf-8", newline="\n")
            raise
        done.append(f"finish: {result.get('commit', '')}")
        return {"status": "finished", "done": done, "result": result, "log": run["log"]}
    except Waiting as wait:
        _save(root, slug, run)
        return {"status": "waiting", "done": done,
                "waiting": {"for": wait.what, "show": wait.show, "then": wait.then,
                            **({"sheets": contact_sheet.SHOW_ONCE} if any("sheet" in item for item in wait.show) else {}),
                            **({"prompts": gen_image.SHOW_PAGE} if any("/prompts-" in item for item in wait.show) else {})},
                "log": run.get("log", [])}


def board_score(root: Path, slug: str, iteration: str) -> dict | None:
    """A score the customer gave themselves on the designer board (Score it yourself). It needs no second confirmation."""
    path = iteration_dir(root, slug, iteration) / "critique.json"
    if not path.is_file():
        return None
    critique = json.loads(path.read_text(encoding="utf-8"))
    if critique.get("by") != "customer, on the designer board":
        return None
    return {"iteration": iteration, "score": critique["score"], "on_board": True}


def write_critique(root: Path, slug: str, iteration: str, score: float, pattern: bool = False) -> Path:
    """The seven checks: six from measured.json, concept-style from the customer's approval of the photos."""
    approved = ("A pattern shoe has no concept: the customer approved the tile, at the scale they chose, "
                "from the Printful photo sheet." if pattern else "Approved by the customer from the Printful photo sheet.")
    folder = iteration_dir(root, slug, iteration)
    measured = measure_checks.measure(root, slug, iteration)
    checks = []
    for name in measure_checks.CHECKS:
        item = measured["checks"][name]
        if name == "concept-style":
            checks.append({"id": name, "pass": True, "note": approved})
        else:
            checks.append({"id": name, "pass": bool(item["pass"]), "note": item["note"]})
    critique = {"score": score, "checks": checks, "proposals": [],
                "notes": "Six checks measured by measure_checks.py; concept-style approved by the customer from the photos.",
                "by": "run_design.py, from measured.json and the customer's approval", "scored": time.strftime("%Y-%m-%d %H:%M")}
    path = folder / "critique.json"
    path.write_text(json.dumps(critique, indent=2), encoding="utf-8")
    return path


def refuse_side_faults(run: dict, slug: str, iteration: str, said: str | None) -> None:
    """No photos of a slip-on whose side picture the build faulted, until the customer has heard and said so.

    The faults (a thing cut by the collar, the elastic or the sole; an empty band above the sole) were
    each found in photos of Sloths Adventures that a measurement would have saved. They are the
    build's own reading of the picture, so the customer may overrule them, in their own words.
    """
    found = run.get("side_faults") or {}
    faults = found.get("faults") or []
    if not faults or found.get("iteration") != iteration:
        return
    if said and said.strip():
        found["said"] = " ".join(said.split())
        return
    if found.get("said"):
        return
    raise SystemExit(
        f"{iteration} is not sent for photos yet: the build found {len(faults)} fault(s) in the side picture.\n- "
        + "\n- ".join(faults)
        + "\nAsk for the picture again (run_design.py --slug " + slug + " --redo back-backdrop, with "
        "--redo-note \"<what was wrong, in a sentence>\"; it rebuilds after the pictures), or tell the customer each one in "
        "plain words and, if they want photos as it is, pass their own words: --approve-send --faults-said \"...\"")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True)
    for flag in ("name", "style", "cut", "who", "scene", "look", "lettering", "tongue", "sole", "logo", "subject", "concept", "reason"):
        parser.add_argument(f"--{flag}")
    parser.add_argument("--setting", help="Any shoe with a subject: the background in words, without the subject "
                                          "(\"a storybook space sky with stars, planets and clouds\"). The background "
                                          "prompts are written from it alone, and are refused without it.")
    parser.add_argument("--toe-only", help="Slip-on: a thing of the background that belongs on the front of the shoe and "
                                           "nowhere else (\"a huge pale yellow full moon\"). The toe prompt puts it behind "
                                           "the subject and the side prompt rules it out.")
    parser.add_argument("--feature", help="High-top: a second key thing of the background, in words (\"a striped "
                                          "hot-air balloon\"). The outside prompt places it where the concept has it, from "
                                          "the reading; the inside and the tongue rule it out.")
    parser.add_argument("--ground", help="Low-top: the one ground every piece carries, which is the shoe's design. A quiet "
                                         "all-over pattern in words (\"deep navy with small scattered raindrops and tiny "
                                         "magenta sparks\"), or one flat color with its hex value (\"deep navy #1B2440\"). "
                                         "A low-top's pictures are refused without it.")
    parser.add_argument("--inside-subject", help="Low-top: a small accent for the inside, one thing in words. Optional. "
                                                 "--subject is the outside's accent. The one word logo, on any of the "
                                                 "three, puts the customer's own logo there as it is (a uniform shoe).")
    parser.add_argument("--front-subject", help="Low-top: a small accent for the front, one thing seen from above. "
                                                "Optional, and best left out: the front wraps over the toe.")
    parser.add_argument("--redo", nargs="+", metavar="PICTURE",
                        help="Ask for these panel pictures again (back-backdrop, toe-backdrop, figure-cutout), from the "
                             "automatic prompts as they are now. The others are kept; each new one is saved beside the old. "
                             "Waits for the customer's yes (--approve-pictures), then rebuilds as a new iteration.")
    parser.add_argument("--redo-note", help="With --redo: one sentence added to those prompts, saying what was wrong "
                                            "with the last picture (\"The lighthouse was twice as tall as asked.\").")
    parser.add_argument("--concept-said", help="With --concept: the customer's own words choosing their picture.")
    parser.add_argument("--colors", help="Any shoe with a subject: the background's colors in your own words, each with "
                                         "its thing (\"deep navy space, magenta and lilac clouds, yellow stars\"), read "
                                         "off the chosen concept. The background prompts are refused without it.")
    parser.add_argument("--picture", action="append")
    parser.add_argument("--subject-picture", help="A picture of the main subject, used only as a reference for drawing it.")
    parser.add_argument("--subject-on", choices=("outside", "vamp", "toe"),
                        help="Where the subject goes. Lace-up: outside, or vamp (the front of a low-top). Slip-on: toe or outside.")
    parser.add_argument("--side-text", help="Slip-on: words along the sole on the outside of the shoe, spelled exactly.")
    parser.add_argument("--side-object", help="Slip-on: one thing, in words, laid in front of the side picture on both sides "
                                              "(a rocket in front of the clouds). It gets its own picture.")
    parser.add_argument("--side-object-at", help='Slip-on, with --rebuild: where the side object\'s center goes, as shares '
                                                 'across (from the toe end) and down the side picture, "0.56,0.64".')
    parser.add_argument("--score", type=float, help="Optional: must match the score recorded with intake.py score.")
    parser.add_argument("--shoe-said", help="With --style and --cut on a new design: the customer's own words choosing "
                        "the style and the cut. A new design is refused without it.")
    parser.add_argument("--attribution", help="The commit message's last line at the finish (see finish.py).")
    parser.add_argument("--approve-pictures", action="store_true")
    parser.add_argument("--approve-send", action="store_true")
    parser.add_argument("--faults-said", help="With --approve-send, when the build found faults in a slip-on's side picture: "
                                              "the customer's own words accepting them as they are.")
    parser.add_argument("--approve-finish", action="store_true")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--no-commit", action="store_true")
    parser.add_argument("--iteration", help="The iteration to photograph and finish, when it is not the one this run built.")
    parser.add_argument("--rebuild", action="store_true", help="Build again, as a new iteration.")
    parser.add_argument("--mirror", choices=("yes", "no"),
                        help="Flip the outside backdrop when its subject came out toward the toe (slip-on: flip the back picture).")
    parser.add_argument("--heel-band-mm", type=float, help="A wider heel fade (about 45) when figures reach the heel end.")
    args = parser.parse_args(argv)
    print(json.dumps(advance(repo_root(), args.slug, args), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
