"""Measure the safe zones on a concept picture of a lace-up, so positions come from numbers and are not guessed.

A concept picture shows the whole shoe. The printed side runs from the heel edge to the toe cap and from the
top edge of the canvas to the sole. This script finds that area and measures:

- the heel band (the first 8% across) and the toe zone (the last 15% across), where nothing important goes;
- the "clear line", 15% of the height below the canvas's own top edge, which follows the collar's slope.
  A key subject sits below that line (the collar and the laces cover the rest).

It prints the numbers and writes <name>-overlay.json in the design's 01-concept/measure folder. Positions in a
prompt, and in prompt-review-<stage>.md, are percentages of this printed area: x across from the heel, y down from the top.

No picture is written for the agent. A picture the agent opens is shown to the customer, and a shoe under a grid
only confuses them, so the agent works from the numbers and the text map.

The numbers say where the shoe hides art. They do not say where each thing sits in a picture. For that,
--for-helper writes the grid picture as <name>-grid.png and prints a brief for a helper (a subagent): the helper
opens the picture, reads each element's position off the grid, and answers in text. The agent saves that answer
as <name>-reading.md beside the measurement and never opens the grid picture itself. Panels cannot be staged
until the chosen concept has a reading, and the build sizes the main subject from it.

--debug-picture writes the same picture as <name>-overlay.png, for someone working on this script.

python concept_overlay.py --slug S --image designs/S/01-concept/S_concept-03.png [--box L T R B]
python concept_overlay.py --slug S --guide womens-high-top      # the stored guide for that shoe: mens-|womens- high-top|low-top
python concept_overlay.py --slug S --image <concept or Printful outside photo> --for-helper   # grid picture and brief for a helper
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from printful_http import repo_root
from template_record import design_dir

HEEL_BAND = 8.0     # percent across, from the heel edge
TOE_ZONE = 15.0     # percent across, from the toe cap back
CLEAR_BELOW = 15.0  # percent of the height under the canvas's top edge
WORK_FOLDER = "measure"  # under 01-concept: the agent's working pictures, kept apart from what the customer sees


# Measuring guides, kept in guides/: one photo of each lace-up, with its box and edges stored in the .json beside it,
# so every shoe is measured the same way and nothing is typed by hand.
GUIDES = {
    "mens-high-top": "high-top-mens-blank-outside",
    "womens-high-top": "high-top-womens-blank-outside",
    "mens-low-top": "low-top-mens-outside",       # also stores the bottom edge: where the vamp covers the quarter
    "womens-low-top": "low-top-womens-outside",
}


def printed_mask(img: Image.Image) -> np.ndarray:
    """Pixels that are canvas art: dark or colourful. White sole, white laces and the grey backdrop are not."""
    rgb = np.asarray(img.convert("RGB")).astype(float)
    lum = rgb @ np.array([0.299, 0.587, 0.114])
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = (mx - mn) / np.maximum(mx, 1)
    mask = (lum < 95) | (sat > 0.35)
    m = Image.fromarray((mask * 255).astype("uint8"))
    m = m.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))  # drop specks
    return np.asarray(m) > 0


def _longest_run(counts: np.ndarray, floor: int) -> tuple[int, int]:
    """First and last index of the run of indices (gaps allowed up to 6) with counts at or over floor that holds the most pixels."""
    idx = np.where(counts >= floor)[0]
    if not len(idx):
        raise SystemExit("Could not find the printed area. Pass --box L T R B (pixels) around the canvas.")
    runs, start, prev = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - prev > 6:
            runs.append((start, prev))
            start = i
        prev = i
    runs.append((start, prev))
    best = max(runs, key=lambda run: int(counts[run[0]:run[1] + 1].sum()))
    return int(best[0]), int(best[1])


def find_box(mask: np.ndarray) -> tuple[int, int, int, int]:
    """The canvas: the biggest block of art. The sole's shadow below it and stray specks are separate runs and are dropped."""
    top, bottom = _longest_run(mask.sum(axis=1), 25)
    left, right = _longest_run(mask[top:bottom + 1].sum(axis=0), 60)
    return left, top, right, bottom


