"""Build a shoe's first iteration from generated pictures, with no hand-wired layers.

Two commands:

    auto_scene.py prompts --slug S [--subject "a red-cloaked figure"] [--setting "a night harbor with lanterns"]
        Writes the panel prompts from the brief, palette and chosen concept, and stages them
        with gen_image.py as the `panels` stage. Nothing is sent. The customer approves the
        stage once (gen_image.py approve / run), which makes the pictures in assets/raw/.
        A slip-on with a subject needs --setting: the background in words, without the subject.
        Its background prompts are written from the setting alone and say "no <subject>".
        It also needs --colors: the background's colors in your own words, each with its thing.

    auto_scene.py build --slug S --iteration it001
        Takes the newest outside-backdrop, inside-backdrop, tongue-backdrop and (if present)
        figure-cutout pictures from assets/raw/, fits and places them, and saves the right
        shoe's scenes and print files for that iteration.

What build decides, so nobody edits layer JSON:
- Outside backdrop: the prompt asks for the main subject in the left half, because the laces
  cover the toe end and the heel is at the left of the right shoe's outside piece. If the
  picture came back the other way, pass --mirror yes. (Pixels cannot tell where a subject is.)
- Backdrops fill the piece's width and sit so the picture's bottom lands just below the
  safe area, so the foreground is not hidden under the sole. Any gap is filled with the
  picture's own edge color.
- The outside piece's heel end and the inside piece's heel end are blended to one shared
  color, so the scene is continuous around the heel.
- The figure is cut from its plain background, sized to the safe area, set toward the heel,
  and moved up or shrunk until it sits wholly inside the safe area.
- The tongue backdrop fills the tongue piece. With --tongue-text the wording is set by
  tongue_defaults.py: template colors, line breaks and size. Without it, the start_scene logo stays.

A slip-on has one print file with two pieces, and build decides differently for it:
- The toe picture (toe-backdrop) is turned 180 degrees, so it reads from the front, and fills the toe panel.
- The back picture (back-backdrop) is one side of the shoe, toe at its left edge and heel at its right.
  It is bent to the sole, as panel_paint.py bend does, and mirrored at the heel for the other side. The
  sole covers the bottom of the back panel, so the picture's bottom lands just below the safe area and
  the hidden strip under it takes the picture's own bottom color. --mirror yes puts the picture's left
  edge on the heel.
- The back panel's two ends fade into the toe panel's side color.
- The figure goes on the toe panel (the default) or on the outside half of the back panel
  (--subject-on outside), wholly inside the safe area.
- A thing in the back picture that the collar or the sole would cut is brought inside what the shoe shows: the
  build tries the picture a little smaller and lower, keeps the first try with no fault, saves it as the next
  back-backdrop-NN.png and says so in its warnings.
- --side-text sets words along the sole on the outside half, above the line the sole covers.
- A logo file the customer gave goes on the outside half, or on the toe when the figure is not there.

Low-top, high-top and slip-on, men's and women's. Files are never overwritten.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps, ImageStat

import board
import concept_overlay
import gen_image
import intake
import panel_paint
import profiles
import scene as scene_mod
from cut_concept import cut, key_color
from printful_http import repo_root
from template_record import (
    catalog_print,
    design_dir,
    iteration_dir,
    print_masks,
    print_mm,
    product_id_of,
    safe_masks,
)

BACKDROPS = {"outside": "outside-backdrop", "inside": "inside-backdrop", "tongue": "tongue-backdrop"}
VAMP = "vamp-backdrop"   # a low-top's front piece, which shares its print file with the tongue
FIGURE = "figure-cutout"
FOOT_MARGIN_MM = 12   # how far below the safe area a backdrop's bottom edge lands
FIGURE_HEIGHT = 0.45  # the figure's height as a share of the outside safe area's height
FIGURE_HEEL_SHARE = 0.30  # where along the safe width the figure stands, from the heel end
HEEL_BAND_MM = 18
HEEL_WIDE_MM = 45.0          # a lace-up's heel fade when the measured heel seam fails at the usual width (run_design.py)
SLIP_ON_BACKDROPS = {"toe": "toe-backdrop", "back": "back-backdrop"}
TOE_SUBJECT_FILL = 0.6    # the figure's share of a slip-on's toe safe area, at most
HALF_SUBJECT_FILL = 0.85  # and of the outside half of its back panel
SIDE_LETTER_MM = 8.0
SIDE_LETTER_MIN_MM = 4.0
SIDE_LETTER_CLEAR_MM = 3.0   # how far above the line the sole covers the words stand
SEAM_CLEAR_MM = 12.0         # subjects and words keep this far from a back panel's end
HEEL_CLEAR_MM = 30.0         # and this far from the heel line, where the two halves mirror
HEEL_QUIET_MM = 35.0         # a slip-on's back picture is mirrored at the heel: this much of its heel end must be background only
HEEL_BUSY_DISTANCE = 55      # a pixel this far (RGB) from its row's usual color is part of a thing, not the background
HEEL_BUSY_SHARE = 0.003      # more than this share of the heel end taken by things (heel_things) means one will twin
HEEL_THING_MM = 4.0          # a thing in the heel end at least this wide and this tall is seen as a pair at the heel
HEEL_BAND_DISTANCE = 90      # a row whose usual color, right across the picture, is this far from the top's is a through band
HEEL_BAND_LOW = 70           # once in such a band, a row this far from the top's still belongs to it (a cloud bank's shaded side)
HEEL_BAND_FOOT = 0.15        # and the band may fade back toward the top's color over this share of the height at the very bottom
SIDE_THING_MM = 7.0          # a thing in a slip-on's back picture at least this long is one the customer would miss
SIDE_PART_SHOWS = (0.10, 0.85)   # a thing that shows between these shares of itself is cut, not hidden and not whole
SIDE_FLOOR_MM = 10.0         # the strip of the side just above the sole, where an empty band shows most
SIDE_FLOOR_SHARE = 0.10      # less than this share of things or through band in that strip is an empty band
SIDE_EDGE_CLEAR_MM = 5.0     # a whole thing closer than this to the elastic's edge was clipped in Printful's photos (2.5 mm, it004)
SIDE_CELL = 3                # things are found on the picture at a third of its size
SIDE_BASE_SHOWN = 0.12       # the side prompt's bottom band: this share of the picture's height shows above the sole
SIDE_THING_HEIGHT = 0.5      # and each thing asked for is about this share of the open band above it (0.35 came back tiny)
SIDE_OBJECT = "side-object"  # assets/raw picture of one thing laid in front of a slip-on's back picture, so it shows on both sides
SIDE_OBJECT_FILL = 0.75      # its height as a share of the band the shoe shows
SIDE_OBJECT_MAX_WIDTH = 0.3  # and its width as a share of the picture's, at most
SIDE_OBJECT_MARGIN_MM = 3.0  # how far inside the edge of what shows the build keeps it, beyond the elastic's clearance
# A back picture with a thing cut by the collar or the sole is tried again at these sizes and this much lower
# (shares of the picture's size and height), in this order. The first is what cleared Sloths Rocket Adventure by hand.
SIDE_REFITS = ((0.90, 0.05), (0.90, 0.0), (0.90, 0.10), (0.85, 0.05), (0.85, 0.10), (0.80, 0.05), (0.80, 0.10), (0.75, 0.10))
HEEL_PIECE = "heel-centerpiece"   # assets/raw picture laid once across a slip-on's heel line, never mirrored
HEEL_PIECE_FILL = 0.75       # its share of the height the shoe shows at the heel, at most
HEEL_PIECE_MAX_MM = 70.0     # and its width at most: what the walking-away view shows


def is_slip_on(root: Path, slug: str) -> bool:
    """A slip-on's record has one print file and no named parts."""
    return "parts" not in panel_paint._record(root, slug)


def tongue_pieces(root: Path, slug: str) -> list[str]:
    """The pieces in the shoe's second print file: tongue (high-top) or vamp and tongue (low-top)."""
    record = panel_paint._record(root, slug)
    if "parts" not in record:
        return []   # a slip-on has one print file
    product_id = product_id_of(root, slug)
    other = next(name for name in profiles.part_names(product_id) if name != profiles.main_part(product_id))
    return list(record["parts"][other]["pieces"])


def backdrop_names(root: Path, slug: str) -> dict[str, str]:
    """Picture name for each piece that gets a backdrop on this shoe."""
    if is_slip_on(root, slug):
        return dict(SLIP_ON_BACKDROPS)
    if ground_spec(root, slug) is not None:
        return ground_names(root, slug)       # a low-top on a ground has no painted backgrounds
    names = dict(BACKDROPS)
    if "vamp" in tongue_pieces(root, slug):
        names["vamp"] = VAMP
    return names


def _aspect(root: Path, slug: str, piece: str) -> str:
    box = panel_paint._box(panel_paint._record(root, slug), piece)
    return f"{(box[2] - box[0]) / (box[3] - box[1]):.2f} wide to 1 tall"


def visible_region(root: Path, slug: str, piece: str) -> dict:
    """The part of a quarter piece's box that a backdrop can show, in millimetres.

    The build lines a backdrop's bottom up with the foxing line (just below the safe area), so the
    visible part runs from the piece's top to there, not to the bottom of the piece. A picture asked
    for in the box's own shape is taller than that and loses its top.
    """
    product_id = product_id_of(root, slug)
    quarters = profiles.main_part(product_id)
    print_px, dpi = catalog_print(root, slug, "right_quarter")
    ppm = print_px / print_mm(print_px, dpi)
    box = panel_paint._box(panel_paint._record(root, slug), piece)
    safe_bottom = safe_masks("R", print_px, product_id, quarters)[piece].getbbox()[3] / ppm
    top, box_bottom = box[1] / ppm, box[3] / ppm
    bottom = min(box_bottom, safe_bottom + FOOT_MARGIN_MM)
    if bottom - top < 20:
        bottom = box_bottom
    return {"x": box[0] / ppm, "y": top, "width": (box[2] - box[0]) / ppm, "height": bottom - top,
            "box_height": box_bottom - top}


def visible_aspect(root: Path, slug: str, piece: str) -> str:
    region = visible_region(root, slug, piece)
    return f"{region['width'] / region['height']:.2f} wide to 1 tall"


def back_view(root: Path, slug: str) -> dict:
    """What one half of a slip-on's back panel shows, on top of panel_paint.bend_geometry.

    The sole covers the panel from its sole edge up to `hidden_px`. A picture laid from the sole edge
    would lose that much of its foreground, so the build stands it on a strip `pad_px` tall, which
    leaves its bottom FOOT_MARGIN_MM below the safe area. `width_px` by `height_px` is the picture's
    own size on the panel.

    `show_top` and `show_bottom` are where the safe area's top and bottom fall on that picture, as
    shares of its height from its top edge. The panel is cut taller than the shoe shows (the collar
    takes its top), so the picture is taller than the band of it that is seen: a thing painted above
    `show_top` is cut off, as Sloths Adventures' rocket was.
    """
    import numpy as np

    geometry = panel_paint.bend_geometry(root, slug)
    print_px, _dpi = catalog_print(root, slug, "right_quarter")
    safe = np.asarray(safe_masks("R", print_px, product_id_of(root, slug))["back"].crop(geometry["box"])) > 127
    # The safe area dips a little at the heel notch, so take the usual height of its bottom, column by column.
    lowest = np.where(safe, geometry["h"], np.inf).min(axis=0)
    hidden = float(np.median(lowest[np.isfinite(lowest)]))
    pad = max(0.0, hidden - FOOT_MARGIN_MM * geometry["ppm"])
    height = geometry["h_max"] - pad
    # The safe area's top, as a height above the sole, along the middle of each half (its ends rise and fall).
    along = geometry["t"] / geometry["t_max"]
    tops = [float(geometry["h"][safe & (along >= lo) & (along < lo + 0.05)].max())
            for lo in (i / 20 for i in range(3, 16)) if (safe & (along >= lo) & (along < lo + 0.05)).any()]
    top = float(np.median(tops)) if tops else geometry["h_max"]
    return {**geometry, "hidden_px": hidden, "pad_px": pad,
            "width_px": geometry["t_max"], "height_px": height,
            "show_top": min(1.0, max(0.0, 1 - (top - pad) / height)),
            "show_bottom": min(1.0, max(0.0, 1 - (hidden - pad) / height))}


def outside_half(root: Path, slug: str) -> str:
    """Which side of the heel notch the outside of the foot is on, on the right shoe's back panel: left or right."""
    halves = panel_paint._record(root, slug).get("halves") or []
    half = next((item for item in halves if item.get("outside_or_inside") == "outside"), None)
    if half is None:
        raise SystemExit("This slip-on's template record does not say which half of the back panel is the outside.")
    return "right" if half["id"] == "larger-x" else "left"


# ---------------------------------------------------------------- brief and prompts

def _section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\s*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return match.group(1).strip() if match else ""


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _palette_words(text: str) -> str:
    rows = re.findall(r"^\|\s*([^|]+?)\s*\|\s*`?(#[0-9A-Fa-f]{6})`?\s*\|", text, re.M)
    rows = [(role, hexa) for role, hexa in rows if role.lower() != "role"]
    return ", ".join(f"{role.lower()} {hexa}" for role, hexa in rows[:7])


COLOR_GROUND_SHARE = 0.10    # a color on this share of the concept's canvas is the ground of the picture, not an accent


def _color_words(text: str, subject: str | None = None) -> str:
    """The palette's colors as words only (deep blue, magenta, yellow): no hex values, each name once.

    When the page gives each color's share of the concept's canvas, the words say which colors the picture is
    mostly made of and which are accents, largest first. A flat list sent brown, red and orange (the sloth's fur
    and its rocket) to the backgrounds with nothing to say they were small, and both cloud banks came back brown
    or maroon. Colors the subject's own description names (a white rocket with a red nose) are left out of the
    accents: they are the subject's.
    """
    rows = re.findall(r"^\|\s*([^|]+?)\s*\|\s*`?#[0-9A-Fa-f]{6}`?\s*\|\s*([^|]*?)\s*\|", text, re.M)
    found: dict[str, float | None] = {}
    for role, note in rows:
        name = re.sub(r"\s+\d+$", "", role.strip().lower())
        if name in ("role", "sole and foxing") or name in found:
            continue
        share = re.match(r"(\d+)% of the printed canvas", note)
        found[name] = int(share.group(1)) / 100 if share else None
    if not found or any(share is None for share in found.values()):
        return ", ".join(list(found)[:12])
    ranked = sorted(found, key=lambda name: -found[name])
    ground = [name for name in ranked if found[name] >= COLOR_GROUND_SHARE] or ranked[:1]
    theirs = set(re.findall(r"[a-z]+", (subject or "").lower()))
    accents = [name for name in ranked if name not in ground and not (set(name.split()) & theirs)][:8]

    def listed(names: list[str]) -> str:
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

    return f"mostly {listed(ground)}" + (f", with {listed(accents)} in smaller amounts" if accents else "")


def _bare(words: str) -> str:
    """A thing in words with no leading article and no full stop: 'a sloth astronaut.' gives 'sloth astronaut'."""
    return re.sub(r"^(an?|the)\s+", "", " ".join(words.split()).rstrip(". "), flags=re.I)


_SMALL_WORDS = {"with", "from", "that", "this", "into", "onto", "over", "under", "riding", "holding", "wearing",
                "small", "large", "little", "white", "black", "nose", "cone", "front", "back", "side", "shoe", "their"}


def shared_words(subject: str, setting: str) -> list[str]:
    """Words the subject and the setting both use (rocket and rockets count as one): a sign the setting names the subject."""
    def stems(words: str) -> set[str]:
        found = {re.sub(r"(es|s)$", "", word) if len(word) > 4 else word for word in re.findall(r"[a-z]{4,}", words.lower())}
        return found - _SMALL_WORDS
    return sorted(stems(subject) & stems(setting))


def kept_subject_prompt(subject: str, look: str) -> str:
    """A lace-up's subject: the figure as the chosen concept draws it, standing on nothing.

    The slip-on's wording (below) gives the figure a large head facing the viewer and a perch of its own. On the three
    lace-up tests of 2026-11-23 that redrew the subject (a heron with its neck curled and no yellow beak, a fox turned
    to face front) and stood it on a post or a crate that looked pasted onto the side of the shoe, where the
    background already has ground for it to stand on.
    """
    return (f"Use the reference picture for the character and the finish: redraw {subject.strip().rstrip('.')} exactly as "
            f"it is drawn there, in the same pose, facing the same way, with the same colors and markings, as one object "
            f"on its own, large, and nothing else.{look} The whole of it is in the picture from its top to its feet: "
            f"every limb, its legs and feet, its tail, and anything it holds or rides; not a bust, not a close-up, nothing "
            f"cropped. It stands on nothing: no post, rock, crate, ground, water or shadow under it. One clean unbroken "
            f"outline runs round the whole of it, as dark as the lines in the reference, with no glow, smoke, clouds, "
            f"sparks or other marks outside the outline. It is centered and fills about 85% of the picture's width or "
            f"height, whichever it reaches first. The subject only, on a plain flat bright green (#00FF00) background "
            f"with no scenery and no other objects. No green anywhere on it. No words.")


