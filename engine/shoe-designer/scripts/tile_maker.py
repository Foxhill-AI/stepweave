"""Turn a customer's pattern picture into tiles that repeat, so any pattern can go on a shoe.

    tile_maker.py make --slug S --image pattern.jpg [--box L T R B]
        Makes up to four candidate tiles from the picture and one numbered sheet that shows each
        candidate repeated, so the customer sees how it will join. Nothing is sent anywhere and
        nothing is recorded: the customer picks a candidate, and the pattern route goes on from
        there (pattern_shoe.py pick or trial, then choose).

The candidates, in the order they are offered:
- as-it-is     The picture already repeats (its edges join). Offered only then.
- found-repeat The picture shows a pattern that repeats across and down. One repeat is measured
               and cut out, and its edges are joined. Offered only when a repeat is found.
- blended      The whole picture, with each edge faded into the opposite one. It always joins; a
               soft double image can show in a band along the joins. Good for textures.
- mirrored     The picture beside its mirror image, and both above their mirror image. It always
               joins exactly; the result is symmetrical, which changes a pattern with a direction.

--box crops the picture first (left, top, right, bottom, in pixels): use it to cut away a border,
a watermark or a product photo's background.

A candidate's `sharp_up_to_in` is how wide one repeat may be on the shoe before the tile is
stretched past the print file's 150 dots per inch. Tell the customer when their scale needs more.

A tile made here has no motif count, so it has no scale yet: count the motifs across one repeat of
the candidate the customer picks and pass --motifs-across N to pattern_shoe.py, or give --repeat-in.

Files are never overwritten. The content rule applies to the customer's picture before this runs.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

import contact_sheet
import intake
import pattern_shoe
from printful_http import repo_root
from template_record import design_dir

PRINT_DPI = pattern_shoe.PRINT_DPI
MIN_SIDE = 64              # a picture smaller than this cannot make a tile worth printing
WORK_SIDE = 512            # the repeat is looked for at this size, then refined at full size
MIN_PERIOD_SHARE = 0.04    # a repeat is at least this share of the picture, and at most half of it
PEAK = 0.45                # how alike the picture and its shifted self must be to call it a repeat
NEAR_BEST = 0.02           # a shorter shift is the repeat only if it matches this close to the best match
FADE_SHARE = 0.12          # blended: the band along each edge that fades into the opposite edge
REPEAT_FADE_SHARE = 0.08   # found-repeat: the same band, as a share of one repeat
SMALL_TILE_IN = 3.0        # a made tile that is sharp only below this width gets a warning
SHEET_CELL = (900, 600)
SHEET_REPEATS = (3, 2)

WORDS = {
    "as-it-is": "your picture as it is: its edges already join",
    "found-repeat": "one repeat of your pattern, cut out",
    "blended": "your whole picture, its edges faded into each other",
    "mirrored": "your picture beside its mirror image",
}


# ---------------------------------------------------------------- joining edges

def wrap(region: np.ndarray, fade_x: int, fade_y: int) -> np.ndarray:
    """A tile from a region that is fade_x wider and fade_y taller than the tile.

    The extra band past the right edge is what the pattern does next, so it is faded in over the
    left edge: column 0 becomes exactly the column after the tile's last one. The same down the picture.
    """
    region = region.astype(float)
    width = region.shape[1] - fade_x
    tile = region[:, :width].copy()
    if fade_x:
        own = np.linspace(0, 1, fade_x, endpoint=False)[None, :, None]
        tile[:, :fade_x] = region[:, :fade_x] * own + region[:, width:width + fade_x] * (1 - own)
    height = tile.shape[0] - fade_y
    out = tile[:height].copy()
    if fade_y:
        own = np.linspace(0, 1, fade_y, endpoint=False)[:, None, None]
        out[:fade_y] = tile[:fade_y] * own + tile[height:height + fade_y] * (1 - own)
    return out.clip(0, 255).astype("uint8")


def blended(art: Image.Image) -> Image.Image:
    pixels = np.asarray(art.convert("RGB"))
    fade_x = max(2, round(pixels.shape[1] * FADE_SHARE))
    fade_y = max(2, round(pixels.shape[0] * FADE_SHARE))
    return Image.fromarray(wrap(pixels, fade_x, fade_y))


def mirrored(art: Image.Image) -> Image.Image:
    rgb = art.convert("RGB")
    out = Image.new("RGB", (rgb.width * 2, rgb.height * 2))
    out.paste(rgb, (0, 0))
    out.paste(rgb.transpose(Image.Transpose.FLIP_LEFT_RIGHT), (rgb.width, 0))
    out.paste(rgb.transpose(Image.Transpose.FLIP_TOP_BOTTOM), (0, rgb.height))
    out.paste(rgb.transpose(Image.Transpose.ROTATE_180), (rgb.width, rgb.height))
    return out


# ---------------------------------------------------------------- finding the repeat

def _alike(gray: np.ndarray, axis: int) -> np.ndarray:
    """How alike the picture is to itself shifted by each distance along one axis: 1 is identical."""
    g = gray - gray.mean()
    n = g.shape[axis]
    spectrum = np.fft.rfft(g, n=2 * n, axis=axis)
    raw = np.fft.irfft(np.abs(spectrum) ** 2, n=2 * n, axis=axis)
    raw = raw.sum(axis=1 - axis)[:n]
    overlap = (n - np.arange(n)) * g.shape[1 - axis]
    energy = float((g ** 2).mean()) or 1.0
    return raw / overlap / energy


def _first_peak(alike: np.ndarray) -> tuple[int, float] | None:
    """The shortest shift at which the picture matches itself: the repeat, not a multiple of it."""
    alike = np.minimum(alike, 1.0)   # long shifts overlap little, and their figure can run past a perfect match
    n = alike.size
    low, high = max(4, round(n * MIN_PERIOD_SHARE)), n // 2
    if high - low < 3:
        return None
    window = alike[low:high]
    best = float(window.max())
    if best < PEAK:
        return None
    for lag in range(low + 1, high - 1):
        # A pattern often nearly matches itself at a shorter shift too (the same shapes in other colors), so
        # only a shift that matches as well as the best one counts.
        if alike[lag] >= best - NEAR_BEST and alike[lag] >= alike[lag - 1] and alike[lag] >= alike[lag + 1]:
            return lag, float(alike[lag])
    return None


def _refine(gray: np.ndarray, axis: int, guess: float, slack: int) -> int:
    """The exact shift, at full size: the one near the guess where the picture differs least from itself."""
    n = gray.shape[axis]
    best, least = int(round(guess)), None
    for lag in range(max(2, int(guess) - slack), min(n - 2, int(guess) + slack + 1)):
        a = gray[:, lag:] if axis == 1 else gray[lag:]
        b = gray[:, :-lag] if axis == 1 else gray[:-lag]
        difference = float(np.abs(a - b).mean())
        if least is None or difference < least:
            best, least = lag, difference
    return best


def find_repeat(art: Image.Image) -> dict | None:
    """The width and height of one repeat, in the picture's own pixels, or None when it does not repeat both ways."""
    rgb = art.convert("RGB")
    shrink = max(1.0, max(rgb.size) / WORK_SIDE)
    small = rgb.resize((max(8, round(rgb.width / shrink)), max(8, round(rgb.height / shrink))), Image.Resampling.BOX)
    gray_small = np.asarray(small.convert("L"), dtype=float)
    gray = np.asarray(rgb.convert("L"), dtype=float)
    found = {}
    for name, axis in (("width", 1), ("height", 0)):
        peak = _first_peak(_alike(gray_small, axis))
        if peak is None:
            return None
        found[name] = _refine(gray, axis, peak[0] * shrink, max(2, int(shrink * 2)))
        found[f"{name}_alike"] = round(peak[1], 2)
    return found