def top_profile(mask: np.ndarray, box: tuple[int, int, int, int]) -> list[float]:
    """For x = 0..100 percent across, the canvas's top edge as a percent of the height below the box's top."""
    l, t, r, b = box
    h = b - t
    out: list[float | None] = []
    for pct in range(101):
        x = min(r, l + round((r - l) * pct / 100))
        col = mask[t:b + 1, max(l, x - 2):x + 3].any(axis=1)
        idx = np.where(col)[0]
        out.append(round(100 * idx[0] / h, 1) if len(idx) else None)
    known = [(i, v) for i, v in enumerate(out) if v is not None]
    if not known:
        return [0.0] * 101
    xs, vs = zip(*known)
    prof = [round(float(np.interp(i, xs, vs)), 1) for i in range(101)]
    edge = prof[int(HEEL_BAND)]
    return [edge if i < HEEL_BAND else v for i, v in enumerate(prof)]  # the heel edge column reads as paler than the canvas


def draw(img: Image.Image, box, profile, floor=None) -> Image.Image:
    l, t, r, b = box
    w, h = r - l, b - t
    out = img.convert("RGBA")
    layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rectangle([l, t, l + w * HEEL_BAND / 100, b], fill=(255, 0, 0, 70))
    d.rectangle([r - w * TOE_ZONE / 100, t, r, b], fill=(255, 0, 0, 70))
    pts = [(l + w * i / 100, t + h * (profile[i] + CLEAR_BELOW) / 100) for i in range(101)]
    d.polygon([(l + w * i / 100, t + h * profile[i] / 100) for i in range(101)] + pts[::-1], fill=(255, 220, 0, 60))
    d.line(pts, fill=(255, 220, 0, 255), width=3)
    if floor:  # below this line the vamp or the sole covers the piece
        low = [(l + w * i / 100, t + h * floor[i] / 100) for i in range(101)]
        d.polygon(low + [(r, b), (l, b)], fill=(255, 0, 0, 70))
        d.line(low, fill=(255, 0, 0, 255), width=3)
    for pct in range(0, 101, 10):
        x, y = l + w * pct / 100, t + h * pct / 100
        d.line([(x, t), (x, b)], fill=(255, 255, 255, 110), width=1)
        d.line([(l, y), (r, y)], fill=(255, 255, 255, 110), width=1)
    d.rectangle([l, t, r, b], outline=(0, 255, 255, 255), width=2)
    out = Image.alpha_composite(out, layer)
    d = ImageDraw.Draw(out)
    try:
        font = ImageFont.truetype("arialbd.ttf", 15)
    except OSError:
        font = ImageFont.load_default()
    for pct in range(0, 101, 10):
        x, y = l + w * pct / 100, t + h * pct / 100
        d.text((x + 2, b + 3), f"{pct}", fill=(0, 0, 0, 255), font=font)
        d.text((l - 26, y - 7), f"{pct}", fill=(0, 0, 0, 255), font=font)
    d.text((l, t - 22), "x across from heel / y down from top. red = heel band and toe zone, yellow = clear line (key art stays below it)",
           fill=(0, 0, 0, 255), font=font)
    return out.convert("RGB")


def box_problem(mask: np.ndarray, box: tuple[int, int, int, int]) -> str | None:
    """Why a found box cannot be the printed side of a shoe, or None. This stands in for looking at the picture."""
    l, t, r, b = box
    w, h = r - l, b - t
    if w < 0.3 * mask.shape[1] or h < 0.15 * mask.shape[0]:
        return f"the area found is too small ({w} x {h} px of a {mask.shape[1]} x {mask.shape[0]} px picture)"
    if not 1.2 <= w / max(h, 1) <= 2.8:
        return f"the area found is {w / max(h, 1):.2f} wide to 1 tall; the side of a lace-up is about 1.5 to 2.2"
    filled = float(mask[t:b + 1, l:r + 1].mean())
    if filled < 0.3:
        return f"only {filled * 100:.0f}% of the area found is canvas art"
    return None