def subject_prompt(subject: str, look: str) -> str:
    """The subject's own picture. A one-line prompt came back as a small scene (Sloths Rocket Adventure); this wording held.

    Since the harbor tests: the whole figure from head to foot comes before the size of its head (a head asked for at
    "40% of the picture's height" came back as a head-and-shoulders bust), it fills the picture's larger side (one
    came back a third of the width), and a figure that sits or stands gets a small perch of its own inside the
    outline, because the toe background behind it is now open ground and sky and it would sit on nothing.
    """
    return (f"Use the reference picture for the character and the finish: redraw {subject.strip().rstrip('.')} as one "
            f"object on its own, large and simple, and nothing else.{look} The whole of it is in the picture from its top "
            f"to its feet: every limb, its legs and feet, its tail, and anything it holds or rides; not a bust, not a "
            f"close-up, nothing cropped. If it sits or stands, it sits or stands on one small thing of its own that suits "
            f"it (a post, a rock, a crate, a tuft of ground), no wider than itself, drawn inside the same outline, so that "
            f"it does not float. If it has a head, the head is large for its body, in storybook proportion, and faces the "
            f"viewer. One bold clean dark outline runs round the whole of it, with no glow, smoke, clouds, sparks, stars, "
            f"planets or other marks outside the outline. It is centered and fills about 85% of the picture's width or "
            f"height, whichever it reaches first. The subject only, "
            f"on a plain flat bright green (#00FF00) background with no ground, no shadow, no sky, no scenery and no other "
            f"objects. No green anywhere on it. No words.")


def _concept_refs(root: Path, slug: str, concept: str | None) -> list[Path]:
    """The chosen concept first, then every inspiration picture."""
    data = json.loads(_read(design_dir(root, slug) / "01-concept" / "intake.json") or "{}")
    refs: list[Path] = []
    if concept:
        path = Path(concept)
        refs.append(path if path.is_absolute() else root / path)
    elif intake.chosen_concept(root, slug) is not None:
        refs.append(intake.chosen_concept(root, slug))
    elif data.get("concepts"):
        refs.append(root / data["concepts"][-1]["file"])
    refs += [root / item["file"] for item in data.get("inspiration", [])]
    return [ref for ref in refs if ref.is_file()]


def panel_prompts(root: Path, slug: str, subject: str | None, concept: str | None,
                  subject_ref: Path | None = None, subject_on: str | None = None,
                  side_object: str | None = None, setting: str | None = None, colors: str | None = None,
                  toe_only: str | None = None, feature: str | None = None) -> list[dict]:
    """The panel prompts. `setting` is the background in words without the subject, and `colors` the designer's
    own color words in place of the sampled names; both are used by a slip-on's prompts. `toe_only` names what
    belongs on the front of a slip-on and nowhere else (a huge moon behind the subject). `feature` is a high-top's
    second key thing (a hot-air balloon): it is placed on the outside where the concept has it, and ruled out of
    the inside and the tongue."""
    spec = ground_spec(root, slug)
    if spec is not None:
        return ground_prompts(root, slug, spec, concept)
    subject_on = subject_on or ("toe" if is_slip_on(root, slug) else "outside")
    if side_object and not is_slip_on(root, slug):
        raise SystemExit("A side object is for a slip-on. On a lace-up, place the thing as a layer on the board.")
    folder = design_dir(root, slug) / "01-concept"
    brief = _read(folder / "brief.md")
    scene_text = _section(brief, "Scene") or _section(brief, "Summary")
    style_text = _section(brief, "Style")
    # An empty brief section reads "Not said yet. Ask the customer.", and it went into all four panel prompts of a
    # shoe that came in with its own concept picture (Star Tortoise, 2026-12-01).
    if style_text.strip().lower().startswith("not said yet"):
        style_text = ""
    if not scene_text:
        raise SystemExit("brief.md has no Scene section. Fill the brief first.")
    refs = _concept_refs(root, slug, concept)
    subject_refs = [subject_ref] if subject_ref is not None else refs
    if subject_ref is not None:
        refs = [ref for ref in refs if ref.resolve() != subject_ref.resolve()]
    if not refs:
        raise SystemExit("There is no concept or inspiration picture to use as a reference. Run intake.py first.")
    closing = " No words, no letters, no logos, no shoe, no border."
    # Every shoe with a subject: the backgrounds are written from the setting alone, with the colors in the designer's
    # own words. Step 35 did this for the slip-on; the lace-ups still pasted the whole scene sentence (which names the
    # subject) and sent hex values until 2026-11-23.
    setting = " ".join((setting or "").split())
    if subject and not setting:
        # The scene sentence names the subject, and a background written from it came back with the subject painted in.
        raise SystemExit("A shoe with a subject needs the setting on its own: --setting \"...\", the background in "
                         "words without the subject (for a sloth astronaut on a rocket: \"a storybook space sky with "
                         "stars, planets and clouds\"). The background prompts are written from it alone. Nothing was staged.")
    if subject and _bare(subject).lower() in setting.lower():
        raise SystemExit(f"The setting names the subject ({_bare(subject)}). Give the background only: the subject "
                         "gets its own picture. Nothing was staged.")
    own = " ".join((colors or "").split()).rstrip(".")
    if subject and not own:
        # Colors sampled from the concept carry the subject's own (a sloth's brown fur) and cannot say which thing
        # has which color: both replays came back off-color with them and right with the designer's words.
        raise SystemExit("A shoe with a subject needs its colors in your own words: --colors \"...\", each thing "
                         "of the background with the color it has in the concept (\"deep navy and violet space, "
                         "magenta and lilac clouds, golden-orange and pink planets, yellow five-point stars\"). "
                         "Leave the subject's colors out. Nothing was staged.")
    words = own or _color_words(_read(folder / "palette.md"), subject)
    # The designer's own words name each thing's color. The sampled names cannot, so they are given as the
    # background's colors, with the reference picture's own background as the guide. No hex values are sent.
    named = (f" Colors: {words}." if own else
             f" Colors of the background, taken from the reference picture's own background and not from its "
             f"main subject: {words}." if words and subject else f" Colors: {words}." if words else "")
    finish = " Same painted style as the reference." + (f" {style_text.rstrip('. ')}." if style_text else "")
    if is_slip_on(root, slug):
        only = " ".join((toe_only or "").split()).rstrip(".")
        if only and subject and _bare(subject).lower() in only.lower():
            raise SystemExit(f"--toe-only names the subject ({_bare(subject)}). It is for a thing of the background that "
                             "belongs on the front of the shoe and nowhere else. Nothing was staged.")
        # Gulls, fish and birds belong to a setting; "no animals" beside a harbor with gulls contradicted itself.
        absent = "no people, no figures, no large animals" if subject else "no people"
        return _slip_on_prompts(root, slug, subject, subject_on, setting or scene_text, refs, subject_refs,
                                finish, named, closing, absent, side_object, only)
    if toe_only:
        raise SystemExit("--toe-only is for a slip-on. On a lace-up the toe end is the customer's toe choice "
                         "(intake.py answer --item toe).")
    feature = " ".join((feature or "").split()).rstrip(".")
    if feature and "vamp" in tongue_pieces(root, slug):
        raise SystemExit("--feature is for a high-top. A low-top is pattern-first: give it a ground and accents.")
    if feature and subject and _bare(subject).lower() in feature.lower():
        raise SystemExit(f"--feature names the subject ({_bare(subject)}). It is a second thing of the background. "
                         "Nothing was staged.")
    # The lace-up's backgrounds: the setting when there is a subject, the whole scene when there is none.
    scene_text = (setting.rstrip(".") + ".") if subject else scene_text
    look, colors = finish, named
    absent = "no people, no figures, no large animals" if subject else "no people"
    who = _bare(subject).split(",")[0].strip() if subject else ""
    # In so many words, in every background: "leave that subject out" was not enough on the slip-on.
    leave_out = f" No {who} anywhere in this picture, and no part of it: it is added separately." if subject else ""
    # "Leave the ground in the lower third open and empty" came back as a bare field of sand under a busy canyon
    # (Canyon Hare, 2026-12-01), and made no sense under a subject floating in space (Star Tortoise). The foreground is
    # as full as the concept's; only the subject's own spot is kept clear, at the place the reading gives it.
    spot = reading_subject(root, slug) if subject and subject_on == "outside" else None
    if subject and subject_on == "outside":
        where = (f"centred about {spot['x']:.0f}% across from the left edge and {spot['y']:.0f}% down, about "
                 f"{min(spot['w'] + 6, 60):.0f}% of the width wide" if spot else "in the left half")
        open_path = (f" Paint the foreground as full of the setting's own detail as the reference picture's, down to the "
                     f"bottom edge. Keep one patch clear for the subject, which is added later, {where}: only the "
                     f"ground or sky behind it there, with no tall or separate thing in it. Elsewhere: {absent}.")
    else:
        open_path = f" {absent.capitalize()}." if subject else ""
    # A second key thing gets its own place, where the concept has it. Named only in the setting, a balloon was dropped
    # from the outside when it was asked for again, and turned up on the tongue and the inside (Canyon Hare).
    feature_job = ""
    not_feature = ""
    if feature:
        mark = concept_feature(root, slug, feature)
        place = (f"centred about {mark['x']:.0f}% across from the left edge and {mark['y']:.0f}% down, about "
                 f"{mark['w']:.0f}% of the width wide, as the reference picture has it" if mark else
                 "where the reference picture has it, at the size it has there")
        thing = _bare(feature)
        feature_job = f" The {thing}, whole and clearly shown, {place}."
        not_feature = f" No {thing} in this picture: it is on the outside of the shoe only."
    # One inside picture came back as a painting on a sheet of paper, with a cream margin all round.
    flat = (" This is the artwork itself, flat, filling the whole picture from edge to edge: not a photograph of a "
            "painting, no paper, no canvas, no frame, no margin.")
    # A low-top's collar dips at the back and its front piece covers the front: "in the left half" put Fox Orchard's
    # tree at the heel end with its crown cut off. What shows best is the stretch from a quarter to a half of the way along.
    interest = ("Put the main point of interest between 25% and 50% of the way across from the left edge, whole, with its "
                "top below the top quarter of the picture, because the collar cuts the top."
                if "vamp" in tongue_pieces(root, slug) else "Put the main point of interest in the left half of the picture.")
    # Pictures asked for with calm edges and open ground came back paler than the concept (Fox Orchard, Robot Busker).
    rich = " As dark and as rich in color as the reference picture's own background, no paler and no mistier."
    # "Calm and low-detail, in the background's own main color" came back as a flat wall at the heel: a maroon slab
    # with a hard edge (Canyon Hare) and a plain navy band a fifth wide (Lantern Alley, 2026-12-01). The heel fade
    # matches the two sides; the picture only has to carry its own ground and sky to the edge.
    edges = (" Carry the setting's own ground and sky, with their texture, all the way to the left and right edges, at "
             "the same height and brightness as the rest, with no large or separate thing cut by an edge, so the picture "
             "can wrap around a heel. No plain band and no flat wall of color at either edge.")
    shape = {piece: visible_aspect(root, slug, piece) for piece in ("outside", "inside")}
    # The right end of the outside picture is the toe of the shoe. The customer chose what happens there
    # (intake.py answer --item toe); gen_image refuses to stage a lace-up's panels until they have.
    toe = intake.answer_of(root, slug, intake.TOE)
    # Where the toe choice can show. A high-top's toe cap takes the last of the outside piece (lotus leaves asked for
    # "in the last fifth" came back under it), so the thing sits just short of it, low. A low-top's front piece covers
    # the toe end of the side altogether: the thing goes in the middle of the front when the subject is on the side,
    # and on the side just behind the front piece when the subject is on the front.
    low_top = "vamp" in tongue_pieces(root, slug)
    toe_thing = toe.rstrip(".") if toe else ""
    toe_on_front = bool(toe_thing) and low_top and subject_on != "vamp"
    if not toe_thing or toe_on_front:
        toe_job = "Keep the right third quieter."
    elif low_top:
        toe_job = (f"Between 40% and 60% of the way across from the left edge, in the lower third of the picture: {toe_thing}, "
                   f"whole. The right 35% of the picture holds only the plain background, because the front of the shoe covers it.")
    else:
        # Asked for between 62% and 84% across, a cactus stood up under the laces and the toe itself stayed bare sand
        # (Canyon Hare, 2026-12-01). The toe of a high-top is a low wedge: the thing goes nearer the toe and stays low.
        toe_job = (f"The toe of the shoe is toward the right. Between 68% and 86% of the way across from the left edge, low, "
                   f"in the lowest quarter of the picture and no taller than a quarter of its height, because the laces "
                   f"cover what is higher there: {toe_thing}, whole. The last 12% of the width carries only the "
                   f"setting's own ground, because the toe cap covers it.")
    items = [
        {"name": BACKDROPS["outside"], "refs": refs, "prompt": (
            f"A wide landscape painting, about {shape['outside']}, of the background only: {scene_text}"
            f"{leave_out} {interest}{feature_job} {toe_job}{rich}"
            f"{open_path}{edges}{flat}{look}{colors}{closing}")},
        # The inside is the same place as the outside. Asked for "one bold hero centerpiece ... louder than the
        # reference", the model invented one (a torii gate beside a pale marsh, a blue-and-gold wheel in an orchard),
        # and the two sides clashed at the heel (the lace-up tests of 2026-11-23).
        {"name": BACKDROPS["inside"], "refs": refs, "prompt": (
            f"A wide painting, about {shape['inside']}, of the background only: {scene_text} It is the other side of the "
            f"same shoe, so it is the same place at the same time of day, in the same colors and the same brightness as "
            f"the reference picture's own background. Paint only what this description names: no new landmark, building, "
            f"gate, symbol or glowing object. Let the largest thing the description names be the point of interest, "
            f"about 40% of the width, centred about 68% across from the left edge and 45% down from the top, which puts it "
            f"toward the heel end on the right. Keep the left third free of important art, because the laces cover it. "
            f"Colors as rich as the reference and no paler, with no washed-out areas. The right edge is the heel, where "
            f"this picture meets the other side: the rightmost tenth carries the same ground, sky and texture as the "
            f"rest, with no large or separate thing in it. No people, no figures."
            f"{not_feature}{leave_out}{edges}{flat}{look}{colors}{closing}")},
        {"name": BACKDROPS["tongue"], "refs": refs, "prompt": (
            f"A painting, about {_aspect(root, slug, 'tongue')}, of a very simple quiet background that agrees with this scene: "
            f"{scene_text} Of this setting, paint only its open sky or ground and their texture. None of its separate "
            f"things (its planets, moons, buildings, balloons, vehicles, trees, lanterns or creatures) are in this "
            f"picture: they are on the sides of the shoe. Very low detail, soft shapes, with no bright glow or detail in "
            f"the middle, because wording may sit on it. In the same main colors and brightness as the reference "
            f"picture's own background, no darker, so it agrees with the sides of the shoe where they meet. "
            f"No people, no animals, no subject."
            f"{not_feature}{leave_out}{flat}{look}{colors}{closing}")},
    ]
    if low_top:
        # The front was asked for as the scene "seen head-on" and came back as a scene of its own: its own tree and
        # lantern, its own signs, tilted against the sides, so the picture broke at the front seam (both low-top tests).
        # As on the slip-on's toe: the setting's open ground and sky, and nothing else but what is named here.
        if subject and subject_on == "vamp":
            middle = f" A large subject is added over the middle of this picture later: {absent}."
        elif toe_on_front:
            middle = (f" One thing is the exception: {toe_thing}, whole, lying on that ground in the middle of the "
                      f"picture, centered both left to right and top to bottom, about a third of the picture's width.")
        else:
            middle = ""
        items.append({"name": VAMP, "refs": refs, "prompt": (
            f"A painting, about {_aspect(root, slug, 'vamp')}, of the background only, for the front of a shoe: "
            f"{scene_text} Seen from above. Of this setting, paint only its open ground (its grass, earth, water or "
            f"pavement), filling the whole picture from edge to edge, with its own texture. None of the setting's separate "
            f"things (its trees, buildings, lanterns, signs, vehicles or creatures) and no sky are in this picture: they "
            f"are on the sides of the shoe.{rich}"
            f"{middle} Keep the left and right edges calm and low-detail, the same on both sides, in the background's "
            f"main color, because the sides of the shoe join there.{leave_out}{flat}{look}{colors}{closing}")})
    if subject:
        items.append({"name": FIGURE, "refs": subject_refs, "prompt": kept_subject_prompt(subject, look)})
    return items