def found_repeat(art: Image.Image, repeat: dict) -> Image.Image:
    """One repeat cut from the middle of the picture, its edges joined with what the pattern does next."""
    pixels = np.asarray(art.convert("RGB"))
    height, width = pixels.shape[:2]
    w, h = repeat["width"], repeat["height"]
    fade_x = max(0, min(round(w * REPEAT_FADE_SHARE), width - w))
    fade_y = max(0, min(round(h * REPEAT_FADE_SHARE), height - h))
    left, top = (width - w - fade_x) // 2, (height - h - fade_y) // 2
    return Image.fromarray(wrap(pixels[top:top + h + fade_y, left:left + w + fade_x], fade_x, fade_y))


# ---------------------------------------------------------------- the candidates and their sheet

def candidates(art: Image.Image) -> list[dict]:
    """Every way this picture can become a tile, best first. Each has a method, a picture and how it was made."""
    rgb = art.convert("RGB")
    out = []
    if pattern_shoe.repeat_report(rgb)["repeats"]:
        out.append({"method": "as-it-is", "art": rgb})
    repeat = find_repeat(rgb)
    if repeat is not None:
        out.append({"method": "found-repeat", "art": found_repeat(rgb, repeat), "repeat_px": [repeat["width"], repeat["height"]],
                    "alike": [repeat["width_alike"], repeat["height_alike"]]})
    out.append({"method": "blended", "art": blended(rgb)})
    out.append({"method": "mirrored", "art": mirrored(rgb)})
    return out