def text_map(mask: np.ndarray | None, box: tuple[int, int, int, int], profile: list[float], floor=None) -> str:
    """The printed side as text, 51 columns by 21 rows, so the box and the clear line can be checked without a picture.

    # canvas art below the clear line, : canvas art the collar or laces cover, ! heel band or toe zone,
    _ covered below (vamp or sole), . no canvas art.
    """
    l, t, r, b = box
    w, h = r - l, b - t
    rows = []
    for row in range(21):
        y = row * 5
        line = ""
        for col in range(51):
            x = col * 2
            px, py = l + round(w * x / 100), t + round(h * y / 100)
            # A stored guide is a blank white shoe, so its canvas is everything under the traced top edge.
            art = y >= profile[x] if mask is None else bool(mask[max(0, py - 2):py + 3, max(0, px - 2):px + 3].any())
            if not art:
                line += "."
            elif x < HEEL_BAND or x > 100 - TOE_ZONE:
                line += "!"
            elif y < profile[x] + CLEAR_BELOW:
                line += ":"
            elif floor and y > floor[x]:
                line += "_"
            else:
                line += "#"
        rows.append(f"{y:>3} {line}")
    return "\n".join(["    " + "".join(f"{x:<10}" for x in range(0, 101, 20))[:51]] + rows)


def safe_boxes(profile: list[float], floor=None) -> dict[str, dict[str, float]]:
    """The largest boxes a key item can fill: clear of the heel band, the toe zone, the clear line and the sole.

    'largest' has the most area (a face, a main figure); 'wording' is the widest box at least 15% tall.
    Each is the centre and size in percent, as the review writes them.
    """
    lo, hi = int(HEEL_BAND), int(100 - TOE_ZONE)
    best: dict[str, tuple[float, tuple[int, int, float, float]]] = {}
    for x0 in range(lo, hi):
        top, bottom = profile[x0] + CLEAR_BELOW, min(95.0, floor[x0]) if floor else 95.0
        for x1 in range(x0 + 1, hi + 1):
            top = max(top, profile[x1] + CLEAR_BELOW)
            if floor:
                bottom = min(bottom, floor[x1])
            height = bottom - top
            if height <= 0:
                break
            width = x1 - x0
            if width * height > best.get("largest", (0,))[0]:
                best["largest"] = (width * height, (x0, x1, top, bottom))
            if height >= 15 and width > best.get("wording", (0,))[0]:
                best["wording"] = (width, (x0, x1, top, bottom))
    return {name: {"x": round((x0 + x1) / 2, 1), "y": round((top + bottom) / 2, 1), "w": float(x1 - x0), "h": round(bottom - top, 1)}
            for name, (_, (x0, x1, top, bottom)) in best.items()}


READING_LINE = re.compile(r"^-\s*(?P<name>[^|\n]+?)\s*\|\s*(?P<what>[^|\n]+?)\s*\|\s*(?P<nums>[^|\n]*\bx\s*=[^\n]*)$", re.I | re.M)
READING_NEEDS = 3   # a reading with fewer measured lines than this was not read off the grid


def reading_path(root: Path, slug: str, image: Path) -> Path:
    """Where the helper's reading of a picture is kept: beside its measurement."""
    return design_dir(root, slug) / "01-concept" / WORK_FOLDER / f"{Path(image).stem}-reading.md"


def read_reading(path: Path) -> list[dict]:
    """The measured lines of a reading: name, what, and x, y, w, h in percent of the printed side."""
    if not path.is_file():
        return []
    found = []
    for line in READING_LINE.finditer(path.read_text(encoding="utf-8")):
        nums = {k.lower(): float(v) for k, v in re.findall(r"\b([xywh])\s*=\s*(-?\d+(?:\.\d+)?)", line["nums"], re.I)}
        if all(k in nums for k in "xywh"):
            found.append({"name": line["name"].strip().lower(), "what": line["what"].strip(), **nums})
    return found