def _slip_on_prompts(root: Path, slug: str, subject: str | None, subject_on: str | None, setting: str,
                     refs: list[Path], subject_refs: list[Path], look: str, colors: str, closing: str,
                     absent: str, side_object: str | None = None, toe_only: str = "") -> list[dict]:
    """A slip-on's pictures: the toe panel, one side of the back panel, the subject and a side object if there are any.

    The two backgrounds are written from `setting` alone, which does not name the subject, and each says in so
    many words that the subject is not in it. `colors` names the colors in words; no hex values are sent.
    `toe_only` is a thing of the background that belongs on the front and nowhere else: the toe prompt puts it
    behind the subject and the side prompt rules it out. One setting feeds both prompts, and a moon named in it
    came back huge in the middle of the side picture (Harbor Cat Moon).
    """
    view = back_view(root, slug)
    setting = setting.strip().rstrip(".")
    thing = side_object.strip().rstrip(".") if side_object and side_object.strip() else ""
    front = (f" One thing is laid in front of this picture later ({thing}): do not paint it anywhere in this picture, and "
             f"leave one stretch about a quarter of the width wide, in the middle third, holding only the setting itself "
             f"with no objects in it." if thing else "")
    on_toe = bool(subject) and subject_on != "outside"
    on_side = bool(subject) and subject_on == "outside"
    opening = ("Use the reference picture for its colors and its finish only: do not copy its layout"
               + (" or its main subject." if subject else "."))
    # The subject as a thing, without what it is doing: "a cat in a raincoat, sitting" read oddly in "No ... anywhere".
    who = _bare(subject).split(",")[0].strip() if subject else ""
    no_subject = (f" No {who} anywhere in this picture, and no part of it: it is added separately."
                  if subject else "")
    # With a subject on the toe, the toe's background is the setting's open ground and sky and nothing else. Asked
    # only to "keep the middle open", three harbor shoes came back with a lighthouse behind the subject and boats on
    # the toe's side seams, where the sole and the seams cut them.
    behind = (f" One thing is the exception: {toe_only}, centered left to right, in the upper half, behind where the "
              f"subject goes." if toe_only else "")
    toe_middle = (f" Of this setting, paint only its open ground and sky (its water, land, clouds, stars or weather), "
                  f"with small low-detail texture. None of the setting's separate things (its buildings, boats, vehicles, "
                  f"trees, planets or creatures) are in this picture: they are on the sides of the shoe, and a large "
                  f"subject is added over the middle of this one later.{behind} {absent.capitalize()}." if on_toe else
                  " Put one bold point of interest that belongs to this setting (a landmark, creature, symbol or glowing "
                  "object, not a person) in the middle, about half the width.")
    not_on_side = f" No {_bare(toe_only)} in this picture: it is on the front of the shoe only." if toe_only else ""
    # One toe picture came back as a photograph of a stretched canvas on a wall, border and all.
    flat = (" This is the artwork itself, flat, filling the whole picture from edge to edge: not a photograph of a "
            "painting, no canvas, no wall, no frame, no margin.")
    side_open = (f" Leave the middle of the picture open and simple where a small subject will be added later: {absent}."
                 if on_side else (f" {absent.capitalize()}." if subject else ""))
    # The side picture's layout, in numbers from what the shoe shows. One band along the bottom fills the strip above
    # the sole and runs through the heel; the things sit in the open band above it, few, small and low, because the
    # model paints them higher and bigger than asked (both sloth shoes, and both replays of them).
    top, bottom = view["show_top"], view["show_bottom"]
    base_top = bottom - SIDE_BASE_SHOWN
    tall = SIDE_THING_HEIGHT * (base_top - top)
    center = base_top - 0.04 - tall / 2
    pc = lambda share: f"{share * 100:.0f}%"  # noqa: E731
    items = [
        {"name": SLIP_ON_BACKDROPS["toe"], "refs": refs, "prompt": (
            f"{opening} A painting, about {_aspect(root, slug, 'toe')}, of the background only, for the top of a shoe: "
            f"{setting}. Seen head-on.{toe_middle} Keep the left and right edges calm and low-detail, the same on both "
            f"sides, because the sides of the shoe join there.{flat}{no_subject}{look}{colors}{closing}")},
        {"name": SLIP_ON_BACKDROPS["back"], "refs": refs, "prompt": (
            f"{opening} A very wide panoramic painting, about {view['width_px'] / view['height_px']:.2f} wide to 1 tall, "
            f"of the background only: {setting}. It runs along one side of a shoe: the left edge is the toe end and "
            f"the right edge is the heel, where the picture meets its own mirror image. Along the bottom, one unbroken "
            f"band that belongs to this setting (a cloud bank in a sky, the ground in a landscape, water at sea) fills the "
            f"lowest {pc(1 - base_top)} of the picture and runs from the left edge all the way to the right edge, at the "
            f"same height at both edges, its top edge low, gently rolling and level all the way along, full of its own "
            f"texture, painted in the colors that kind of thing has in the reference picture, with no separate objects "
            f"in it or below its top edge. "
            f"The shoe shows only a level band of this picture, from about {pc(top)} to {pc(bottom)} of the way down, so "
            f"the things in it sit low: four to six separate things from the setting, each whole, the largest about "
            f"{pc(tall)} of the picture's height and none smaller than half that, their centers {pc(center)} of the way "
            f"down, spread evenly between 25% and 75% across. No thing's top is higher than {pc(top + 0.08)} of the way down, and none "
            f"reaches below the band's top edge by more than its own foot: a thing that belongs on the ground or the water "
            f"stands on the band, and a thing that belongs in the sky floats clear of it. Between them, only small low-detail texture. The leftmost 22% and the "
            f"rightmost 22% of the picture hold none of these things: only the open background, and the bottom band "
            f"running through, so that nothing shows twice beside its mirror image at the heel. The top {pc(top + 0.05)} "
            f"of the picture holds only the open background, with nothing that matters if it is cut off."
            f"{front}{side_open}{not_on_side}{no_subject}{look}{colors}{closing}")},
    ]
    if thing:
        items.append({"name": SIDE_OBJECT, "refs": refs, "prompt": (
            f"{thing}, as one object on its own, whole, in the same painted style as the reference.{look} One bold "
            f"clean outline around the whole object, with no glow, smoke, sparks or other marks outside the outline. "
            f"The object only, centered, nothing cropped, filling about 80% of the picture's width, on a plain flat bright "
            f"green (#00FF00) background with no ground, no shadow and no other objects. No green anywhere on the object. "
            f"No words.")})
    if subject:
        items.append({"name": FIGURE, "refs": subject_refs, "prompt": subject_prompt(subject, look)})
    return items


def cmd_prompts(root: Path, slug: str, subject: str | None, concept: str | None,
                subject_ref: Path | None = None, subject_on: str | None = None, side_object: str | None = None,
                setting: str | None = None, colors: str | None = None, toe_only: str | None = None,
                only: list[str] | None = None, note: str | None = None, feature: str | None = None) -> dict:
    """Stage the automatic panel prompts. `only` names the pictures to ask for again, the rest being kept as they
    are; `note` is one sentence added to each of those (what was wrong with the last one). A picture asked for
    again is saved under the next free name (back-backdrop-02.png), so nothing is overwritten."""
    items = panel_prompts(root, slug, subject, concept, subject_ref, subject_on, side_object, setting, colors, toe_only,
                          feature)
    if only:
        known = [item["name"] for item in items]
        unknown = [name for name in only if name not in known]
        if unknown:
            raise SystemExit(f"There is no picture called {', '.join(unknown)} for this shoe. Its pictures: {', '.join(known)}. "
                             "Nothing was staged.")
        items = [item for item in items if item["name"] in only]
        extra = " ".join((note or "").split())
        if extra:
            for item in items:
                item["prompt"] = item["prompt"].replace(" No words, no letters, no logos", f" {extra.rstrip('.')}. No words, no letters, no logos", 1) \
                    if " No words, no letters, no logos" in item["prompt"] else item["prompt"] + f" {extra.rstrip('.')}."
    stage = gen_image.stage_prompts(root, slug, "panels", items)
    notes = []
    both = shared_words(subject or "", setting or "") if is_slip_on(root, slug) else []
    if both:
        notes.append(f"The setting and the subject both say: {', '.join(both)}. The backgrounds are asked for with no "
                     f"{_bare(subject)}; if the setting's own {both[0]} could be taken for the subject's, leave it out of "
                     "the setting for the first round.")
    return {"staged": [item["name"] for item in stage["items"]], "notes": notes,
            "next": f"Show the customer these prompts. After their one yes: gen_image.py approve --slug {slug} "
                    f"--stage panels, then gen_image.py run --slug {slug} --stage panels."}


# ---------------------------------------------------------------- a low-top: subjects on one ground

UNSAID_STYLE = "Not said yet"        # what a brief's Style section holds before anyone has answered
GROUND_FILE = "ground.json"          # 01-concept: the low-top's ground and the subject for each piece
GROUND = "ground-texture"            # assets/raw picture of the ground, when it is a texture and not one flat color
GROUND_SUBJECTS = {"outside": "outside-subject", "inside": "inside-subject", "front": "front-subject"}
FRONT_SUBJECT_FILL = 0.5             # a front subject's share of the front's safe area, each way, at most
SIDE_SUBJECT_FILL = 0.98             # a side subject's share of the side's safe area, each way, at most
ACCENT_HEEL_CLEAR_MM = 30.0      # a side's accent keeps this far from the heel end of its piece, where the shoe curves away
GROUND_SLACK = 0.0               # none of a subject on a ground may lie past the safe line when it is placed
SIDE_SUBJECT_TRIM = 0.92             # and it is drawn at this share of the size the search found


def ground_spec(root: Path, slug: str) -> dict | None:
    """A low-top's ground and its subjects (run_design.py --ground ...), or None for any other shoe.

    A low-top's front and two sides are separate pieces that meet at stitched seams. Three painted backgrounds never
    agreed there (the lace-up tests of 2026-11-23: scored 7 of 10 at best, over six rounds). So a low-top is one
    ground on every piece, a flat color or a quiet even texture, with a subject of its own on each of three pieces.
    The ground is the same on both sides of every seam, so every seam matches.
    """
    path = design_dir(root, slug) / "01-concept" / GROUND_FILE
    if not path.is_file():
        return None
    spec = json.loads(path.read_text(encoding="utf-8"))
    spec["subjects"] = {piece: " ".join(str(words).split()) for piece, words in (spec.get("subjects") or {}).items()
                        if piece in GROUND_SUBJECTS and str(words or "").strip()}
    return spec


LOGO_ACCENT = "logo"                 # an accent given as this one word is the customer's own logo, used as it is
LOGO_SIDE_MAX_MM = 120.0             # a logo on a side grows to this at most
LOGO_BREATHE = 0.86                  # a logo on a side is drawn at this share of the largest size that fits
LOGO_LIGHT = 0.30                    # a logo whose ink covers less than this share of its own box is fine line work
LOGO_POP = 60                        # a logo this close in brightness (0 to 255) to its ground will not stand out


def is_logo(words: str) -> bool:
    return " ".join(str(words or "").lower().split()) == LOGO_ACCENT


def ground_color(spec: dict) -> tuple[int, int, int] | None:
    """The ground as one flat color, when its words give a hex value (#1B2440); None when it is a texture."""
    found = re.search(r"#([0-9A-Fa-f]{6})\b", spec.get("ground") or "")
    return tuple(int(found.group(1)[i:i + 2], 16) for i in (0, 2, 4)) if found else None


def ground_names(root: Path, slug: str) -> dict[str, str]:
    """The pictures a low-top on a ground needs: one per subject, and the ground when it is a texture."""
    spec = ground_spec(root, slug) or {"subjects": {}}
    names = {piece: GROUND_SUBJECTS[piece] for piece, words in spec["subjects"].items() if not is_logo(words)}
    if ground_color(spec) is None:
        names["ground"] = GROUND
    return names


def ground_prompts(root: Path, slug: str, spec: dict, concept: str | None = None) -> list[dict]:
    """The pictures for a low-top on a ground: the ground itself when it is a texture, and each piece's subject."""
    drawn = {piece: words for piece, words in spec["subjects"].items() if not is_logo(words)}
    if not drawn and ground_color(spec) is not None:
        raise SystemExit("A low-top in one flat color with no drawn accent has no picture to make: it is built as it is. "
                         "Run run_design.py again without staging.")
    refs = _concept_refs(root, slug, concept)
    style_text = _section(_read(design_dir(root, slug) / "01-concept" / "brief.md"), "Style")
    # A uniform shoe has no concept: its pictures are asked for in words alone.
    look = ((" Same painted style as the reference." if refs else "")
            + (f" {style_text.rstrip('. ')}." if style_text and UNSAID_STYLE not in style_text else ""))
    items = []
    if ground_color(spec) is None:
        # Even all over, and it may hold small scattered things from the story: a bare ground with three small subjects
        # read as "a plain shoe with decals" on the first two (2026-11-23).
        items.append({"name": GROUND, "refs": refs, "prompt": (
            f"Use the reference picture for its colors and its finish only. An even all-over surface that fills the whole "
            f"picture from edge to edge: {spec['ground'].strip().rstrip('.')}. Anything scattered on it is small, all at "
            f"about one size, and spread evenly at one spacing everywhere, each thing whole. It is the same everywhere: "
            f"the same colors, the same brightness and the same density from the left edge to the right edge and from "
            f"the top to the bottom. It is a surface, not a picture: no large object, no scene, no horizon, no sky, no "
            f"ground line, no light source, no glow, no vignette, no gradient, no border, no frame, no margin. Quiet, so "
            f"that larger things laid on top of it stand out.{look} No words, no letters, no logos, no shoe.")})
    for piece, words in drawn.items():
        prompt = (front_subject_prompt(words, look) if piece == "front"
                  else side_subject_prompt(words, look, piece, spec.get("ground") or ""))
        items.append({"name": GROUND_SUBJECTS[piece], "refs": refs, "prompt": prompt})
    if not refs:
        for item in items:      # no picture is sent with these, so they do not speak of one
            for sentence in ("Use the reference picture for its colors and its finish only. ",
                             "Use the reference picture for its finish and its colors. ",
                             " Where the reference picture shows one of these things, draw it as it is drawn there; paint the rest new in the same finish.",
                             " Where the reference picture shows it, draw it as it is drawn there; otherwise paint it new in the same finish."):
                item["prompt"] = item["prompt"].replace(sentence, "")
            item["prompt"] = item["prompt"][:1].upper() + item["prompt"][1:]
    return items


def side_subject_prompt(words: str, look: str, piece: str, ground: str = "") -> str:
    """A side's accent on a ground: one compact thing, facing the toe, bold against the ground it is laid on.

    Decided by Reid on 2026-11-23 after two rounds: a low-top is pattern-first, and its subjects are accents. A side's
    safe area is tall only at the heel, so a wide row of things came out smaller than one figure did (a third of the
    side's height against two thirds), and an orange fox was half lost among the ground's orange leaves. On the right
    shoe's outside the toe is to the right, and on its inside to the left.
    """
    toward = "right" if piece == "outside" else "left"
    # Told "it is laid on this ground: deep navy ...", the model painted a navy panel behind the robot. So the ground
    # is named only as something to differ from, and the prompt says again that none of it is painted.
    against = (f" Later it is printed on a surface that is {ground.strip().rstrip('.')}: do not paint any of that surface, "
               f"and give the thing colors clearly lighter or darker than it, so that it stands out." if ground.strip() else "")
    return (f"Use the reference picture for its finish and its colors. {words.strip().rstrip('.')}, as one thing on its "
            f"own, compact, about as wide as it is tall, large and simple, and nothing else. If it faces or moves any way, "
            f"it faces toward the {toward}. Where the reference picture shows it, draw it as it is drawn there; otherwise "
            f"paint it new in the same finish.{look}{against} The whole of it is in the picture from its top to its feet, "
            f"nothing cropped, bold enough to read when it is printed about 4 cm tall. Only the thing itself: no ground, no "
            f"shadow, no scenery, no sky and no patch of background behind it or inside it. One clean dark outline runs "
            f"round it, with no glow, smoke, sparks or loose specks outside the outline. It is centered and fills about 85% "
            f"of the picture's width or height, whichever it reaches first. On a plain flat bright green (#00FF00) "
            f"background. No green anywhere on it. No words.")


def front_subject_prompt(words: str, look: str) -> str:
    """The front's subject on a ground: one compact thing that reads from above, with no background of its own."""
    return (f"Use the reference picture for its finish and its colors. {words.strip().rstrip('.')}, as one compact emblem "
            f"seen from directly above, about as wide as it is tall, whole, and nothing else. Where the reference picture "
            f"shows it, draw it as it is drawn there; otherwise paint it new in the same finish.{look} Only the thing "
            f"itself: no ground, no shadow, no scenery and no patch of background behind it or inside it. One clean dark "
            f"outline runs round it, with no glow or loose specks outside the outline. It is centered and fills about 85% "
            f"of the picture. On a plain flat bright green (#00FF00) background. No green anywhere on it. No words.")