def repeated(tile: Image.Image, across: int, down: int) -> Image.Image:
    out = Image.new("RGB", (tile.width * across, tile.height * down))
    for column in range(across):
        for row in range(down):
            out.paste(tile, (column * tile.width, row * tile.height))
    return out


def make(root: Path, slug: str, image: Path, box: tuple[int, int, int, int] | None = None) -> dict:
    if not design_dir(root, slug).is_dir():
        raise SystemExit(f"There is no design folder for {slug}. Start the design first (run_design.py --slug {slug} "
                         "--style <style> --cut <cut>); the name can wait.")
    art = intake.open_picture(image).convert("RGB")
    if box is not None:
        left, top, right, bottom = box
        if not (0 <= left < right <= art.width and 0 <= top < bottom <= art.height):
            raise SystemExit(f"--box is left top right bottom inside the picture, which is {art.width} by {art.height} pixels.")
        art = art.crop(box)
    if min(art.size) < MIN_SIDE:
        raise SystemExit(f"The picture is {art.width} by {art.height} pixels. A tile needs at least {MIN_SIDE} each way; "
                         "ask the customer for a larger picture.")
    folder = design_dir(root, slug) / "01-concept" / "pattern" / "made"
    folder.mkdir(parents=True, exist_ok=True)
    stem = "".join(ch if ch.isalnum() else "-" for ch in Path(image).stem.lower()).strip("-") or "pattern"
    cells, listed = [], []
    for number, item in enumerate(candidates(art), 1):
        tile = item["art"]
        out = intake._next_file(folder, f"tile-{stem}-{item['method']}")
        tile.save(out, "PNG")
        edges = pattern_shoe.repeat_report(tile)
        entry = {"number": number, "method": item["method"], "what": WORDS[item["method"]], "file": intake._relative(root, out),
                 "pixels": list(tile.size), "repeats": edges["repeats"],
                 # 1 or less: the joins are as smooth as the inside of the tile. Well above 1: a line may show.
                 "join_vs_inside": round(max(edges["left_right"], edges["top_bottom"]) / max(edges["inside"], 0.5), 2),
                 "sharp_up_to_in": round(tile.width / PRINT_DPI, 2)}
        for key in ("repeat_px", "alike"):
            if key in item:
                entry[key] = item[key]
        listed.append(entry)
        cells.append(contact_sheet._cell(repeated(tile, *SHEET_REPEATS), f"{number}. {WORDS[item['method']].capitalize()}",
                                         *SHEET_CELL))
    sheet = contact_sheet._save(contact_sheet._grid(cells, 1 if len(cells) <= 2 else 2),
                                pattern_shoe._sheet_path(root, slug, "tile-maker"))
    warnings = []
    methods = [item["method"] for item in listed]
    if "as-it-is" not in methods and "found-repeat" not in methods:
        warnings.append("This picture does not repeat, so the only tiles are a fade and a mirror image. If it is a sky, a "
                        "landscape or any picture with no repeating motif, say so before showing these: it will read as a "
                        "kaleidoscope. Offer one large picture laid once instead (pattern_shoe.py --untiled).")
    sharpest = max(item["sharp_up_to_in"] for item in listed)
    if sharpest < SMALL_TILE_IN:
        warnings.append(f"The picture is small ({art.width} by {art.height} pixels after any --box): the largest tile stays "
                        f"sharp only up to {sharpest:g} in per repeat. Tell the customer, and ask for a larger picture.")
    return {"sheet": intake._relative(root, sheet), "candidates": listed, "warnings": warnings,
            "note": f"Each candidate is shown repeated {SHEET_REPEATS[0]} across and {SHEET_REPEATS[1]} down, so the joins "
                    "can be seen. Look along the joins before showing it: say plainly where a line or a double image shows. "
                    "Always say the number. " + contact_sheet.SHOW_ONCE,
            "next": f"When the customer picks one: pattern_shoe.py trial --slug {slug} --tile <its file> --repeat-in 2 3.5 5 "
                    "shows it on the shoe at three widths (or --scale with --motifs-across N once the motifs across one "
                    "repeat are counted), then pattern_shoe.py choose records their choice. sharp_up_to_in is the widest "
                    "one repeat can be on the shoe before the tile is stretched."}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("make", help="Make candidate tiles from a pattern picture, and one sheet that shows them repeated.")
    one.add_argument("--slug", required=True)
    one.add_argument("--image", required=True, help="The customer's pattern picture. It is read, not moved or changed.")
    one.add_argument("--box", type=int, nargs=4, metavar=("L", "T", "R", "B"),
                     help="Use only this part of the picture: left, top, right, bottom, in pixels.")
    args = parser.parse_args(argv)
    result = make(repo_root(), args.slug, Path(args.image), tuple(args.box) if args.box else None)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