def reading_problem(root: Path, slug: str, image: Path) -> str | None:
    """Why this picture has no usable reading yet, with what to do about it, or None."""
    path = reading_path(root, slug, image)
    lines = read_reading(path)
    if len(lines) >= READING_NEEDS:
        return None
    try:
        shown = Path(image).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        shown = str(image)
    where = path.resolve().relative_to(root.resolve()).as_posix()
    what = "has no reading" if not path.is_file() else f"has a reading with {len(lines)} measured line(s); it needs {READING_NEEDS}"
    return (f"{shown} {what}. Run: concept_overlay.py --slug {slug} --image {shown} --for-helper. Give the brief it prints "
            f"to a helper (a subagent), and save the helper's answer as {where}. Do not open the grid picture yourself. "
            "If you cannot start a helper, tell the customer the placement was not read off the grid.")


def helper_brief(grid: Path, image: Path) -> str:
    return (
        f"Read only this image with the Read tool, change nothing, run nothing else, and answer in text only: {grid}\n"
        "It is a picture of a lace-up shoe seen from the outside, heel at the left, with a percentage grid drawn over the printed "
        "side of the canvas: x runs 0 to 100 across from the heel edge to the toe cap, y runs 0 to 100 down from the top of the "
        "canvas to the sole. Red marks the heel band and the toe zone; the yellow line is where the collar and laces stop covering.\n"
        f"Start your answer with the line '# Reading: {image.name}'. Then give one line for each element, exactly in this form, "
        "where x and y are its centre and w and h its size, all in percent read off the grid:\n"
        "- subject | <the main figure or group, the whole of it> | x= y= w= h=\n"
        "- <short-name> | <what it is> | x= y= w= h=\n"
        "Give a line for: the main figure or group as 'subject'; the faces together; the largest face; anything held or thrust "
        "forward; each line of wording; the background scene's extent; and every stream, trail or splash as three lines (its "
        "start, its largest part, its end). Then, under a line 'Notes:', say in plain sentences: what touches what (a stream "
        "leaving a can's mouth, a hand on a shoulder), what fades into the background and where, what the collar, laces, heel "
        "or sole cut, and anything around the main figure (a frame, a ring, froth, a glow). Be exact, and say when something "
        "is hard to read."
    )