def _cut_out(path: Path, what: str) -> Image.Image:
    with Image.open(path) as picture:
        crop = picture.convert("RGBA")
    art = cut(crop, key_color(crop), 60, 1.0)
    # A second green behind the subject. The model sometimes paints the thing on a darker green panel inside the bright
    # green picture; the panel is not the edge's color, so it stayed, and printed as a dim rectangle behind the robot
    # (2026-11-23). The prompt asks for no green anywhere on the subject, so a kept area that is plainly green is
    # background: where it is more than a twelfth of what was kept, it is cut too.
    import numpy as np

    rgb = np.asarray(crop.convert("RGB")).astype(int)
    alpha = np.asarray(art.getchannel("A")).copy()
    green = (rgb[..., 1] - np.maximum(rgb[..., 0], rgb[..., 2]) > 35) & (rgb[..., 1] > 45)
    kept = alpha >= 128
    if kept.any() and (green & kept).sum() > kept.sum() / 12:
        alpha[green] = 0
        art.putalpha(Image.fromarray(alpha).filter(ImageFilter.GaussianBlur(1.0)))
    # A flat panel of any other color behind the subject (a navy one, when the prompt named a navy ground): what was
    # kept is a box whose four corners are solid and one color. That color is cut away too, from the box's own edges.
    box = art.getchannel("A").point(lambda value: 255 if value >= 128 else 0).getbbox()
    if box is not None:
        inner = art.crop(box)
        corners = [inner.getpixel(point) for point in ((2, 2), (inner.width - 3, 2), (2, inner.height - 3), (inner.width - 3, inner.height - 3))]
        if all(c[3] >= 128 for c in corners) and max(max(abs(c[i] - corners[0][i]) for i in range(3)) for c in corners) <= 24:
            art = cut(inner, tuple(corners[0][:3]), 40, 1.0)
    bbox = art.getchannel("A").getbbox()
    if bbox is None:
        raise SystemExit(f"Nothing was left after cutting {what}. Check the picture's plain background.")
    solid = art.getchannel("A").point(lambda value: 255 if value >= 128 else 0)
    edge = Image.new("L", art.size, 0)
    edge.paste(255, (0, 0, art.width, 4)); edge.paste(255, (0, art.height - 4, art.width, art.height))
    edge.paste(255, (0, 0, 4, art.height)); edge.paste(255, (art.width - 4, 0, art.width, art.height))
    if ImageStat.Stat(solid, edge).mean[0] > 0.5 * 255:
        # Most of the picture's outer edge is still there: the background was not found, and it would print as a slab.
        raise SystemExit(f"The plain background of {what} ({path.name}) was not cut away: most of the picture's edge is "
                         "still solid. Ask for the picture again; nothing was built.")
    return art.crop(bbox)


def build_ground(root: Path, slug: str, iteration: str, spec: dict, tongue_text: str | None = None) -> dict:
    """A low-top on a ground: the same ground on all four pieces, and each subject on its own piece.

    A side's subject is as large as that side's safe area allows and stands at its bottom, by the sole; it never
    reaches a seam, because the safe area stops short of them. The front's subject is held to FRONT_SUBJECT_FILL of
    the front's safe area: the front wraps over the toe, and a large thing there reads as tilted or cut from the side.
    The tongue carries the ground and the logo.
    """
    intake.refuse_build(root, slug)
    product_id = product_id_of(root, slug)
    quarters = profiles.main_part(product_id)
    tongue = next(name for name in profiles.part_names(product_id) if name != quarters)
    print_px, dpi = catalog_print(root, slug, "right_quarter")
    ppm = print_px / print_mm(print_px, dpi)
    record = panel_paint._record(root, slug)
    folder = iteration_dir(root, slug, iteration)
    if any(folder.glob("*_transforms.json")):
        raise SystemExit(f"{iteration} already has scenes. Pick a new iteration.")
    names = ground_names(root, slug)
    raw = {key: newest_raw(root, slug, name) for key, name in names.items()}
    missing = [names[key] for key, path in raw.items() if path is None]
    if missing:
        raise SystemExit(f"Missing pictures in assets/raw: {', '.join(missing)}. Run the panels stage first.")
    report: dict = {"iteration": iteration, "layers": {}, "warnings": [], "ground": spec["ground"]}

    # The ground: one flat color, or one texture at one scale, each piece taking its own part of it.
    pieces = {"outside": quarters, "inside": quarters, "vamp": tongue, "tongue": tongue}
    boxes = {piece: panel_paint._box(record, piece) for piece in pieces}
    sizes = {piece: (box[2] - box[0], box[3] - box[1]) for piece, box in boxes.items()}
    flat = ground_color(spec)
    if flat is None:
        with Image.open(raw["ground"]) as source:
            texture, framed = trim_frame(source.convert("RGB"))
        if framed:
            report["warnings"].append(f"The ground picture ({raw['ground'].name}) came back inside a plain frame. The frame was cut off.")
        scale = max(max(w / texture.width, h / texture.height) for w, h in sizes.values())
        texture = texture.resize((round(texture.width * scale) + 1, round(texture.height * scale) + 1), Image.Resampling.LANCZOS)

    def ground_for(piece: str) -> Image.Image:
        w, h = sizes[piece]
        if flat is not None:
            return Image.new("RGBA", (w, h), flat + (255,))
        if piece == "inside":                          # the outside's own part, mirrored: the heel ends are one picture
            art = ImageOps.mirror(ground_for("outside"))
            return art if art.size == (w, h) else ImageOps.fit(art, (w, h), centering=(1.0, 0.5))
        share = {"outside": 0.0, "vamp": 0.5, "tongue": 1.0}[piece]
        left, top = round((texture.width - w) * share), round((texture.height - h) * share)
        return texture.crop((left, top, left + w, top + h)).convert("RGBA")

    layers = {quarters: [], tongue: []}
    for piece, part in pieces.items():
        file = _save_asset(root, slug, f"{piece}-{iteration}", ground_for(piece))
        layers[part].append(panel_paint.layer_for(f"{piece}-{iteration}", file, boxes[piece], ppm))

    # The subjects.
    safe = {**safe_masks("R", print_px, product_id, quarters), **safe_masks("R", print_px, product_id, tongue)}
    turn = int(profiles.logo_spots(product_id, tongue)["tongue"]["turn"])
    logos = []
    for where, words in spec["subjects"].items():
        piece = "vamp" if where == "front" else where
        if is_logo(words):
            logos.append((where, piece))        # laid as a logo layer once the scenes exist, so the left shoe redraws it upright
            continue
        art = _cut_out(raw[where], f"the {where} subject")
        file = _save_asset(root, slug, f"subject-{where}-{iteration}", art)
        if where == "front":
            spot = place_on_piece(art, safe[piece], ppm, turn, FRONT_SUBJECT_FILL, slack=GROUND_SLACK)
            rotation = turn
        else:
            # Off the heel's curve. The safe area is tallest at the heel end, so a tall narrow accent landed there and
            # wrapped round the heel: it showed from behind and hardly at all from the side (a tree, a robot; 2026-11-23).
            room = safe[piece].copy()
            box = room.getbbox()
            clear = round(ACCENT_HEEL_CLEAR_MM * ppm)
            heel_strip = (box[0], 0, box[0] + clear, room.height) if where == "outside" else (box[2] - clear, 0, box[2], room.height)
            room.paste(0, heel_strip)
            if room.getbbox() is None:
                room = safe[piece]
            safe = {**safe, piece: room}
            left, top, right, bottom = (v / ppm for v in safe[piece].getbbox())
            first = place_on_piece(art, safe[piece], ppm, 0, SIDE_SUBJECT_FILL, slack=GROUND_SLACK)
            # The same size again, drawn toward the bottom of the safe area under where it first fitted: by the sole.
            spot = place_on_piece(art, safe[piece], ppm, 0, SIDE_SUBJECT_FILL, max_height=first["height"],
                                  prefer=(first["x"] + first["width"] / 2, bottom), slack=GROUND_SLACK)
            # The search works at a sixth of print size and lets a few pixels past the safe line, so pull it in a
            # little, about the middle of its foot: it keeps its place by the sole.
            width, height = SIDE_SUBJECT_TRIM * spot["width"], SIDE_SUBJECT_TRIM * spot["height"]
            spot = {"x": round(spot["x"] + (spot["width"] - width) / 2, 3), "y": round(spot["y"] + spot["height"] - height, 3),
                    "width": round(width, 3), "height": round(height, 3)}
            rotation = 0
        spot = {key: float(value) for key, value in spot.items()}
        # The outside's subject is the shoe's main subject (figure-...), as on every other shoe.
        name = f"figure-{iteration}" if where == "outside" else f"figure-{where}-{iteration}"
        layers[pieces[piece]].append({"name": name, "kind": "image", "file": file, **spot, "scale": 1, "rotation": rotation,
                                      "flip": False, "visible": True, "locked": False})
        report["layers"][where] = {**spot, "subject": words}

    scenes = {}
    for part in (quarters, tongue):
        scenes[part] = board.blank_scene(root, slug, "R", part)
        scenes[part]["layers"] = layers[part] + scenes[part]["layers"]
    # The logo as an accent: the customer's own file, never redrawn, as large as its place allows.
    logo = intake.logo_file(root, slug)
    logo_rel = logo.resolve().relative_to(root.resolve()).as_posix() if logo is not None else None
    for where, piece in logos:
        zone = safe[piece].convert("L")
        if where != "front":
            box = zone.getbbox()
            clear = round(ACCENT_HEEL_CLEAR_MM * ppm)
            zone = zone.copy()
            zone.paste(0, (box[0], 0, box[0] + clear, zone.height) if where == "outside" else (box[2] - clear, 0, box[2], zone.height))
        scene = scenes[pieces[piece]]
        spot = "vamp" if where == "front" else where
        board.add_logo({"scene": scene}, spot, zone, logo_rel)
        layer = next(item for item in scene["layers"] if item["name"] == profiles.logo_spots(product_id, pieces[piece])[spot]["name"])
        box = zone.getbbox()
        most = (FRONT_SUBJECT_FILL * (box[2] - box[0]) / ppm) if where == "front" else LOGO_SIDE_MAX_MM
        sized = ("width", "height") if logo_rel else ("size_mm",)
        if logo_rel and where != "front":
            # add_logo centers it on the zone's deepest point, where a wide mark came out about 31 mm across. Find the
            # largest place its own outline fits, as an accent's is found, and start from there.
            with Image.open(logo) as picture:
                mark = picture.convert("RGBA")
            mark = mark.crop(mark.getchannel("A").getbbox())
            found = place_on_piece(mark, zone, ppm, 0, SIDE_SUBJECT_FILL, slack=GROUND_SLACK)
            trial = dict(layer, width=round(min(most, found["width"]), 3))
            trial["height"] = round(trial["width"] * layer["height"] / layer["width"], 3)
            trial["x"], trial["y"] = round(found["x"] + found["width"] / 2, 3), round(found["y"] + found["height"] / 2, 3)
            for _ in range(12):
                if board.logo_fits(scene, trial, zone):
                    layer.update(trial)
                    break
                trial["width"], trial["height"] = round(trial["width"] * 0.95, 3), round(trial["height"] * 0.95, 3)
            # Room to breathe: at its largest it sat on the sole line and against the front seam (both uniform tests).
            layer["width"], layer["height"] = round(layer["width"] * LOGO_BREATHE, 3), round(layer["height"] * LOGO_BREATHE, 3)
            sized = ()          # placed and sized: it is not grown again below
        while sized:                        # grow it while it still fits its place (a side's file logo is already placed)
            before = {key: layer[key] for key in sized}
            for key in sized:
                layer[key] = round(layer[key] * 1.06, 3)
            too_big = (layer["width"] > most) if logo_rel else (layer["size_mm"] > 30)
            if too_big or not board.logo_fits(scene, layer, zone):
                layer.update(before)
                break
        report["layers"][where] = {"logo": logo_rel or "the StepWeave wordmark",
                                   **{key: layer[key] for key in ("width", "height", "size_mm") if key in layer}}
    if logos and logo is not None:
        # Does it pop? A logo near its ground in brightness is lost on it.
        with Image.open(logo) as picture:
            mark = picture.convert("RGBA")
        ink = ImageStat.Stat(mark.convert("L"), mark.getchannel("A").point(lambda value: 255 if value > 128 else 0)).mean[0]
        under = ImageStat.Stat(ground_for("outside").convert("L")).mean[0]
        report["logo_contrast"] = round(abs(ink - under))
        box = mark.getchannel("A").getbbox()
        solid = ImageStat.Stat(mark.getchannel("A").crop(box).point(lambda value: 255 if value > 128 else 0)).mean[0] / 255
        report["logo_weight"] = round(solid, 2)
        if solid < LOGO_LIGHT:
            # Thin line art: its color can contrast and it still reads faint at 4 cm (a fox drawn in gold line on navy).
            report["warnings"].append(
                f"The logo is fine line work (its lines cover {solid:.0%} of its own box), so on a shoe it reads as a faint "
                "mark from a few steps away. Offer a bolder or filled version of the logo, or the version with the "
                "company's name.")
        if abs(ink - under) < LOGO_POP:
            report["warnings"].append(
                f"The logo is close in brightness to the ground ({ink:.0f} against {under:.0f} of 255), so it will not stand "
                "out. Offer a lighter or darker ground, or the logo's one-color version in white or black.")
    if tongue_text:
        from tongue_defaults import apply_tongue_text

        report["tongue_text"] = apply_tongue_text(root, slug, scenes[tongue], tongue_text)
    for part in (quarters, tongue):
        scene_mod.export_scene(root, slug, iteration, scenes[part])
    report["files"] = sorted(p.name for p in folder.glob("*_transforms.json"))
    (design_dir(root, slug) / "current-iteration.txt").write_text(iteration, encoding="utf-8")
    import contact_sheet

    report["sheet"] = contact_sheet.build_sheet(root, slug, iteration).resolve().relative_to(root.resolve()).as_posix()
    return report


# ---------------------------------------------------------------- picture work

def newest_raw(root: Path, slug: str, name: str) -> Path | None:
    """The newest assets/raw picture made for this name: name.png, name-02.png, ..."""
    folder = design_dir(root, slug) / "assets" / "raw"
    found = [path for path in folder.glob(f"{name}*.png") if re.fullmatch(rf"{re.escape(name)}(-\d\d)?\.png", path.name)]
    return max(found, key=lambda path: path.stat().st_mtime) if found else None


def _edge_color(art: Image.Image, mask: Image.Image, side: str, band: int) -> tuple[int, int, int]:
    strip = panel_paint._edge_strip(mask, side, band)
    mean = ImageStat.Stat(art.convert("RGB"), strip).mean
    return tuple(round(value) for value in mean[:3])


def blend_edge(art: Image.Image, color: tuple[int, int, int], band: int, side: str) -> Image.Image:
    """Fade one side of a painting toward a color over band pixels."""
    width, height = art.size
    ramp = Image.new("L", (width, 1), 0)
    for x in range(width):
        distance = x if side == "left" else width - 1 - x
        ramp.putpixel((x, 0), max(0, round(255 * (1 - distance / band))) if distance < band else 0)
    ramp = ramp.resize((width, height)).filter(ImageFilter.GaussianBlur(2))
    flat = Image.new("RGBA", (width, height), color + (255,))
    out = Image.composite(flat, art, ramp)
    out.putalpha(art.getchannel("A"))
    return out


def blend_edge_follow(art: Image.Image, color: tuple[int, int, int], band: int, side: str, mask: Image.Image) -> Image.Image:
    """Fade one end of a painting toward a color, following the piece's own slanted end (row by row)."""
    import numpy as np

    width, height = art.size
    solid = np.asarray(mask.convert("L").resize((width, height))) >= 128
    xs = np.arange(width)[None, :]
    ramp = np.zeros((height, width), np.float32)
    for y in range(height):
        cols = np.where(solid[y])[0]
        if cols.size == 0:
            continue
        distance = xs[0] - cols.min() if side == "left" else cols.max() - xs[0]
        ramp[y] = np.clip(1 - distance / band, 0, 1)
    ramp_img = Image.fromarray((ramp * 255).astype("uint8")).filter(ImageFilter.GaussianBlur(2))
    flat = Image.new("RGBA", (width, height), color + (255,))
    out = Image.composite(flat, art, ramp_img)
    out.putalpha(art.getchannel("A"))
    return out


def _rect(name: str, x: float, y: float, width: float, height: float, color: tuple[int, int, int]) -> dict:
    return {"name": name, "kind": "rect", "x": round(x, 3), "y": round(y, 3), "width": round(width, 3),
            "height": round(height, 3), "fill": "#%02X%02X%02X" % color, "scale": 1, "rotation": 0,
            "flip": False, "visible": True, "locked": False}


def _row_color(art: Image.Image, top: bool) -> tuple[int, int, int]:
    rows = max(4, art.height // 40)
    box = (0, 0, art.width, rows) if top else (0, art.height - rows, art.width, art.height)
    mean = ImageStat.Stat(art.crop(box).convert("RGB")).mean
    return tuple(round(value) for value in mean[:3])


def _save_asset(root: Path, slug: str, name: str, art: Image.Image) -> str:
    out = design_dir(root, slug) / "assets" / f"{name}.png"
    if out.exists():
        raise SystemExit(f"{out.name} already exists. Use a new iteration name; assets are never overwritten.")
    out.parent.mkdir(parents=True, exist_ok=True)
    art.save(out, "PNG")
    return out.resolve().relative_to(root.resolve()).as_posix()


def _inside(mask: Image.Image, box: tuple[int, int, int, int]) -> bool:
    """Every sampled point of a pixel box lies inside the mask."""
    x0, y0, x1, y1 = box
    for i in range(5):
        for j in range(5):
            x = round(x0 + (x1 - x0) * i / 4)
            y = round(y0 + (y1 - y0) * j / 4)
            if not (0 <= x < mask.width and 0 <= y < mask.height) or mask.getpixel((x, y)) < 128:
                return False
    return True


def place_figure(art: Image.Image, safe: Image.Image, safe_box_mm: tuple[float, float, float, float], ppm: float) -> dict:
    """Size and place the figure toward the heel, wholly inside the safe area, standing near the bottom."""
    left, top, right, bottom = safe_box_mm
    height = (bottom - top) * FIGURE_HEIGHT
    for _ in range(20):
        width = height * art.width / art.height
        cx = left + (right - left) * FIGURE_HEEL_SHARE
        x = cx - width / 2
        y = bottom - 8 - height
        for _ in range(60):
            box = tuple(round(v * ppm) for v in (x, y, x + width, y + height))
            if _inside(safe, box):
                return {"x": round(x, 3), "y": round(y, 3), "width": round(width, 3), "height": round(height, 3)}
            y -= 1.5 if y > top else 0
            if y <= top:
                break
        height *= 0.92
    raise SystemExit("The figure does not fit inside the safe area at any size. Check the picture.")


def reading_subject(root: Path, slug: str) -> dict | None:
    """The main subject's box on the chosen concept, as a helper read it off the grid: x, y, w, h in percent."""
    concept = intake.chosen_concept(root, slug)
    if concept is None:
        return None
    lines = concept_overlay.read_reading(concept_overlay.reading_path(root, slug, concept))
    return next((line for line in lines if line["name"] == "subject"), None)


def concept_feature(root: Path, slug: str, feature: str) -> dict | None:
    """The reading's line for a second key thing: the first line named `feature`, else the first whose name or
    description shares a word of four letters or more with it ("a striped hot-air balloon" finds "balloon")."""
    concept = intake.chosen_concept(root, slug)
    if concept is None:
        return None
    lines = concept_overlay.read_reading(concept_overlay.reading_path(root, slug, concept))
    named = next((line for line in lines if line["name"] == "feature"), None)
    if named:
        return named
    words = {word for word in re.findall(r"[a-z]{4,}", feature.lower())}
    for line in lines:
        if line["name"] in {"subject", "head"}:
            continue
        text = f"{line['name']} {line.get('what', '')}".lower()
        if words & set(re.findall(r"[a-z]{4,}", text)):
            return line
    return None


def place_on_piece(art: Image.Image, safe: Image.Image, ppm: float, turn: int = 0, fill: float = 0.95,
                   max_height: float | None = None, prefer: tuple[float, float] | None = None,
                   slack: float = 0.004) -> dict:
    """Put a subject in a piece's safe area as large as its own outline allows, nearest the middle.

    A piece's safe area can be a wedge, so a box is a poor test. The cutout's solid pixels (turned the
    way they will print) must lie inside the safe area; the largest size that has a place wins.
    `max_height` (mm) keeps it from growing past the size it has in the concept, and `prefer` (mm, the
    subject's centre) replaces the middle of the safe area as the place it is drawn toward.
    """
    import numpy as np

    step = 6                                   # work at 1/6 of print resolution
    n = safe.width // step
    safe_small = np.asarray(safe.convert("L").resize((n, n), Image.Resampling.BOX)) >= 128
    outside = (~safe_small).astype(float)
    ys, xs = np.where(safe_small)
    cy, cx = ys.mean(), xs.mean()
    left, top, right, bottom = (v / ppm for v in safe.getbbox())
    ratio = art.width / art.height
    height = min((bottom - top) * fill, (right - left) * fill / ratio)
    if max_height:
        height = min(height, max_height)
    if prefer:
        cx, cy = prefer[0] * ppm / step, prefer[1] * ppm / step
    size = 2 * n
    out_f = np.fft.rfft2(outside, s=(size, size))
    while height > 8:
        width = height * ratio
        shape = art.rotate(turn, expand=True) if turn else art
        w, h = max(1, round(width * ppm / step)), max(1, round(height * ppm / step))
        solid = np.asarray(shape.getchannel("A").resize((w, h), Image.Resampling.BOX)) >= 128
        if solid.any() and w < n and h < n:
            alpha = np.zeros((n, n))
            alpha[:h, :w] = solid
            bad = np.fft.irfft2(out_f * np.conj(np.fft.rfft2(alpha, s=(size, size))), s=(size, size))[:n - h + 1, :n - w + 1]
            ok = bad <= slack * solid.sum()     # the share of the subject that may lie past the safe line
            if ok.any():
                oy, ox = np.where(ok)
                nearest = np.argmin((oy + h / 2 - cy) ** 2 + (ox + w / 2 - cx) ** 2)
                return {"x": round(ox[nearest] * step / ppm, 3), "y": round(oy[nearest] * step / ppm, 3),
                        "width": round(width, 3), "height": round(height, 3)}
        height *= 0.96
    raise SystemExit("The subject does not fit inside the safe area at any size. Check the picture.")


def _heel_rows(art: Image.Image, quiet_px: int):
    """The heel end (the right edge) of a back picture, and each row's usual color there.

    A mirrored background does not twin when it runs in level bands (a sky, a horizon, a ground), so
    the background is taken row by row: the median color of the row across the quiet zone itself.
    A row that is one color all the way across the zone is its own mirror image, whatever it shows.
    (A wider window was tried and dropped: a cloud bank that rightly stops short of the heel became
    the row's usual color, and the plain sky at the heel was then counted as a thing.)
    """
    import numpy as np

    pixels = np.asarray(art.convert("RGB"), dtype=float).copy()
    quiet_px = max(1, min(quiet_px, art.width))
    usual = np.median(pixels[:, -quiet_px:], axis=1)       # one color per row
    return pixels, usual, quiet_px


def through_rows(art: Image.Image):
    """Which rows of a back picture belong to a band that runs its whole width (a cloud bank, a ground).

    Such a band is its own mirror image at the heel however lumpy its texture, so it is left alone
    there: fading it would smear it into stripes, and stopping it short leaves a gap, as Sloths
    Adventures' it003 showed. A row counts when its usual color across the whole picture is far from
    the usual color of the picture's top (the open sky or wall), and only the unbroken run of such
    rows up from the bottom edge counts, so a thing that sits in open background never hides here.
    """
    import numpy as np

    pixels = np.asarray(art.convert("RGB"), dtype=float)
    across = np.median(pixels, axis=1)                                   # one color per row, whole width
    open_color = np.median(across[:max(1, round(len(across) * 0.15))], axis=0)
    distance = np.sqrt(((across - open_color) ** 2).sum(axis=1))
    # A dark cloud bank fades toward the sky's color at its foot and is shaded in places (both replays of the sloth
    # shoes): the run may start a little above the bottom edge, and holds on rows a little nearer the top's color,
    # as long as some of its rows are plainly far from it. The foot under the run is part of the band.
    through = np.zeros(len(distance), dtype=bool)
    row = len(distance) - 1
    while row >= len(distance) * (1 - HEEL_BAND_FOOT) and distance[row] <= HEEL_BAND_LOW:
        row -= 1
    start = row
    while row >= 0 and distance[row] > HEEL_BAND_LOW:
        row -= 1
    if start > row and (distance[row + 1:start + 1] > HEEL_BAND_DISTANCE).any():
        through[row + 1:] = True
    return through


def heel_things(art: Image.Image, quiet_px: int, seen=None):
    """The things in the heel end that would show as a pair at the heel: (their pixels, the rows that count).

    The first is a true/false picture of the heel end alone, each thing whole, with whatever of it the collar or
    the sole hides; the second says which rows the shoe shows. A thing is a joined group of pixels far from their row's
    usual color. Four kinds of group are left out, each one counted and faded by the first heel check when it
    should not have been (both sloth shoes and both replays of them, 20 saved side pictures):

    - what lies in rows the shoe never shows, above the collar or under the sole (`seen` is `side_seen`'s answer,
      both halves together; only its rows are used, since the safe area stops short of the heel line and the
      print does not);
    - a group that stands on the through band: the lumps of a cloud bank that rise above its level top;
    - a group that runs from the start of the heel end to the heel line: a streak of cloud is its own mirror image;
    - a group narrower or lower than HEEL_THING_MM in what shows: small stars read as a field of stars, and a thin
      streak of cloud or dust as one streak, not as twins.
    """
    import numpy as np

    pixels, usual, quiet_px = _heel_rows(art, quiet_px)
    height = len(pixels)
    busy = np.sqrt(((pixels[:, -quiet_px:] - usual[:, None, :]) ** 2).sum(axis=2)) > HEEL_BUSY_DISTANCE
    through = through_rows(art)
    busy[through] = False                                    # a band that runs the whole width mirrors cleanly
    rows = np.ones(height, dtype=bool) if seen is None else np.asarray(seen)[:, -quiet_px:].any(axis=1)
    counted = rows & ~through
    band_top = int(np.argmax(through)) if through.any() else None
    cell = SIDE_CELL
    tall, wide = height // cell, quiet_px // cell
    things = np.zeros_like(busy)
    if not tall or not wide:
        return things, counted
    small = busy[:tall * cell, :wide * cell].reshape(tall, cell, wide, cell).mean(axis=(1, 3)) > 0.34
    cell_rows = counted[:tall * cell].reshape(tall, cell).any(axis=1)
    long_cells = HEEL_THING_MM * (quiet_px / HEEL_QUIET_MM) / cell
    for r, c in _groups(small):
        shown = cell_rows[r]                                 # its size is taken from what of it shows
        if not shown.any() or min(np.ptp(r[shown]), np.ptp(c[shown])) + 1 < long_cells:
            continue
        if band_top is not None and (r.max() + 1) * cell >= band_top - cell:
            continue                                         # stands on the band: its crest
        if c.min() == 0 and c.max() == wide - 1:
            continue                                         # runs right through the heel end
        for y, x in zip(r, c):
            things[y * cell:(y + 1) * cell, x * cell:(x + 1) * cell] = True
    things &= busy
    return things, counted


def heel_busy(art: Image.Image, quiet_px: int, seen=None) -> float:
    """The share of the heel end, in the rows the shoe shows, taken by things that would twin: 0 for none."""
    things, counted = heel_things(art, quiet_px, seen)
    return float(things[counted].mean()) if counted.any() else 0.0


def quiet_heel(art: Image.Image, quiet_px: int, seen=None) -> Image.Image:
    """Fade the things in the heel end (`heel_things`) into their rows' own background, so none meets its mirror image.

    Only those things are touched, with a soft edge. The through band, the lumps that rise from it, streaks that
    run through the heel end, small stars and the sky itself stay as painted: the first version faded every row of
    the heel end, which took a cloud that rose above the bank at the heel (Sloths Adventures it004) and smeared
    streaks of cloud into stripes. A thing that starts before the heel end is faded in gradually from there.
    """
    import numpy as np
    from PIL import ImageFilter

    pixels, usual, quiet_px = _heel_rows(art, quiet_px)
    things, _ = heel_things(art, quiet_px, seen)
    if not things.any():
        return art.convert("RGB")
    soft = max(2, round(quiet_px / HEEL_QUIET_MM))                  # about a millimeter
    # Two millimeters wider than the thing, so its outline, its ring and its glow go with it.
    # A thing that crosses the start of the heel end is faded in over the first 40% of the zone, that thing alone
    # (row by row it left hard stripes beside the line), so it has no hard edge there.
    weight = things.astype(float)
    cell = SIDE_CELL
    ramp = np.clip(np.arange(quiet_px) / (quiet_px * 0.4), 0, 1)
    for r, c in _groups(things[::cell, ::cell]):
        if c.min() == 0:
            for y, x in zip(r, c):
                weight[y * cell:(y + 1) * cell, x * cell:(x + 1) * cell] *= ramp[x * cell:(x + 1) * cell][None, :]
    mask = Image.fromarray((weight * 255).round().astype("uint8"), "L").filter(ImageFilter.MaxFilter(4 * soft + 1))
    gone = np.asarray(mask.filter(ImageFilter.GaussianBlur(soft)), dtype=float) / 255
    gone[:, 0] = 0.0                                                # the first column of the zone is never changed
    gone[:, 1:soft] = np.minimum(gone[:, 1:soft], (np.arange(1, soft) / soft)[None, :])
    # The background each row is faded into: the row's usual color away from the things. Where things, or the lumps
    # of the cloud bank, take most of a row there is none to read, and the color comes from the nearest rows that
    # have one: a thing just above the bank was otherwise faded into the bank's color, as a flat bar.
    zone = pixels[:, -quiet_px:]
    busy = np.sqrt(((zone - usual[:, None, :]) ** 2).sum(axis=2)) > HEEL_BUSY_DISTANCE
    clear = (gone < 0.02) & ~busy
    enough = (clear.sum(axis=1) >= quiet_px * 0.25) & (busy.mean(axis=1) < 0.35)
    band = through_rows(art)
    if band.any():                                                   # the rows just above the bank are its crest
        top = int(np.argmax(band))
        enough[max(0, top - 4 * soft):] = False
    for y in np.nonzero(enough)[0]:
        usual[y] = np.median(zone[y][clear[y]], axis=0)
    if enough.any() and not enough.all():
        known = np.nonzero(enough)[0]
        for channel in range(3):
            usual[:, channel] = np.interp(np.arange(len(usual)), known, usual[known, channel])
    gone[through_rows(art)] = 0.0
    pixels[:, -quiet_px:] = zone * (1 - gone[:, :, None]) + usual[:, None, :] * gone[:, :, None]
    return Image.fromarray(pixels.round().astype("uint8"), "RGB")


def side_seen(view: dict, safe, size: tuple[int, int]) -> dict:
    """What of a slip-on's back picture each half of the shoe shows: one true/false picture per half.

    `safe` is the back piece's safe area over `view["box"]`; `size` is the picture's size on the panel
    (before the strip it stands on). The picture is laid as panel_paint.bend_art lays it: its right
    edge on the heel, its bottom on the sole edge, the strip below it.
    """
    import numpy as np

    width, height = size
    full = height + round(view["pad_px"])
    zoom = max(view["t_max"] / width, view["h_max"] / full, 1e-6)
    col = np.clip(np.round((round(width * zoom) - 1 - view["t"]) / zoom), 0, width - 1).astype(int)
    row = np.round((round(full * zoom) - 1 - view["h"]) / zoom).astype(int)
    left = (np.arange(view["box"][0], view["box"][2]) < view["notch"][0])[None, :]
    halves = {}
    for name, half in (("left", left), ("right", ~left)):
        keep = safe & half & (row >= 0) & (row < height)
        seen = np.zeros((height, width), dtype=bool)
        seen[row[keep], col[keep]] = True
        # The panel is turned to follow the sole, so single pixels are skipped: close them.
        seen[1:-1, 1:-1] |= (seen[:-2, 1:-1] & seen[2:, 1:-1]) | (seen[1:-1, :-2] & seen[1:-1, 2:])
        halves[name] = seen
    return halves


def side_things(art: Image.Image):
    """The things in a back picture: every pixel far from its row's usual color, outside a through band.

    The usual color is the row's median across the whole picture, so a sky that changes with height
    is background and a planet, a rocket or a star is a thing. Rows of a band that runs the whole
    width (`through_rows`) are never things: they are setting.
    """
    import numpy as np

    pixels = np.asarray(art.convert("RGB"), dtype=float)
    usual = np.median(pixels, axis=1)
    things = np.sqrt(((pixels - usual[:, None, :]) ** 2).sum(axis=2)) > HEEL_BUSY_DISTANCE
    through = through_rows(art)
    things[through] = False
    return things, through


def _groups(cells) -> list:
    """The connected groups of true cells in a small true/false picture, each as (rows, columns)."""
    import numpy as np

    left = cells.copy()
    found = []
    for r, c in zip(*np.nonzero(cells)):
        if not left[r, c]:
            continue
        stack, rows, cols = [(r, c)], [], []
        left[r, c] = False
        while stack:
            y, x = stack.pop()
            rows.append(y)
            cols.append(x)
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < left.shape[0] and 0 <= nx < left.shape[1] and left[ny, nx]:
                    left[ny, nx] = False
                    stack.append((ny, nx))
        found.append((np.array(rows), np.array(cols)))
    return found


def main_things(art: Image.Image, ppm: float):
    """The pixels of a back picture that belong to a thing at least SIDE_THING_MM long: planets, not small stars."""
    import numpy as np

    things, _through = side_things(art)
    height, width = things.shape
    cell = SIDE_CELL
    small = things[:height // cell * cell, :width // cell * cell].reshape(height // cell, cell, width // cell, cell).mean(axis=(1, 3)) > 0.34
    big = np.zeros_like(small)
    for rows, cols in _groups(small):
        if max(np.ptp(rows), np.ptp(cols)) + 1 >= SIDE_THING_MM * ppm / cell:
            big[rows, cols] = True
    out = np.zeros((height, width), dtype=bool)
    grown = np.repeat(np.repeat(big, cell, axis=0), cell, axis=1)
    out[:grown.shape[0], :grown.shape[1]] = grown
    return out


def lay_side_object(art: Image.Image, piece: Image.Image, seen: dict, ppm: float, quiet_px: int,
                    at: tuple[float, float] | None = None) -> tuple[Image.Image, dict]:
    """Lay one cut-out thing in front of a slip-on's back picture, whole inside what both halves show.

    The thing becomes part of the picture, so it bends with the sole and shows on both sides, mirrored,
    in front of everything painted there. Left to itself the build sizes it to SIDE_OBJECT_FILL of the
    band the shoe shows and looks for the spot that covers the fewest painted things (small stars aside), clear of the
    elastic and of the heel end; among equal spots it takes the most central, then the lowest. `at` is
    the customer's own place for its center, as shares across (from the toe end) and down the picture:
    it is used as given, and `side_faults` then says what the shoe does to it there.
    """
    import numpy as np

    both = np.logical_and.reduce(list(seen.values()))
    height, width = both.shape
    counts = both.sum(axis=0)
    middle = counts[round(width * 0.3):round(width * 0.7)]
    band = float(np.median(middle[middle > 0])) if (middle > 0).any() else 0.0
    if band <= 0:
        raise SystemExit("The back panel shows none of the side picture where a side object would go.")
    piece = piece.convert("RGBA")

    def sized(fill: float) -> tuple[int, int]:
        tall = band * fill
        wide = tall * piece.width / piece.height
        if wide > width * SIDE_OBJECT_MAX_WIDTH:
            wide, tall = width * SIDE_OBJECT_MAX_WIDTH, width * SIDE_OBJECT_MAX_WIDTH * piece.height / piece.width
        return max(2, round(wide)), max(2, round(tall))

    if at is not None:
        w, h = sized(SIDE_OBJECT_FILL)
        x = min(max(round(at[0] * width - w / 2), 0), width - w)
        y = min(max(round(at[1] * height - h / 2), 0), height - h)
        chosen = "customer"
    else:
        # Where its box may go: seen by both halves, a margin inside the top and bottom of what shows, clear of the
        # elastic at the toe end (the edge of what shows there) and out of the heel end.
        margin = max(1, round(SIDE_OBJECT_MARGIN_MM * ppm))
        allowed = both.copy()
        allowed[margin:] &= both[:-margin]
        allowed[:-margin] &= both[margin:]
        clear = round((SIDE_EDGE_CLEAR_MM + SIDE_OBJECT_MARGIN_MM) * ppm)
        first = np.where(both.any(axis=1), both.argmax(axis=1), width)
        allowed &= np.arange(width)[None, :] >= (first + clear)[:, None]
        allowed[:, max(0, width - quiet_px - margin):] = False
        things = main_things(art, ppm)       # small stars may sit behind it; a planet may not

        def sums(grid):
            table = np.zeros((height + 1, width + 1))
            table[1:, 1:] = grid.cumsum(axis=0).cumsum(axis=1)
            return table

        # Count a painted thing from a margin away, so the object does not sit against it.
        near = sums(things)
        top, left = np.clip(np.arange(height) - margin, 0, height), np.clip(np.arange(width) - margin, 0, width)
        bottom, right = np.clip(np.arange(height) + margin + 1, 0, height), np.clip(np.arange(width) + margin + 1, 0, width)
        things = (near[np.ix_(bottom, right)] - near[np.ix_(top, right)] - near[np.ix_(bottom, left)] + near[np.ix_(top, left)]) > 0
        room, busy = sums(allowed), sums(things)
        # The largest size with a clear spot wins; a smaller size is taken when it is the only way off a painted thing.
        found = None
        fill = SIDE_OBJECT_FILL
        while fill >= 0.35:
            w, h = sized(fill)
            ys, xs = np.arange(0, height - h + 1, 3), np.arange(0, width - w + 1, 3)
            if len(ys) and len(xs):
                box = lambda t: (t[np.ix_(ys + h, xs + w)] - t[np.ix_(ys, xs + w)] - t[np.ix_(ys + h, xs)] + t[np.ix_(ys, xs)])
                fits = box(room) >= w * h - 0.5
                if fits.any():
                    cost = np.where(fits, box(busy), np.inf)
                    good = cost <= cost.min() + 0.003 * w * h
                    cols = np.nonzero(good.any(axis=0))[0]
                    col = int(cols[np.abs(xs[cols] + w / 2 - width / 2).argmin()])   # the most central of the equal spots
                    row = int(np.nonzero(good[:, col])[0].max())                     # and the lowest there
                    covered = float(cost.min()) / (w * h)
                    if found is None or covered < found[0] - 0.01:
                        found = (covered, int(xs[col]), int(ys[row]), w, h)
                    if covered <= 0.01:
                        break
            fill *= 0.9
        if found is None:
            raise SystemExit("There is no room for the side object inside what the shoe shows of the side picture. "
                             "Give its place yourself with --side-object-at, or ask for a smaller thing.")
        _covered, x, y, w, h = found
        chosen = "build"
    laid = art.convert("RGBA")
    small = piece.resize((w, h), Image.Resampling.LANCZOS)
    laid.alpha_composite(small, (x, y))
    ink = np.asarray(small.getchannel("A")) > 128
    shows = min(float(mask[y:y + h, x:x + w][ink].mean()) for mask in seen.values()) if ink.any() else 0.0
    spot = {"across": round((x + w / 2) / width, 3), "down": round((y + h / 2) / height, 3),
            "width_mm": round(w / ppm, 1), "height_mm": round(h / ppm, 1), "placed_by": chosen, "shows": round(shows, 3)}
    return laid.convert("RGB"), spot


def side_faults(art: Image.Image, seen: dict, ppm: float, quiet_px: int) -> list[str]:
    """What the shoe will do to a slip-on's back picture, read before any photo is asked for.

    Three faults, each one seen in Sloths Adventures' photos and none of them measured at the time:
    a thing cut by the collar (the rocket's nose), a thing under the elastic or the front seam (the
    ringed planet), and an empty band above the sole. `seen` is `side_seen`'s answer. Things in the
    heel end are left to the heel check.
    """
    import numpy as np

    things, through = side_things(art)
    height, width = things.shape
    faults: list[str] = []

    # Things that show in part. Found at a third of the size, which also joins a thing to its own outline.
    cell = SIDE_CELL
    small = things[:height // cell * cell, :width // cell * cell].reshape(height // cell, cell, width // cell, cell).mean(axis=(1, 3)) > 0.34
    long_cells = SIDE_THING_MM * ppm / cell
    low, high = SIDE_PART_SHOWS
    for rows, cols in _groups(small):
        if max(np.ptp(rows), np.ptp(cols)) + 1 < long_cells:
            continue
        if cols.mean() * cell > width - quiet_px:
            continue
        across, down = (cols.mean() + 0.5) * cell / width, (rows.mean() + 0.5) * cell / height
        worst = None
        gap_mm = None
        for name, mask in seen.items():
            shows = mask[np.minimum(rows * cell + 1, height - 1), np.minimum(cols * cell + 1, width - 1)]
            share = float(shows.mean())
            if low < share < high and (worst is None or share < worst[0]):
                column_seen = mask[:, np.minimum(cols * cell + 1, width - 1)]
                any_seen = column_seen.any(axis=0)
                first = np.where(any_seen, column_seen.argmax(axis=0), height)
                last = np.where(any_seen, height - 1 - column_seen[::-1].argmax(axis=0), -1)
                y = rows * cell + 1
                hidden = ~shows
                above, below = int((hidden & any_seen & (y < first)).sum()), int((hidden & any_seen & (y > last)).sum())
                beyond = int((hidden & ~any_seen).sum())
                if above >= max(below, beyond):
                    cause = "the elastic and the front seam" if across < 0.3 else "the collar"
                elif below >= beyond:
                    cause = "the sole"
                else:
                    cause = "the front seam" if across < 0.5 else "the heel"
                worst = (share, cause)
            elif share >= high:
                # Whole inside the safe area, but how near its toe-end edge, where the elastic starts?
                for r in np.unique(rows):
                    xs = np.nonzero(mask[min(r * cell + 1, height - 1)])[0]
                    if len(xs):
                        gap = (int(cols[rows == r].min()) * cell - int(xs.min())) / ppm
                        gap_mm = gap if gap_mm is None else min(gap_mm, gap)
        if worst is None and gap_mm is not None and gap_mm < SIDE_EDGE_CLEAR_MM:
            faults.append(f"A thing about {across * 100:.0f}% across the side picture (from its toe end) and {down * 100:.0f}% "
                          f"down shows whole on the print file but sits {max(gap_mm, 0):.0f} mm from the elastic: Printful's "
                          f"photos have shown the elastic clip things this close. Move it at least "
                          f"{SIDE_EDGE_CLEAR_MM - max(gap_mm, 0):.0f} mm toward the heel.")
        if worst is not None:
            faults.append(f"A thing about {across * 100:.0f}% across the side picture (from its toe end) and {down * 100:.0f}% "
                          f"down shows only {worst[0] * 100:.0f}% of itself: the rest is under {worst[1]}. Move it inside what "
                          "the shoe shows, or make it small enough to fit.")

    # An empty band above the sole: the lowest strip the shoe shows, away from both ends.
    strip = max(1, round(SIDE_FLOOR_MM * ppm))
    filled = things | through[:, None]
    shares = []
    for mask in seen.values():
        total = hits = 0
        for x in range(round(width * 0.1), max(round(width * 0.1) + 1, width - quiet_px)):
            ys = np.nonzero(mask[:, x])[0]
            if not len(ys):
                continue
            top = max(int(ys.min()), int(ys.max()) - strip + 1)
            total += int(ys.max()) - top + 1
            hits += int(filled[top:int(ys.max()) + 1, x].sum())
        if total:
            shares.append(hits / total)
    if shares and min(shares) < SIDE_FLOOR_SHARE:
        faults.append(f"The {SIDE_FLOOR_MM:g} mm of the side just above the sole is nearly empty ({min(shares) * 100:.0f}% of it "
                      "holds anything): a plain band will show along the sole on both sides. Ask for the picture again, full "
                      "of things right down to its bottom edge.")
    return faults


TOE_MIDDLE = 0.40            # the middle of the toe's width, where the subject goes: a thing behind it is not reported


def toe_faults(art: Image.Image, piece, safe, ppm: float) -> list[str]:
    """What the shoe will do to a slip-on's toe background: a thing cut by the toe's edge.

    `art` is the toe picture as laid on the piece (turned, fitted to the piece's box); `piece` and `safe` are
    true/false pictures of the printed piece and its safe area at the same size. A thing is a joined shape far
    from its row's usual color and at least SIDE_THING_MM long, as on the sides. It is reported when part of it
    lies inside the safe area and part outside: the side seams, the sole and the opening cut it there. Nothing
    measured the toe before, and on three harbor shoes and both sloth shoes a boat, a lighthouse, a ringed planet
    and a galaxy on the toe's side seams went to photos cut. A thing behind where the subject goes (the middle
    TOE_MIDDLE of the width) is left alone: the subject covers it, and a moon behind a head may run under the opening.

    This is a note for whoever looks at the build sheet, not a gate. On the first three toes made from the
    open-ground-and-sky prompt it reported flat cartoon clouds and wave lines on two, which nobody would see as
    cut, so it cannot tell a cloud from a boat. Thin shapes (wave lines, under HEEL_THING_MM on their short side)
    are left out.
    """
    import numpy as np

    pixels = np.asarray(art.convert("RGB"), dtype=float)
    piece, safe = np.asarray(piece, dtype=bool), np.asarray(safe, dtype=bool)
    height, width = piece.shape
    usual = np.zeros((height, 3))
    for y in range(height):                                  # each row's usual color, on the printed piece alone
        row = pixels[y][piece[y]]
        usual[y] = np.median(row, axis=0) if len(row) else 0
    things = (np.sqrt(((pixels - usual[:, None, :]) ** 2).sum(axis=2)) > HEEL_BUSY_DISTANCE) & piece
    cell = SIDE_CELL
    tall, wide = height // cell, width // cell
    small = things[:tall * cell, :wide * cell].reshape(tall, cell, wide, cell).mean(axis=(1, 3)) > 0.34
    low, high = SIDE_PART_SHOWS
    faults: list[str] = []
    for rows, cols in _groups(small):
        if max(np.ptp(rows), np.ptp(cols)) + 1 < SIDE_THING_MM * ppm / cell:
            continue
        if min(np.ptp(rows), np.ptp(cols)) + 1 < HEEL_THING_MM * ppm / cell:
            continue
        across, down = (cols.mean() + 0.5) * cell / width, (rows.mean() + 0.5) * cell / height
        if abs(across - 0.5) < TOE_MIDDLE / 2:
            continue
        share = float(safe[np.minimum(rows * cell + 1, height - 1), np.minimum(cols * cell + 1, width - 1)].mean())
        if low < share < high:
            # The print file's toe is turned, so its left is the wearer's... say the place on the print file only.
            faults.append(f"A shape in the toe background, about {across * 100:.0f}% across and {down * 100:.0f}% down the toe "
                          f"piece on the print file, is cut by the toe's edge: only {share * 100:.0f}% of it is inside what "
                          "the toe shows. A cloud or a wave there is fine; a boat, a building or a planet is not: look at the "
                          "build sheet, and if it is a thing, ask for the toe background again (run_design.py --redo toe-backdrop).")
    return faults


def cut_by_collar_or_sole(faults: list[str]) -> bool:
    """Whether side_faults reported a thing shown in part because the collar or the sole takes the rest."""
    return any("shows only" in line and ("under the collar" in line or "under the sole" in line) for line in faults)


def smaller_side(art: Image.Image, scale: float, lower: float) -> Image.Image:
    """A back picture made smaller and set lower, at its own size, so its things fall inside what the shoe shows.

    The model paints side things too high and too big whatever heights the prompt gives. The picture is scaled to
    `scale` and keeps its heel (right) edge; its bottom edge goes `lower` of the height below the frame, where the
    sole hides it anyway. The strip left open along the top takes the picture's own sky, mirrored upward, and the
    strip at the toe end takes the picture's own mirror image. This is what was done by hand on Sloths Rocket
    Adventure (90% size, 5% lower).
    """
    art = art.convert("RGB")
    width, height = art.size
    w, h = max(2, round(width * scale)), max(2, round(height * scale))
    left, top = width - w, height - h + round(height * lower)
    out = Image.new("RGB", (width, height), _row_color(art, True))
    out.paste(art.resize((w, h), Image.Resampling.LANCZOS), (left, top))
    done = top                      # rows from here down are painted
    while done > 0:                 # the top: the sky just below it, mirrored upward (again, if the gap is taller)
        rows = min(done, height - done)
        out.paste(ImageOps.flip(out.crop((left, done, width, done + rows))), (left, done - rows))
        done -= rows
    done = left
    while done > 0:                 # the toe end: the picture's own mirror image
        cols = min(done, width - done)
        out.paste(ImageOps.mirror(out.crop((done, 0, done + cols, height))), (done - cols, 0))
        done -= cols
    return out


def side_picture(art: Image.Image, size: tuple[int, int], shows: dict, ppm: float, quiet_px: int,
                 thing: Image.Image | None = None, at: tuple[float, float] | None = None) -> dict:
    """A back picture as the build lays it, and what the shoe will do to it.

    Fitted to its size on the panel, its heel end faded when a thing sits there, the side object laid in front
    when there is one, then read by `side_faults`.
    """
    fitted = ImageOps.fit(art, size, Image.Resampling.LANCZOS, centering=(0.5, 1.0))
    seen = None
    for mask in shows.values():
        seen = mask if seen is None else seen | mask
    busy = heel_busy(fitted, quiet_px, seen)
    if busy > HEEL_BUSY_SHARE:
        fitted = quiet_heel(fitted, quiet_px, seen)
    spot = None
    if thing is not None:
        fitted, spot = lay_side_object(fitted, thing, shows, ppm, quiet_px, at)
    return {"fitted": fitted, "busy": busy, "spot": spot, "faults": side_faults(fitted, shows, ppm, quiet_px)}


def refit_side(art: Image.Image, first: dict, lay) -> tuple[Image.Image, dict, tuple[float, float]] | None:
    """Try a back picture smaller and lower until nothing in it is cut: (picture, its reading, (size, lower)), or None.

    `first` is `side_picture`'s reading of the picture as it came, and `lay` reads a candidate the same way. A
    candidate is kept when no thing shows in part and none sits against the elastic, when it has no empty band
    above the sole that the picture did not already have, and when it puts nothing new in the heel end.
    """
    had_band = any("nearly empty" in line for line in first["faults"])
    for scale, lower in SIDE_REFITS:
        candidate = smaller_side(art, scale, lower)
        read = lay(candidate)
        left = [line for line in read["faults"] if not ("nearly empty" in line and had_band)]
        if not left and (read["busy"] <= HEEL_BUSY_SHARE or first["busy"] > HEEL_BUSY_SHARE):
            return candidate, read, (scale, lower)
    return None


def next_raw(root: Path, slug: str, name: str) -> Path:
    """The next unused assets/raw file for this name: name.png, then name-02.png, name-03.png, ..."""
    return gen_image._next_file(design_dir(root, slug) / "assets" / "raw", name)


LOST_TOP_WARN = 0.05      # warn when the piece crops more than this share of a picture's top
BRIGHT_SHARE = 0.004      # a bright feature this large (share of the lost band) counts as art that was lost


def lost_top_warnings(art: Image.Image, size: tuple[int, int], piece: str) -> list[str]:
    """What fitting a picture to the visible part of a piece throws away at the top.

    The picture is scaled to cover the visible part and the surplus is cut from the top (the bottom
    is kept, since it sits at the foxing line). Anything bright in that strip, such as a moon, a sun
    or a lit window, is lost with it.
    """
    import numpy as np

    scale = max(size[0] / art.width, size[1] / art.height)
    scaled_h = art.height * scale
    lost = 1 - size[1] / scaled_h
    if lost <= LOST_TOP_WARN:
        return []
    notes = [f"The {piece} picture was cropped {lost * 100:.0f}% at the top to fit the visible part of the piece. "
             "Ask for it at the visible shape (see visible_aspect) so nothing is cut."]
    gray = np.asarray(art.convert("L").resize((200, max(1, round(200 * art.height / art.width)))), dtype=float)
    band = gray[:max(1, round(gray.shape[0] * lost))]
    bright = np.percentile(gray, 90)
    if (band >= max(bright, 120)).mean() >= BRIGHT_SHARE:
        notes.append(f"The cropped top strip of the {piece} picture holds a bright feature (a moon, sun or light). "
                     "It is partly or wholly cut off. Look at the build sheet before photos.")
    return notes


FRAME_MIN_SHARE = 0.015   # a plain margin at least this share of the picture on every side is a frame
FRAME_FLAT = 6            # how far a margin line's pixels may sit from its usual color, on average
FRAME_SAME = 14           # and how far the four margins' colors may be from each other


def trim_frame(art: Image.Image) -> tuple[Image.Image, tuple[int, int, int, int] | None]:
    """A background that came back as a picture inside a plain frame, without the frame.

    The model sometimes returns the painting on a sheet of paper, with one plain margin all the way round
    (Fox Orchard's second inside picture, 2026-11-23: a cream margin 56 to 62 px wide). Fitted as it came, the
    margin printed as a cream strip above the sole and a pale heel end. Only a margin on all four sides, in one
    color, is cut: a calm dark edge or a plain sky along one side is part of the picture.
    Returns the picture and the margins cut (left, top, right, bottom), or None when there was no frame.
    """
    import numpy as np

    pixels = np.asarray(art.convert("RGB")).astype(int)

    def margin(lines) -> tuple[int, tuple[float, ...]]:
        count = 0
        for line in lines:
            if float(np.abs(line - np.median(line, axis=0)).max(axis=1).mean()) >= FRAME_FLAT:
                break
            count += 1
        return count, tuple(np.median(lines[0], axis=0))

    sideways = pixels.transpose(1, 0, 2)
    (top, c1), (bottom, c2) = margin(pixels), margin(pixels[::-1])
    (left, c3), (right, c4) = margin(sideways), margin(sideways[::-1])
    height, width = pixels.shape[:2]
    colors = np.array([c1, c2, c3, c4])
    if (min(top, bottom) < FRAME_MIN_SHARE * height or min(left, right) < FRAME_MIN_SHARE * width
            or top + bottom >= height or left + right >= width
            or float(np.abs(colors - colors.mean(axis=0)).max()) > FRAME_SAME):
        return art, None
    return art.crop((left, top, width - right, height - bottom)), (left, top, right, bottom)


# ---------------------------------------------------------------- build

def build_slip_on(root: Path, slug: str, iteration: str, mirror: str = "no", side_text: str | None = None,
                  subject_on: str | None = None, side_object_at: tuple[float, float] | None = None) -> dict:
    """A slip-on's first iteration: toe picture, bent back picture, matched seams, subject, words and logo."""
    import numpy as np

    subject_on = subject_on or "toe"
    if subject_on not in ("toe", "outside"):
        raise SystemExit("On a slip-on the subject goes on the toe or on the outside (the outside half of the back panel).")
    product_id = product_id_of(root, slug)
    print_px, dpi = catalog_print(root, slug, "right_quarter")
    ppm = print_px / print_mm(print_px, dpi)
    record = panel_paint._record(root, slug)
    raw = {key: newest_raw(root, slug, name) for key, name in SLIP_ON_BACKDROPS.items()}
    missing = [SLIP_ON_BACKDROPS[key] for key, path in raw.items() if path is None]
    if missing:
        raise SystemExit(f"Missing pictures in assets/raw: {', '.join(missing)}. Run the panels stage first.")
    folder = iteration_dir(root, slug, iteration)
    if any(folder.glob("*_transforms.json")):
        raise SystemExit(f"{iteration} already has scenes. Pick a new iteration.")
    masks = print_masks("R", print_px, product_id)
    safe = safe_masks("R", print_px, product_id)
    report: dict = {"iteration": iteration, "layers": {}, "warnings": [], "subject_on": subject_on}

    # The toe panel reads from the front of the shoe, so its picture is turned.
    turn = int(profiles.logo_spots(product_id)["toe"]["turn"])
    toe_box = panel_paint._box(record, "toe")
    with Image.open(raw["toe"]) as source:
        art = source.convert("RGBA")
    if turn:
        art = art.rotate(turn, expand=True, resample=Image.Resampling.BICUBIC)
    toe_art = ImageOps.fit(art, (toe_box[2] - toe_box[0], toe_box[3] - toe_box[1]), Image.Resampling.LANCZOS)

    # The back panel: one side's picture, stood on a strip the sole hides, bent to the sole, mirrored at the heel.
    view = back_view(root, slug)
    with Image.open(raw["back"]) as source:
        art = source.convert("RGB")
    if mirror == "yes":
        art = ImageOps.mirror(art)
    report["back_mirrored"] = mirror == "yes"
    size = (max(1, round(view["width_px"])), max(1, round(view["height_px"])))
    report["warnings"] += lost_top_warnings(art, size, "back")
    quiet_px = round(HEEL_QUIET_MM * ppm)
    # What the shoe will do to the picture: a thing cut by the collar, the elastic or the sole, an empty band.
    back_safe_box = np.asarray(safe["back"].crop(view["box"]).convert("L")) >= 128
    shows = side_seen(view, back_safe_box, size)
    # One thing laid in front of the side picture (a rocket in front of the clouds): part of the picture from here on.
    object_file = newest_raw(root, slug, SIDE_OBJECT)
    thing = None
    if object_file is not None:
        with Image.open(object_file) as picture:
            crop = picture.convert("RGBA")
        thing = cut(crop, key_color(crop), 60, 1.0)
        bbox = thing.getchannel("A").getbbox()
        if bbox is None:
            raise SystemExit("Nothing was left after cutting the side object. Check the picture's plain background.")
        thing = thing.crop(bbox)
        if mirror == "yes" and side_object_at is not None:
            side_object_at = (1 - side_object_at[0], side_object_at[1])     # their place is given on the unflipped picture
    lay = lambda picture: side_picture(picture, size, shows, ppm, quiet_px, thing, side_object_at)  # noqa: E731
    read = lay(art)
    # A thing cut by the collar or the sole: the model paints side things too high and too big, whatever the prompt
    # says. Try the picture smaller and lower, and keep the first try that leaves nothing cut, as a new picture.
    if cut_by_collar_or_sole(read["faults"]):
        found = refit_side(art, read, lay)
        if found is None:
            report["warnings"].append(
                "A thing in the side picture is cut by the collar or the sole, and no smaller, lower fit of the picture "
                f"(down to {min(s for s, _ in SIDE_REFITS) * 100:.0f}% size) cleared it. The picture is used as it came: "
                "see side_faults, and ask for it again.")
        else:
            art, read, (scale, lower) = found
            saved = next_raw(root, slug, SLIP_ON_BACKDROPS["back"])
            (ImageOps.mirror(art) if mirror == "yes" else art).save(saved, "PNG")
            report["side_refit"] = {"file": saved.name, "from": raw["back"].name, "size": scale, "lower": lower}
            report["warnings"].append(
                f"The side picture ({raw['back'].name}) had a thing cut by the collar or the sole. It was made smaller "
                f"({scale * 100:.0f}% size) and set {lower * 100:.0f}% lower, which leaves nothing cut, and saved as "
                f"{saved.name}; the picture as it came is untouched. Tell the customer the things on the sides are a "
                "little smaller than painted.")
    fitted, busy, spot = read["fitted"], read["busy"], read["spot"]
    # The heel end meets its own mirror image: a thing there shows twice, side by side, at the heel.
    report["heel_busy_share"] = round(busy, 3)
    if busy > HEEL_BUSY_SHARE:
        report["warnings"].append(
            f"Something sits in the heel-most {HEEL_QUIET_MM:g} mm of the back picture, where it would meet its own mirror "
            "image and show as twins at the heel. That thing was faded into the background, so it or part of it is "
            "gone; the cloud bank, streaks that run through and small stars there were left as painted. "
            "Look at the heel on the build sheet; for a clean result, ask for the picture again with a "
            f"background-only heel end, or lay one whole thing across the heel with a {HEEL_PIECE} picture.")
    if spot is not None:
        report["layers"]["side_object"] = spot
    report["side_faults"] = list(read["faults"])
    # The toe background is read the same way, as a note: it cannot tell a cloud from a boat, so it holds nothing back.
    report["toe_notes"] = toe_faults(toe_art, np.asarray(masks["toe"].crop(toe_box).convert("L")) >= 128,
                                     np.asarray(safe["toe"].crop(toe_box).convert("L")) >= 128, ppm)
    report["warnings"] += report["toe_notes"]
    if spot is not None and spot["shows"] < 0.97:
        # side_faults leaves a wholly hidden thing alone; a thing the customer asked to have in front is another matter.
        report["side_faults"].append(
            f"The side object shows only {spot['shows'] * 100:.0f}% of itself at {spot['across'] * 100:.0f}% across and "
            f"{spot['down'] * 100:.0f}% down the side picture. Give it another place with --side-object-at, or leave the "
            "place out and the build finds one.")
    pad = round(view["pad_px"])
    stood = Image.new("RGB", (size[0], size[1] + pad), _row_color(fitted, False))
    stood.paste(fitted, (0, 0))
    back_art = panel_paint.bend_art(stood, view).convert("RGBA")
    band = max(4, round(HEEL_BAND_MM * ppm))
    seam = panel_paint.seam_color(toe_art, masks["toe"].crop(toe_box), max(4, round(6 * ppm)))
    back_art = panel_paint.blend_ends(back_art, seam, band)
    report.update(sole_angle_degrees=round(view["degrees"], 2), seam_color="#%02X%02X%02X" % seam,
                  sole_covers_mm=round(view["hidden_px"] / ppm, 1))

    layers: list[dict] = []
    for piece, art, box in (("toe", toe_art, toe_box), ("back", back_art, view["box"])):
        file = _save_asset(root, slug, f"{piece}-{iteration}", art)
        layers.append(panel_paint.layer_for(f"{piece}-{iteration}", file, box, ppm))

    # The outside half of the back panel, clear of its end seam: where a subject or words on the side may go.
    side = outside_half(root, slug)
    notch_x = int(view["notch"][0])
    back_safe = np.asarray(safe["back"].convert("L")) >= 128
    half = np.zeros_like(back_safe)
    clear = round(SEAM_CLEAR_MM * ppm)
    heel = round(HEEL_CLEAR_MM * ppm)
    if side == "right":
        half[:, notch_x + heel:view["box"][2] - clear] = True
    else:
        half[:, view["box"][0] + clear:notch_x - heel] = True
    zone = Image.fromarray(((back_safe & half) * 255).astype("uint8"))
    lean = view["degrees"] if side == "right" else -view["degrees"]   # as bend turns that half of the picture

    figure_file = newest_raw(root, slug, FIGURE)
    if figure_file is not None:
        with Image.open(figure_file) as picture:
            crop = picture.convert("RGBA")
        art = cut(crop, key_color(crop), 60, 1.0)
        bbox = art.getchannel("A").getbbox()
        if bbox is None:
            raise SystemExit("Nothing was left after cutting the figure. Check the picture's plain background.")
        art = art.crop(bbox)
        file = _save_asset(root, slug, f"figure-{iteration}", art)
        if subject_on == "toe":
            spot = place_on_piece(art, safe["toe"], ppm, turn, TOE_SUBJECT_FILL)
            rotation = turn
        else:
            # Place the figure as it will stand, leaning with the sole, then give the layer its upright box
            # about the same centre.
            leaning = art.rotate(lean, expand=True, resample=Image.Resampling.BICUBIC)
            found = place_on_piece(leaning, zone, ppm, 0, HALF_SUBJECT_FILL)
            # The search works at a sixth of print size and the safe band here is narrow, so pull the figure in a little.
            width = 0.94 * found["width"] * art.width / leaning.width
            height = 0.94 * found["height"] * art.height / leaning.height
            spot = {"x": round(found["x"] + (found["width"] - width) / 2, 3),
                    "y": round(found["y"] + (found["height"] - height) / 2, 3),
                    "width": round(width, 3), "height": round(height, 3)}
            rotation = round(lean, 2)
        spot = {key: float(value) for key, value in spot.items()}
        layers.append({"name": f"figure-{iteration}", "kind": "image", "file": file, **spot, "scale": 1,
                       "rotation": rotation, "flip": False, "visible": True, "locked": False})
        report["layers"]["figure"] = {**spot, "on": subject_on}

    # A heel centerpiece: one whole thing laid once across the heel line. A slip-on's back panel is one piece with
    # no seam there, so it prints whole, and the mirrored halves meet behind it.
    piece_file = newest_raw(root, slug, HEEL_PIECE)
    if piece_file is not None:
        with Image.open(piece_file) as picture:
            crop = picture.convert("RGBA")
        art = cut(crop, key_color(crop), 60, 1.0)
        bbox = art.getchannel("A").getbbox()
        if bbox is None:
            raise SystemExit("Nothing was left after cutting the heel centerpiece. Check the picture's plain background.")
        art = art.crop(bbox)
        reach = round(HEEL_QUIET_MM * ppm)
        columns = back_safe[:, max(0, notch_x - reach):notch_x + reach]
        rows = np.where(columns.all(axis=1))[0]           # the rows the shoe shows all the way across the heel
        if not len(rows):
            raise SystemExit("The back panel has no safe area across the heel line for a centerpiece.")
        top_mm, bottom_mm = rows.min() / ppm, (rows.max() + 1) / ppm
        height = (bottom_mm - top_mm) * HEEL_PIECE_FILL
        width = height * art.width / art.height
        if width > HEEL_PIECE_MAX_MM:
            width, height = HEEL_PIECE_MAX_MM, HEEL_PIECE_MAX_MM * art.height / art.width
        spot = {"x": round(notch_x / ppm - width / 2, 3), "y": round((top_mm + bottom_mm) / 2 - height / 2, 3),
                "width": round(width, 3), "height": round(height, 3)}
        file = _save_asset(root, slug, f"heel-{iteration}", art)
        layers.append({"name": f"heel-{iteration}", "kind": "image", "file": file, **spot, "scale": 1, "rotation": 0,
                       "flip": False, "visible": True, "locked": False, "supporting": True})
        report["layers"]["heel"] = spot

    scene = board.blank_scene(root, slug, "R")
    scene["layers"] = layers + scene["layers"]

    if side_text:
        box = zone.getbbox()
        if box is None:
            raise SystemExit("The outside half of the back panel has no safe area for words.")
        under = ImageStat.Stat(back_art.convert("L"), zone.crop(view["box"])).mean[0]
        fill, stroke = ("#FFFFFF", "#000000") if under < 150 else ("#000000", "#FFFFFF")
        # How far the sole covers the panel under the words, measured straight up the file as the letters stand:
        # from the piece's bottom edge to the safe area's bottom, at the deepest of the columns they run along.
        piece_px = np.asarray(masks["back"].convert("L")) >= 128
        zone_px = np.asarray(zone) >= 128
        columns = np.where(zone_px.any(axis=0))[0]
        rows = np.arange(print_px)[:, None]
        gaps = (np.where(piece_px[:, columns], rows, -1).max(axis=0)
                - np.where(zone_px[:, columns], rows, -1).max(axis=0))
        covered_mm = float(np.percentile(gaps, 95)) / ppm
        words = {"name": "lettering", "kind": "text", "text": side_text.strip(), "x": round(box[0] / ppm, 3), "y": 0,
                 "width": round((box[2] - box[0]) / ppm, 3), "fill": fill, "stroke": stroke, "stroke_mm": 0.4,
                 "size_mm": SIDE_LETTER_MM, "offset_mm": round(covered_mm + SIDE_LETTER_CLEAR_MM, 1), "scale": 1,
                 "rotation": 0, "flip": False, "visible": True, "locked": False}
        guides = [index for index, item in enumerate(scene["layers"]) if item["name"].startswith("guide-")]
        scene["layers"].insert(guides[0] if guides else len(scene["layers"]), words)
        while not scene_mod.lettering_fit(scene, "lettering")["fits"] and words["size_mm"] > SIDE_LETTER_MIN_MM:
            words["size_mm"] = round(max(SIDE_LETTER_MIN_MM, words["size_mm"] * 0.92), 2)
        fit = scene_mod.lettering_fit(scene, "lettering")
        report["side_text"] = {"text": words["text"], "size_mm": words["size_mm"], "fill": fill, **fit}
        if not fit["fits"]:
            report["warnings"].append(
                f"The words need {fit['needs_mm']} mm and the outside half has {fit['room_mm']} mm, even at "
                f"{SIDE_LETTER_MIN_MM:g} mm letters. The last letters are not drawn. Ask the customer for shorter words.")

    logo = intake.logo_file(root, slug)
    if logo is not None:
        figure_on = subject_on if figure_file is not None else None
        spot_name = "outside" if figure_on != "outside" and not side_text else ("toe" if figure_on != "toe" else None)
        if spot_name is None:
            report["warnings"].append("The logo was not placed: the figure is on the toe and the words are on the outside. "
                                      "Place it on the board, or ask the customer which of the two it should replace.")
        else:
            try:
                board.add_logo({"scene": scene}, spot_name, board.logo_zone(root, slug, "R", spot_name, print_px),
                               logo.resolve().relative_to(root.resolve()).as_posix())
                report["logo_on"] = spot_name
            except SystemExit as problem:
                report["warnings"].append(f"The logo was not placed on the {spot_name}: {problem}")

    scene_mod.export_scene(root, slug, iteration, scene)
    report["files"] = sorted(p.name for p in folder.glob("*_transforms.json"))
    (design_dir(root, slug) / "current-iteration.txt").write_text(iteration, encoding="utf-8")  # as Save iteration does
    import contact_sheet

    report["sheet"] = contact_sheet.build_sheet(root, slug, iteration).resolve().relative_to(root.resolve()).as_posix()
    return report


def build(root: Path, slug: str, iteration: str, mirror: str = "no", tongue_text: str | None = None,
          subject_on: str | None = None, heel_band_mm: float | None = None, side_text: str | None = None,
          side_object_at: tuple[float, float] | None = None) -> dict:
    intake.refuse_build(root, slug)     # the same gate as run_design.py, so a build by hand cannot go around it
    if is_slip_on(root, slug):
        return build_slip_on(root, slug, iteration, mirror, side_text, subject_on, side_object_at)
    if side_object_at is not None or newest_raw(root, slug, SIDE_OBJECT) is not None:
        raise SystemExit("A side object is for a slip-on. On a lace-up, place the thing as a layer on the board.")
    spec = ground_spec(root, slug)
    if spec is not None:
        return build_ground(root, slug, iteration, spec, tongue_text)
    subject_on = subject_on or "outside"
    if subject_on not in ("outside", "vamp"):
        raise SystemExit("On a lace-up the subject goes on the outside or on the vamp (the front of a low-top).")
    product_id = product_id_of(root, slug)
    parts = profiles.part_names(product_id)
    quarters, tongue = profiles.main_part(product_id), next(name for name in parts if name != profiles.main_part(product_id))
    print_px, dpi = catalog_print(root, slug, "right_quarter")
    ppm = print_px / print_mm(print_px, dpi)
    record = panel_paint._record(root, slug)
    names = backdrop_names(root, slug)
    raw = {key: newest_raw(root, slug, name) for key, name in names.items()}
    missing = [names[key] for key, path in raw.items() if path is None]
    if missing:
        raise SystemExit(f"Missing pictures in assets/raw: {', '.join(missing)}. Run the panels stage first.")
    folder = iteration_dir(root, slug, iteration)
    if any(folder.glob("*_transforms.json")):
        raise SystemExit(f"{iteration} already has scenes. Pick a new iteration.")

    masks_q = print_masks("R", print_px, product_id, quarters)
    safe_q = safe_masks("R", print_px, product_id, quarters)
    report: dict = {"iteration": iteration, "layers": {}}

    # Fit each quarter piece to its box, with the outside mirrored when its weight sits toward the toe.
    fitted: dict[str, Image.Image] = {}
    boxes: dict[str, tuple[int, int, int, int]] = {}
    flip_outside = mirror == "yes"
    report["outside_mirrored"] = flip_outside
    for piece in ("outside", "inside"):
        boxes[piece] = panel_paint._box(record, piece)
        with Image.open(raw[piece]) as source:
            art = source.convert("RGBA")
        art, framed = trim_frame(art)
        if framed:
            report.setdefault("warnings", []).append(
                f"The {piece} picture ({raw[piece].name}) came back inside a plain frame. The frame was cut off before "
                "fitting; look at that piece on the build sheet.")
        if piece == "outside" and flip_outside:
            art = ImageOps.mirror(art)
        region = visible_region(root, slug, piece)
        size = (boxes[piece][2] - boxes[piece][0], round(region["height"] * ppm))
        fitted[piece] = ImageOps.fit(art, size, Image.Resampling.LANCZOS, centering=(0.5, 1.0))
        report.setdefault("warnings", []).extend(lost_top_warnings(art, size, piece))

    # One shared color at the heel seam: outside's left end meets inside's right end.
    band = max(4, round(HEEL_BAND_MM * ppm))
    probe = max(4, round(6 * ppm))
    seen = {piece: (boxes[piece][0], boxes[piece][1], boxes[piece][2], boxes[piece][1] + fitted[piece].height)
            for piece in ("outside", "inside")}
    out_mask = masks_q["outside"].crop(seen["outside"])
    in_mask = masks_q["inside"].crop(seen["inside"])
    a = _edge_color(fitted["outside"], out_mask, "left", probe)
    b = _edge_color(fitted["inside"], in_mask, "right", probe)
    heel = tuple(round((p + q) / 2) for p, q in zip(a, b))
    outside_band = max(band, round((heel_band_mm or 0) * ppm))   # a wider fade when the outside's heel end holds figures
    # The fade follows each piece's own heel edge, row by row. A piece's heel end slants inside its box, so a fade
    # measured from the box's side left the printed edge only part-way to the shared color: fine for two pictures
    # alike at the heel, a hard line for a dark one beside a pale one (Fox Orchard, 2026-11-23).
    fitted["outside"] = blend_edge_follow(fitted["outside"], heel, outside_band, "left", out_mask)
    fitted["inside"] = blend_edge_follow(fitted["inside"], heel, outside_band, "right", in_mask)   # same width: a bright heel end on the inside needs the wide fade too
    report["heel_band_mm"] = round(outside_band / ppm, 1)
    report["heel_color"] = "#%02X%02X%02X" % heel

    # A low-top's quarters meet the vamp at their front ends, and the vamp carries the subject in its middle.
    # Bring both quarter ends and both vamp sides to one shared color, as the heel seam is.
    front_color = None
    if "vamp" in names:
        c = _edge_color(fitted["outside"], out_mask, "right", probe)
        d = _edge_color(fitted["inside"], in_mask, "left", probe)
        front_color = tuple(round((p + q) / 2) for p, q in zip(c, d))
        # Along each quarter's own front edge, row by row. The front edge is a long slant inside the piece's box, so a
        # fade measured from the box's side painted a flat block of the shared color at the box's end and left the
        # edge itself unfaded: a plain wedge beside the front seam in every low-top's photos (2026-11-23).
        fitted["outside"] = blend_edge_follow(fitted["outside"], front_color, band, "right", out_mask)
        fitted["inside"] = blend_edge_follow(fitted["inside"], front_color, band, "left", in_mask)
        report["front_color"] = "#%02X%02X%02X" % front_color

    # A high-top's laces bring each quarter's front end and the tongue together. Bring the inside's front end
    # (its left, under the laces) to the tongue picture's own average color, as the check measures it.
    if "vamp" not in names and "tongue" in raw and raw["tongue"] is not None:
        with Image.open(raw["tongue"]) as tpic:
            tm = tpic.convert("RGB").resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
        fitted["inside"] = blend_edge_follow(fitted["inside"], tuple(tm), max(band, round(30 * ppm)), "left", in_mask)
        report["inside_front_color"] = "#%02X%02X%02X" % tuple(tm)

    layers: list[dict] = []
    safe_boxes = {}
    for piece in ("outside", "inside"):
        x0, y0, x1, y1 = boxes[piece]
        sbox = safe_q[piece].getbbox()
        safe_boxes[piece] = tuple(v / ppm for v in sbox)
        piece_top, piece_bottom = y0 / ppm, y1 / ppm
        art = fitted[piece]
        height_mm = art.height / ppm
        top_mm = piece_top                       # the picture is the visible part: its bottom lands just below the safe area
        file = _save_asset(root, slug, f"{piece}-{iteration}", art)
        layer = panel_paint.layer_for(f"{piece}-{iteration}", file, boxes[piece], ppm)
        layer["y"] = round(top_mm, 3)
        layer["height"] = round(height_mm, 3)
        if top_mm + height_mm < piece_bottom:   # fill under the picture with its own bottom color
            layers.append(_rect(f"ground-{piece}", x0 / ppm, top_mm + height_mm - 0.5,
                                (x1 - x0) / ppm, piece_bottom - (top_mm + height_mm) + 1.5, _row_color(art, False)))
        if top_mm > piece_top:                  # and above it, were the picture to start too low
            layers.append(_rect(f"sky-{piece}", x0 / ppm, piece_top - 1, (x1 - x0) / ppm,
                                top_mm - piece_top + 1.5, _row_color(art, True)))
        layers.append(layer)
        report["layers"][piece] = {"y_mm": layer["y"], "safe_bottom_mm": round(safe_boxes[piece][3], 1)}

    subject_asset = None
    figure_file = newest_raw(root, slug, FIGURE)
    if figure_file is not None:
        with Image.open(figure_file) as picture:
            crop = picture.convert("RGBA")
        art = cut(crop, key_color(crop), 60, 1.0)
        bbox = art.getchannel("A").getbbox()
        if bbox is None:
            raise SystemExit("Nothing was left after cutting the figure. Check the picture's plain background.")
        art = art.crop(bbox)
        file = _save_asset(root, slug, f"figure-{iteration}", art)
        if subject_on == "outside":
            read = reading_subject(root, slug)
            if read:
                # The concept decides the subject's size. Height and the way down are exact; the way across is close,
                # since the safe area is a little narrower than the printed side the reading is measured on.
                region = visible_region(root, slug, "outside")
                left, _top, right, _bottom = safe_boxes["outside"]
                spot = place_on_piece(art, safe_q["outside"], ppm, 0, 0.98,
                                      max_height=read["h"] / 100 * region["height"],
                                      prefer=(left + (right - left) * read["x"] / 100, region["y"] + region["height"] * read["y"] / 100))
                spot = {key: float(value) for key, value in spot.items()}
                asked = read["h"] / 100 * region["height"]
                report["figure_from_reading"] = {"asked_height_mm": round(asked, 1), "placed_height_mm": spot["height"]}
                if spot["height"] < 0.9 * asked:
                    report.setdefault("warnings", []).append(
                        f"The main subject is {spot['height'] / asked:.0%} of its size in the concept: larger would leave the safe area. "
                        "Tell the customer, and say what would have to be covered to match the concept.")
            else:
                spot = place_figure(art, safe_q["outside"], safe_boxes["outside"], ppm)
            layers.append({"name": f"figure-{iteration}", "kind": "image", "file": file, **spot, "scale": 1,
                           "rotation": 0, "flip": False, "visible": True, "locked": False})
            report["layers"]["figure"] = spot
        else:
            subject_asset = (file, art)

    quarters_scene = board.blank_scene(root, slug, "R", quarters)
    quarters_scene["layers"] = layers + quarters_scene["layers"]

    # The second print file: fill each piece. A low-top turns its pictures 180 degrees, so they read from the front.
    turn = int(profiles.logo_spots(product_id, tongue)["tongue"]["turn"])
    safe_t = safe_masks("R", print_px, product_id, tongue)
    tongue_layers = []
    for piece in tongue_pieces(root, slug):
        box = panel_paint._box(record, piece)
        with Image.open(raw[piece]) as source:
            art = source.convert("RGBA")
        art, framed = trim_frame(art)
        if framed:
            report.setdefault("warnings", []).append(
                f"The {piece} picture ({raw[piece].name}) came back inside a plain frame. The frame was cut off before fitting.")
        if turn:
            art = art.rotate(turn, expand=True, resample=Image.Resampling.BICUBIC)
        art = ImageOps.fit(art, (box[2] - box[0], box[3] - box[1]), Image.Resampling.LANCZOS)
        if piece == "vamp" and front_color is not None:
            vamp_mask = print_masks("R", print_px, product_id, tongue)["vamp"].crop(box)
            art = blend_edge_follow(blend_edge_follow(art, front_color, band, "left", vamp_mask), front_color, band, "right", vamp_mask)
        file = _save_asset(root, slug, f"{piece}-{iteration}", art)
        tongue_layers.append(panel_paint.layer_for(f"{piece}-{iteration}", file, box, ppm))
    if subject_asset is not None:
        file, art = subject_asset
        spot = place_on_piece(art, safe_t["vamp"], ppm, turn)
        tongue_layers.append({"name": f"figure-{iteration}", "kind": "image", "file": file, **spot, "scale": 1,
                              "rotation": turn, "flip": False, "visible": True, "locked": False})
        report["layers"]["figure"] = {**spot, "on": "vamp"}
    tongue_scene = board.blank_scene(root, slug, "R", tongue)
    tongue_scene["layers"] = tongue_layers + tongue_scene["layers"]

    if tongue_text:
        from tongue_defaults import apply_tongue_text

        report["tongue_text"] = apply_tongue_text(root, slug, tongue_scene, tongue_text)
    scene_mod.export_scene(root, slug, iteration, quarters_scene)
    scene_mod.export_scene(root, slug, iteration, tongue_scene)
    report["files"] = sorted(p.name for p in folder.glob("*_transforms.json"))
    (design_dir(root, slug) / "current-iteration.txt").write_text(iteration, encoding="utf-8")  # as Save iteration does
    import contact_sheet

    report["sheet"] = contact_sheet.build_sheet(root, slug, iteration).resolve().relative_to(root.resolve()).as_posix()
    return report


def place_of(words: str | None) -> tuple[float, float] | None:
    """--side-object-at "0.56,0.64": the center of the side object, as shares across and down the side picture."""
    if not words:
        return None
    try:
        across, down = (float(part) for part in words.replace(" ", "").split(","))
    except ValueError:
        raise SystemExit('--side-object-at takes two shares, across (from the toe end) and down: "0.56,0.64".') from None
    if not (0 <= across <= 1 and 0 <= down <= 1):
        raise SystemExit("--side-object-at: each share is between 0 and 1.")
    return across, down


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("prompts", help="Stage the panel prompts for the customer's one approval.")
    one.add_argument("--slug", required=True)
    one.add_argument("--subject", help="The main subject to cut out and place, in words. Leave out for none.")
    one.add_argument("--concept", help="The chosen concept picture. The newest one in intake.json when left out.")
    one.add_argument("--side-object", help="Slip-on: one thing, in words, to lay in front of the side picture on both sides.")
    one.add_argument("--setting", help="Slip-on: the background in words, without the subject. Needed when there is a subject.")
    one.add_argument("--toe-only", help="Slip-on: a thing of the background that belongs on the front of the shoe and "
                     "nowhere else (a huge full moon). The toe prompt puts it behind the subject; the side prompt rules it out.")
    one.add_argument("--feature", help="High-top: a second key thing of the background (a hot-air balloon), placed on "
                     "the outside where the concept has it and kept off the inside and the tongue.")
    one.add_argument("--only", nargs="+", help="Ask again for these pictures alone (back-backdrop toe-backdrop figure-cutout).")
    one.add_argument("--note", help="With --only: one sentence added to those prompts, saying what was wrong last time.")
    one.add_argument("--colors", help="Slip-on: the background's colors in your own words, each with its thing. Needed "
                     "when there is a subject; with no subject the names sampled from the concept are used.")
    two = sub.add_parser("build", help="Fit, place and save the first iteration.")
    two.add_argument("--slug", required=True)
    two.add_argument("--iteration", default="it001")
    two.add_argument("--mirror", choices=("yes", "no"), default="no",
                     help="Flip the outside backdrop (lace-up) or the back picture (slip-on). Use yes when a lace-up's "
                     "main subject came out toward the toe end, or to put a slip-on picture's left edge on the heel.")
    two.add_argument("--subject-on", choices=("outside", "vamp", "toe"), default=None,
                     help="Where the main subject goes. Lace-up: outside (the default) or vamp, the front of a low-top. "
                     "Slip-on: toe (the default) or outside, the outside half of the back panel.")
    two.add_argument("--side-text", help="Slip-on: words along the sole on the outside of the shoe, spelled exactly.")
    two.add_argument("--side-object-at", help='Slip-on: where the side object\'s center goes, as shares across (from the toe '
                     'end) and down the side picture, "0.56,0.64". Left out, the build finds the clearest spot.')
    two.add_argument("--tongue-text", help="Wording for the top of the tongue, in place of the default logo. "
                     "Color, line breaks and size are chosen for you.")
    two.add_argument("--heel-band-mm", type=float, default=None,
                     help="Fade the outside's heel end into the heel color over this many mm (default 18). "
                     "Use about 45 when figures reach the heel end of the outside picture.")
    args = parser.parse_args(argv)
    root = repo_root()
    if args.command == "prompts":
        result = cmd_prompts(root, args.slug, args.subject, args.concept, side_object=args.side_object,
                             setting=args.setting, colors=args.colors, toe_only=args.toe_only, only=args.only, note=args.note,
                             feature=args.feature)
    else:
        result = build(root, args.slug, args.iteration, args.mirror, args.tongue_text, args.subject_on, args.heel_band_mm,
                       args.side_text, place_of(args.side_object_at))
        import measure_checks
        measured = measure_checks.measure(root, args.slug, args.iteration)
        result["measured_failed"] = measured["failed"]
        result["measured_note"] = ("measure_checks ran before any photo. Fix each failure now, or tell the customer, "
                                   "before asking to send to Printful.")
        if not is_slip_on(root, args.slug):
            result["measured_note"] += (" Also look at the inside piece: its centerpiece belongs toward the heel (right end), "
                                        "clear of the laces (left third) and the low vent eyelets.")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