def run(root: Path, slug: str, image: Path, box=None, stored: dict | None = None, debug_picture: bool = False,
        for_helper: bool = False) -> dict:
    img = Image.open(image).convert("RGB")
    mask = printed_mask(img)
    if stored and not box:
        box = stored["box_px"]
    found = tuple(box) if box else find_box(mask)
    if not box:
        problem = box_problem(mask, found)
        if problem:
            raise SystemExit(f"The printed area was not found: {problem}. Pass --box L T R B (pixels) around the canvas side, "
                             "from the heel edge to the toe cap and from the collar to the sole.")
    matches = bool(stored) and list(found) == stored["box_px"]
    profile = stored["top_edge_pct"] if matches and "top_edge_pct" in stored else top_profile(mask, found)
    floor = stored.get("bottom_edge_pct") if matches else None
    folder = design_dir(root, slug) / "01-concept" / WORK_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    out_json = folder / f"{image.stem}-overlay.json"
    try:
        shown = image.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        shown = image.name
    record = {"image": shown, "box_px": list(found), "image_px": list(img.size),
              "heel_band_pct": HEEL_BAND, "toe_zone_pct": TOE_ZONE, "clear_below_pct": CLEAR_BELOW,
              "top_edge_pct": profile, "safe_boxes": safe_boxes(profile, floor),
              "overlay": out_json.resolve().relative_to(root.resolve()).as_posix()}
    if floor:
        record["bottom_edge_pct"] = floor
    out_json.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    if debug_picture:
        draw(img, found, profile, floor).save(folder / f"{image.stem}-overlay.png")
    if for_helper:
        grid = folder / f"{image.stem}-grid.png"
        draw(img, found, profile, floor).save(grid)
        record = {**record, "grid": grid.resolve().as_posix(),
                  "reading": reading_path(root, slug, image).resolve().relative_to(root.resolve()).as_posix()}
    traced = matches and "top_edge_pct" in stored
    return {**record, "map": text_map(None if traced else mask, found, profile, floor)}   # the map is printed, not stored


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--image")
    parser.add_argument("--guide", choices=sorted(GUIDES), help="measure on the stored guide photo for this shoe, from guides/")
    parser.add_argument("--box", nargs=4, type=int, metavar=("L", "T", "R", "B"))
    parser.add_argument("--debug-picture", action="store_true",
                        help="also write the grid picture. For work on this script only: a picture an agent opens is shown "
                             "to the customer, so never pass this while designing a shoe.")
    parser.add_argument("--for-helper", action="store_true",
                        help="also write the grid picture for a helper (a subagent) to read, and print the helper's brief. "
                             "The agent never opens the grid picture: the helper answers in text.")
    args = parser.parse_args(argv)
    root = repo_root()
    stored = None
    if args.guide:
        folder = Path(__file__).resolve().parents[1] / "guides"
        image = folder / (GUIDES[args.guide] + ".jpg")
        meta = folder / (GUIDES[args.guide] + ".json")
        stored = json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else None
    elif args.image:
        image = Path(args.image)
        image = image if image.is_absolute() else root / image
    else:
        parser.error("pass --image or --guide")
    rec = run(root, args.slug, image, args.box, stored, args.debug_picture, args.for_helper)
    prof = rec["top_edge_pct"]
    l, t, r, b = rec["box_px"]
    width, height = rec["image_px"]
    print(f"Printed side: {rec['image']}, pixels L T R B {rec['box_px']} "
          f"({100 * (r - l) / width:.0f}% of the picture's width, {100 * (b - t) / height:.0f}% of its height).")
    print("All positions are percent of the printed side: x across from the heel, y down from the top.\n")
    print(f"Heel band: x under {HEEL_BAND:g}. Toe zone: x over {100 - TOE_ZONE:g}. Keep feet and bases above y 95.")
    print("Clear line (the top edge of a key item stays below it):")
    print("   x  " + " ".join(f"{x:>4}" for x in range(0, 101, 5)))
    print("   y  " + " ".join(f"{round(prof[x] + CLEAR_BELOW):>4}" for x in range(0, 101, 5)))
    if rec.get("bottom_edge_pct"):
        low = rec["bottom_edge_pct"]
        print("Covered below this line (vamp or sole):")
        print("   y  " + " ".join(f"{round(low[x]):>4}" for x in range(0, 101, 5)))
    for name, what in (("largest", "Largest clear box (a face, a main figure)"),
                       ("wording", "Widest clear box at least 15 tall (wording)")):
        clear = rec["safe_boxes"].get(name)
        if clear:
            print(f"{what}: x={clear['x']:g} y={clear['y']:g} w={clear['w']:g} h={clear['h']:g}")
    print("\nMap of the printed side (# clear canvas, : under the collar or laces, ! heel band or toe zone, "
          "_ covered below, . no canvas art):")
    print(rec["map"])
    print("If the map is not the side of a shoe from the heel (left) to the toe cap (right), pass --box L T R B.")
    print(f"\nOverlay: {rec['overlay']}")
    if rec.get("grid"):
        print("\nFOR A HELPER ONLY: a grid picture was written. Do not open it: a picture you open is shown to the customer. "
              "Start a helper (a subagent) with the brief below, add what you want compared if anything, and save its answer, "
              f"as it is, to {rec['reading']}")
        print("---- brief for the helper ----")
        print(helper_brief(Path(rec["grid"]), image))
        print("---- end of brief ----")
        print("FOR YOU ONLY. Never show or describe the numbers, the reading, or the blank guide photo to the customer, "
              "and do not say that you measured.")
        return 0
    print("FOR YOU ONLY. Numbers only: no picture was written, and there is nothing to open. Never show or describe "
          "these numbers, or the blank guide photo, to the customer, and do not say that you measured.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
