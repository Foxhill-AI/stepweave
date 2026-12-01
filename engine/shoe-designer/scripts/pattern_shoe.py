"""A pattern shoe: one repeating tile laid over the whole shoe, with no concept and no painted panels.

    pattern_shoe.py pick --slug S --brand x | --tile a.png b.png ... [--scale 1.25] [--piece outside]
        The tile picker, shown before the customer chooses a tile: every tile on offer laid flat on one
        piece of this shoe, numbered, at one scale. A tile can read very differently on the shoe than
        on its own. The design folder is enough; the shoe does not need its name yet.
    pattern_shoe.py trial --slug S --tile brands/x/tile/tile.png --scale 0.75 1.25 2 [--piece outside]
        One sheet for the customer: the tile laid flat on one piece of this shoe at each scale, so they
        can choose. It is a flat view of the printed piece, not a photo: no laces, collar or toe cap.
    pattern_shoe.py choose --slug S --tile brands/x/tile/tile.png --scale 1.25 --said "the customer's words"
        Records the tile the customer chose and its scale: how wide one motif is on the shoe, in inches.
        The tile is copied into the design. Choosing again replaces the record, not the copy.
    pattern_shoe.py build --slug S [--iteration itNNN]
        Lays the tile on every piece as a new iteration. run_design.py does this itself.

The pattern's scale is how wide one motif (a star, a rosette, a flower) is on the shoe, in inches: scale
1.25 is stars 1.25 in across, on any tile. Say "scale" to the customer, never "size", which they hear
as the shoe size. The script turns a scale into the width of one repeat with the tile's motif count:
tiles.json beside the tile ({"tile-x.png": {"motif": "star", "across": 4}}), or --motifs-across N.
--repeat-in gives the width of one repeat directly, for a tile with no countable motif.

What the build does:
- The tile is scaled once and laid at its true size, never stretched, so the motif is the same
  size on every piece.
- The outside quarter starts a repeat at its bottom heel corner. The inside quarter is the outside
  mirrored, so the pattern is mirrored across the heel seam.
- Each piece of the second print file (tongue, vamp) gets the pattern with a repeat boundary on its
  center line, so it is symmetric left to right.
- When the design has a logo, the default logo spot always gets a white plaque (the white tab)
  behind it, out to the near end of the piece. The customer chose this on 2026-11-21; there is no
  switch for a pattern behind the logo.

On a slip-on (one print file, a toe panel and a back panel):
- The toe panel gets the pattern with a repeat boundary on its center line, turned 180 degrees so a tile
  with a right way up reads from the front.
- The back panel's pattern is bent to the sole, as panel_paint.py bend does for a painting: laid flat it
  would tip by the slope of the sole edge on the sewn shoe. A repeat starts at the heel on the sole edge,
  and the inside half is the outside half mirrored.
- A logo is not placed. A slip-on has no default logo spot and no white tab has been tried on one; add
  the logo on the board.

An untiled pattern (--untiled) is one large picture that is never repeated: a sky, a field of stars, a
marbled sheet. Each piece of the shoe shows its own window of the picture, at one true size, and --picture-in
is how wide the whole picture would be on the shoe, in inches. The picture has to cover the largest piece at
that width, or the choice is refused with the smallest width that works. --place piece=across,down (0 to 1
each) moves a piece's window over the picture; left alone, the pieces are spread across it so each shows a
different part. The inside quarter (or the inside half of a slip-on's back panel) is still the outside
mirrored. Nothing says which way is up in the picture: use it for a pattern with no horizon.

Proved on Printful photos for the women's high-top 525 and the men's low-top 578. The slip-on build is
checked on the flat print file only: no Printful photo of a slip-on pattern has been taken yet.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat

import auto_scene
import board
import contact_sheet
import intake
import panel_paint
import profiles
import scene as scene_mod
from printful_http import repo_root
from template_record import catalog_print, design_dir, iteration_dir, print_masks, print_mm, product_id_of, safe_masks

PLAQUE_MARGIN_MM = 4.0
PLAQUE_LINE_MM = 1.2
MIN_REPEAT_IN, MAX_REPEAT_IN = 0.25, 15.0
MAX_PICTURE_IN = 80.0  # an untiled picture's width on the shoe; past this a piece shows almost nothing of it
TRIAL_CELL = (1400, 780)
PRINT_DPI = 150        # every shoe's print file
SOFT_STRETCH = 1.5     # a tile enlarged past this prints visibly soft


# ---------------------------------------------------------------- the choice

def repeat_report(tile: Image.Image) -> dict:
    """How well the tile repeats: the jump across each joined edge beside the usual jump between neighbors inside."""
    rgb = tile.convert("RGB")
    w, h = rgb.size

    def jump(a: Image.Image, b: Image.Image) -> float:
        return sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3

    left_right = jump(rgb.crop((0, 0, 1, h)), rgb.crop((w - 1, 0, w, h)))
    top_bottom = jump(rgb.crop((0, 0, w, 1)), rgb.crop((0, h - 1, w, h)))
    inside = (jump(rgb.crop((0, 0, w - 1, h)), rgb.crop((1, 0, w, h)))
              + jump(rgb.crop((0, 0, w, h - 1)), rgb.crop((0, 1, w, h)))) / 2
    limit = max(4.0, inside * 3)
    return {"left_right": round(left_right, 2), "top_bottom": round(top_bottom, 2), "inside": round(inside, 2),
            "repeats": left_right <= limit and top_bottom <= limit}


# ---------------------------------------------------------------- an untiled pattern

def _size(box) -> tuple[int, int]:
    return box[2] - box[0], box[3] - box[1]


def untiled_pieces(root: Path, slug: str) -> dict[str, tuple[int, int]]:
    """Each piece that shows its own window of an untiled picture, with the window's size in print pixels.
    The inside quarter is left out: it shows the outside's window, mirrored."""
    record = panel_paint._record(root, slug)
    if auto_scene.is_slip_on(root, slug):
        view = panel_paint.bend_geometry(root, slug)
        return {"toe": _size(panel_paint._box(record, "toe")), "back": (int(view["t_max"]) + 2, int(view["h_max"]) + 2)}
    names = [piece for part in record["parts"].values() for piece in part["pieces"] if piece != "inside"]
    return {piece: _size(panel_paint._box(record, piece)) for piece in names}


def untiled_min_in(root: Path, slug: str, pixels: tuple[int, int]) -> tuple[float, str]:
    """The narrowest an untiled picture can be on the shoe and still cover every piece, and the piece that decides it."""
    _px, dpi = catalog_print(root, slug, "right_quarter")
    aspect = pixels[0] / pixels[1]
    need = {piece: max(w / dpi, h / dpi * aspect) for piece, (w, h) in untiled_pieces(root, slug).items()}
    piece = max(need, key=need.get)
    return need[piece], piece


def default_place(pieces: list[str]) -> dict[str, list[float]]:
    """Spread the pieces' windows across the picture, left to right, so each piece shows a different part.
    On a slip-on that puts the heel (the right edge of the back's window) on the picture's right edge."""
    last = max(1, len(pieces) - 1)
    return {piece: [round(index / last, 3) if len(pieces) > 1 else 0.5, 0.5] for index, piece in enumerate(pieces)}


def placed(root: Path, slug: str, place: dict | None) -> dict[str, list[float]]:
    pieces = list(untiled_pieces(root, slug))
    place = place or {}
    for piece, at in place.items():
        if piece not in pieces:
            raise SystemExit(f"--place names a piece that shows its own part of the picture: {', '.join(pieces)}.")
        if len(at) != 2 or not all(0 <= value <= 1 for value in at):
            raise SystemExit("--place is piece=across,down, each from 0 to 1: 0,0 is the picture's top left, 1,1 its bottom right.")
    return {**default_place(pieces), **{piece: [float(at[0]), float(at[1])] for piece, at in place.items()}}


def window(picture: Image.Image, size: tuple[int, int], at: list[float], piece: str, wide_in: float) -> Image.Image:
    """One piece's part of an untiled picture: a window of the piece's own size, never stretched and never repeated."""
    if size[0] > picture.width or size[1] > picture.height:
        need = wide_in * max(size[0] / picture.width, size[1] / picture.height)
        raise SystemExit(f"At {wide_in:g} in wide the picture does not cover the {piece} without repeating. "
                         f"Make it at least {need + 0.05:.1f} in wide.")
    left = round((picture.width - size[0]) * at[0])
    top = round((picture.height - size[1]) * at[1])
    return picture.crop((left, top, left + size[0], top + size[1])).convert("RGBA")


def untiled_piece(root: Path, slug: str, picture: Image.Image, piece: str, at: list[float], wide_in: float):
    """One piece's art from an untiled picture, at the piece's print size, and the piece's box in its print file."""
    record = panel_paint._record(root, slug)
    sizes = untiled_pieces(root, slug)
    if auto_scene.is_slip_on(root, slug):
        if piece == "toe":
            art = window(picture, sizes["toe"], at, piece, wide_in)
            if int(profiles.logo_spots(product_id_of(root, slug))["toe"]["turn"]) % 360 == 180:
                art = art.transpose(Image.Transpose.ROTATE_180)    # the toe reads from the front of the shoe
            return art, panel_paint._box(record, "toe")
        view = panel_paint.bend_geometry(root, slug)   # the window's right edge lands on the heel, its bottom on the sole edge
        return panel_paint.bend_art(window(picture, sizes["back"], at, "back", wide_in), view).convert("RGBA"), tuple(view["box"])
    box = panel_paint._box(record, piece)
    if piece == "inside":                              # the outside's window mirrored, so its heel is the right end
        art = ImageOps.mirror(window(picture, sizes["outside"], at, "outside", wide_in))
        return (art if art.size == _size(box) else ImageOps.fit(art, _size(box), centering=(1.0, 1.0))), box
    return window(picture, sizes[piece], at, piece, wide_in), box


def _flat_untiled(root: Path, slug: str, picture: Image.Image, piece: str, at: list[float], wide_in: float) -> Image.Image:
    """One piece as it will print from an untiled picture, on a white margin. A slip-on's back is shown bent, as built."""
    product_id = product_id_of(root, slug)
    print_px, _dpi = catalog_print(root, slug, "right_quarter")
    masks = {}
    for part in profiles.part_names(product_id):
        masks.update(print_masks("R", print_px, product_id, part))
    art, box = untiled_piece(root, slug, picture, piece, at, wide_in)
    mask = masks[piece].convert("L").crop(box)
    pad = max(8, mask.size[0] // 40)
    flat = Image.new("RGB", (mask.size[0] + 2 * pad, mask.size[1] + 2 * pad), "#FFFFFF")
    flat.paste(art.convert("RGB"), (pad, pad), mask)
    safe = _safe_of(root, slug, piece)
    if safe is not None:
        contact_sheet.draw_safe_line(flat, safe.crop(box), (pad, pad))
    return flat


def _safe_of(root: Path, slug: str, piece: str) -> Image.Image | None:
    """One piece's safe area at print size, or None when this shoe's guide does not give one."""
    product_id = product_id_of(root, slug)
    print_px, _dpi = catalog_print(root, slug, "right_quarter")
    for part in profiles.part_names(product_id):
        try:
            found = safe_masks("R", print_px, product_id, part)
        except (SystemExit, OSError, KeyError, ValueError):
            continue
        if piece in found:
            return found[piece].convert("L")
    return None


def _window_safe(root: Path, slug: str, piece: str, size: tuple[int, int]) -> Image.Image | None:
    """The part of a piece's window that shows on the shoe (its safe area), in the window's own pixels."""
    import numpy as np

    safe = _safe_of(root, slug, piece)
    if safe is None:
        return None
    record = panel_paint._record(root, slug)
    if auto_scene.is_slip_on(root, slug) and piece == "back":
        view = panel_paint.bend_geometry(root, slug)
        inside = np.asarray(safe.crop(view["box"])) > 127
        cols = np.clip(np.round(size[0] - 1 - view["t"][inside]).astype(int), 0, size[0] - 1)
        rows = np.clip(np.round(size[1] - 1 - view["h"][inside]).astype(int), 0, size[1] - 1)
        seen = np.zeros((size[1], size[0]), dtype="uint8")
        seen[rows, cols] = 255
        return Image.fromarray(seen).filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(3))
    crop = safe.crop(panel_paint._box(record, piece))
    if auto_scene.is_slip_on(root, slug) and int(profiles.logo_spots(product_id_of(root, slug))["toe"]["turn"]) % 360 == 180:
        crop = crop.transpose(Image.Transpose.ROTATE_180)     # the toe's window is turned when it is laid on the piece
    return crop if crop.size == size else crop.resize(size)


WINDOW_COLORS = ("#FFD23F", "#3FE0FF", "#FF7AC6", "#8CFF7A")
PIECE_WORDS = {"back": "sides, heel at the right edge", "outside": "outside, heel at the left edge"}   # short: they sit in the window


def window_map(root: Path, slug: str, picture: Path | None = None, wide_in: float | None = None,
               place: dict | None = None) -> dict:
    """One sheet: the whole untiled picture with each piece's window drawn on it, so the customer can say which
    way to slide a piece. With nothing given it shows the recorded choice. It records nothing."""
    pattern = intake.pattern_of(root, slug) or {}
    if picture is None:
        if not pattern.get("untiled"):
            raise SystemExit("No untiled picture is chosen for this shoe. Give --tile <picture> --picture-in <inches>.")
        picture, wide_in = root / pattern["file"], wide_in or pattern["repeat_in"]
        place = {**(pattern.get("place") or {}), **(place or {})}
    if not wide_in:
        raise SystemExit("Give --picture-in: how wide the whole picture would be on the shoe, in inches.")
    art = intake.open_picture(picture).convert("RGB")
    least, deciding = untiled_min_in(root, slug, art.size)
    if not least <= wide_in <= MAX_PICTURE_IN:
        raise SystemExit(f"The width has to be {least + 0.05:.1f} in (the least that covers the {deciding} without repeating) "
                         f"to {MAX_PICTURE_IN:g} in.")
    spots = placed(root, slug, place)
    _px, dpi = catalog_print(root, slug, "right_quarter")
    wide = max(8, round(wide_in * dpi))
    scaled = art.resize((wide, max(8, round(wide * art.height / art.width))), Image.Resampling.LANCZOS)
    canvas = Image.eval(scaled, lambda value: value * 6 // 10)        # dimmed, so the windows stand out
    line = max(4, wide // 400)
    font = scene_mod._font(max(22, wide // 60))
    windows = {}
    for index, (piece, size) in enumerate(untiled_pieces(root, slug).items()):
        left = round((scaled.width - size[0]) * spots[piece][0])
        top = round((scaled.height - size[1]) * spots[piece][1])
        box = (left, top, left + size[0], top + size[1])
        canvas.paste(scaled.crop(box), box[:2])                        # the window at full strength
        windows[piece] = {"place": spots[piece], "box_in": [round(value / dpi, 2) for value in box]}
    draw = ImageDraw.Draw(canvas)
    for index, (piece, size) in enumerate(untiled_pieces(root, slug).items()):
        color = WINDOW_COLORS[index % len(WINDOW_COLORS)]
        left, top = (round(value * dpi) for value in windows[piece]["box_in"][:2])
        seen = _window_safe(root, slug, piece, size)
        if seen is not None:
            light, dark = contact_sheet.dashed_edge(seen, line)
            canvas.paste("#1A1A1A", (left, top), dark)
            canvas.paste(color, (left, top), light)
        draw.rectangle([left, top, left + size[0] - 1, top + size[1] - 1], outline=color, width=line)
        words = f"{index + 1}. {PIECE_WORDS.get(piece, piece)}"
        spot = (left + 3 * line, top + 3 * line)
        draw.text(spot, words, font=font, fill="#FFFFFF", stroke_width=max(2, line // 2), stroke_fill="#1A1A1A")
    title = f"The picture at {wide_in:g} in wide. Solid box: a piece's window. Dashed line: what the shoe shows."
    out = contact_sheet._save(contact_sheet._cell(canvas, title, 1900, 1070), _sheet_path(root, slug, "window-map"))
    return {"sheet": intake._relative(root, out), "picture_in": wide_in, "windows": windows,
            "note": "Each numbered box is one piece's window, bright against the dimmed picture; inside it, the dashed line "
                    "is what the shoe shows, and the rest is under the sole, a seam or the opening. The customer can ask "
                    "for a window to move left, right, up or down: --place piece=across,down, 0 to 1 each way, then "
                    "show the map again. Nothing is recorded here. " + contact_sheet.SHOW_ONCE}


def parse_place(items: list[str] | None) -> dict[str, list[float]]:
    out = {}
    for item in items or []:
        try:
            piece, values = item.split("=")
            out[piece.strip()] = [float(value) for value in values.split(",")]
        except ValueError:
            raise SystemExit("--place is piece=across,down, for example --place toe=0.2,0.5 back=1,0.6.") from None
    return out


def choose(root: Path, slug: str, tile: Path, repeat_in: float, said: str, motifs: dict | None = None,
           untiled: bool = False, place: dict | None = None) -> dict:
    """repeat_in is how wide one repeat is on the shoe. motifs (tile_motifs) lets the record and the brief give the scale.
    untiled: the picture is never repeated, repeat_in is the whole picture's width, and place moves each piece's window."""
    said = " ".join(str(said or "").split())
    if not said:
        raise SystemExit("Give --said: the customer's own words choosing this pattern and its scale. "
                         "If they have not chosen, show them the tile and a scale sheet, and ask.")
    if not untiled and not MIN_REPEAT_IN <= repeat_in <= MAX_REPEAT_IN:
        raise SystemExit(f"One repeat of the tile is that many inches wide on the shoe "
                         f"({MIN_REPEAT_IN:g} to {MAX_REPEAT_IN:g}).")
    if not intake.shoe_of(root, slug):
        raise SystemExit("This design has no shoe recorded yet. Start the design first.")
    art = intake.open_picture(tile).convert("RGB")
    if untiled:
        least, piece = untiled_min_in(root, slug, art.size)
        if not least <= repeat_in <= MAX_PICTURE_IN:
            raise SystemExit(f"The whole picture is that many inches wide on the shoe: {least + 0.05:.1f} (the least that covers "
                             f"the {piece} without repeating) to {MAX_PICTURE_IN:g}.")
        place = placed(root, slug, place)
    elif place:
        raise SystemExit("--place moves a piece's window over an untiled picture. A tile repeats, so it has no window.")
    report = repeat_report(art)
    folder = design_dir(root, slug) / "01-concept" / "pattern"
    folder.mkdir(parents=True, exist_ok=True)
    stem = "".join(ch if ch.isalnum() else "-" for ch in Path(tile).stem.lower()).strip("-") or "tile"
    out = intake._next_file(folder, stem)
    art.save(out, "PNG")
    record = intake.load(root, slug)
    record["pattern"] = {"file": intake._relative(root, out), "from": Path(tile).as_posix(), "pixels": list(art.size),
                         "repeat_in": repeat_in, "said": said[:intake.MAX_ANSWER], "added": date.today().isoformat(),
                         "edges": report}
    if motifs and not untiled:
        record["pattern"].update(scale_in=round(repeat_in / motifs["across"], 4), motifs_across=motifs["across"],
                                 motif=motifs["motif"])
    if untiled:
        record["pattern"].update(untiled=True, place=place)
    intake._save(root, slug, record)
    words = (f"one picture {repeat_in:g} in ({repeat_in * 25.4:.0f} mm) wide, not repeated" if untiled
             else f"{scale_words(repeat_in, motifs)}")
    intake._brief_line(root, slug, "Pattern", f"{Path(tile).name}, {words} on the shoe")
    result = {"pattern": record["pattern"], "still_to_ask": [item for item, _ in intake.missing(root, slug)]}
    if not report["repeats"] and not untiled:
        result["warning"] = ("This tile's edges do not join cleanly: a line will show at every repeat. "
                             "Tell the customer, or use a tile that repeats.")
    stretch = repeat_in * PRINT_DPI / art.width
    if stretch > SOFT_STRETCH:
        result["stretched"] = (f"The tile is {art.width} pixels wide and one repeat is {repeat_in:g} in on the shoe, so it is "
                               f"enlarged {stretch:.1f} times and will print soft. It stays sharp up to about "
                               f"{art.width / PRINT_DPI:.1f} in per repeat. Tell the customer, or ask for a larger picture.")
    return result


PICKER_CELL = (1000, 560)
PICKER_REPEAT_IN = 3.5
MAX_PICKER_TILES = 8
MAY_HIDE = ("The sole covers the bottom edge of the piece, and the laces and the next piece cover part of its front. "
            + contact_sheet.SAFE_LINE)


def _piece(root: Path, slug: str, piece: str | None) -> tuple[str, Image.Image, int]:
    """One piece of this design's shoe, cropped: its name, its mask, and the print file's dpi."""
    product_id = product_id_of(root, slug)
    print_px, dpi = catalog_print(root, slug, "right_quarter")
    masks = {}
    for part in profiles.part_names(product_id):
        masks.update(print_masks("R", print_px, product_id, part))
    piece = piece or next(iter(masks))
    if piece not in masks:
        raise SystemExit(f"The piece is one of: {', '.join(masks)}.")
    mask = masks[piece].convert("L")
    box = mask.getbbox()
    cropped = mask.crop(box)
    safe = _safe_of(root, slug, piece)
    if safe is not None and safe.size == mask.size:
        cropped.info["safe"] = safe.crop(box)        # carried with the mask, so every flat view can draw it
    return piece, cropped, dpi


def _flat(art: Image.Image, size_in: float, dpi: int, mask: Image.Image) -> Image.Image:
    """The tile laid flat on a piece at one size, on a white margin. The whole piece is shown at full strength:
    a paler wash outside the safe area was tried (2026-11-21) and read as a printing fault, since a low-top's
    safe area is a narrow strip."""
    wide = max(8, round(size_in * dpi))
    scaled = art.resize((wide, max(8, round(wide * art.height / art.width))), Image.Resampling.LANCZOS)
    laid = lay(scaled, mask.size, (0, mask.size[1])).convert("RGB")
    pad = max(8, mask.size[0] // 40)                     # a white margin, so the piece's edge is not on the cell's edge
    flat = Image.new("RGB", (mask.size[0] + 2 * pad, mask.size[1] + 2 * pad), "#FFFFFF")
    flat.paste(laid, (pad, pad), mask)
    if mask.info.get("safe") is not None:
        contact_sheet.draw_safe_line(flat, mask.info["safe"], (pad, pad))
    return flat


def _sheet_path(root: Path, slug: str, stem: str) -> Path:
    folder = design_dir(root, slug) / "01-concept" / "pattern"
    folder.mkdir(parents=True, exist_ok=True)
    number = 1
    while (folder / f"{stem}-{number:02d}.jpg").exists():
        number += 1
    return folder / f"{stem}-{number:02d}.jpg"


def _shown_path(root: Path, path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return Path(path).name


def tile_title(tile: Path) -> str:
    words = [word for word in Path(tile).stem.replace("_", "-").split("-") if word]
    return " ".join(word.capitalize() for word in (words[1:] if words[:1] == ["tile"] and len(words) > 1 else words))


MOTIFS_FILE = "tiles.json"
PICKER_SCALE_IN = 1.25


def tile_motifs(tile: Path, across: float | None = None, motif: str | None = None) -> dict | None:
    """How many motifs one repeat of this tile holds across, and what a motif is called: from tiles.json beside the
    tile, or as given. None when nobody has counted, and then the tile has no scale, only a repeat width."""
    found = {}
    record = Path(tile).parent / MOTIFS_FILE
    if record.is_file():
        found = json.loads(record.read_text(encoding="utf-8")).get(Path(tile).name) or {}
    across = across or found.get("across")
    if not across or float(across) <= 0:
        return None
    return {"across": float(across), "motif": str(motif or found.get("motif") or "motif")}


def bring(root: Path, slug: str, tile: Path, name: str, across: float | None = None, motif: str | None = None) -> dict:
    """Take in a tile the customer brings: keep a copy under the name they call it, with its motif count beside it.

    The copy is 01-concept/pattern/tile-<name>.png, and tiles.json beside it holds how many motifs one repeat has
    across and what a motif is called, so `trial` and `choose` take --scale without the count being given again and
    the sheets carry the customer's name for it. Before this a brought tile went in as an inspiration picture, was
    labelled "Inspiration 01" on every sheet, and needed --motifs-across on each command.
    """
    tile = Path(tile)
    if not tile.is_file():
        raise SystemExit(f"There is no file {tile}.")
    words = [word for word in "".join(ch.lower() if ch.isalnum() else " " for ch in name or "").split() if word]
    if not words:
        raise SystemExit("Give --name: what the customer calls this pattern (\"Emerald Garden\").")
    if across is not None and across <= 0:
        raise SystemExit("--motifs-across is how many motifs one repeat of the tile holds across: a number above 0.")
    folder = design_dir(root, slug) / "01-concept" / "pattern"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"tile-{'-'.join(words)}.png"
    if out.exists():
        raise SystemExit(f"{_shown_path(root, out)} is already there. Give the tile another name; nothing was copied.")
    intake.open_picture(tile).save(out, "PNG")     # as every customer picture: a file that is not one is refused
    record = folder / MOTIFS_FILE
    counted = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
    if across:
        counted[out.name] = {"motif": motif or "motif", "across": across}
        record.write_text(json.dumps(counted, indent=2) + "\n", encoding="utf-8")
    shown = _shown_path(root, out)
    return {"tile": shown, "name": tile_title(out), "motifs": counted.get(out.name),
            "next": (f"Apply the content rule to the picture. Then the scale sheet: pattern_shoe.py trial --slug {slug} "
                     f"--tile {shown} " + ("--scale <inches, the width of one motif, up to four>" if across else
                                           "--repeat-in <inches, the width of one whole repeat, up to four>")
                     + f", and after the customer chooses: pattern_shoe.py choose --slug {slug} --tile {shown} "
                     + ("--scale <inches>" if across else "--repeat-in <inches>") + " --said \"<their words>\".")}


def repeat_of(tile: Path, scale_in: float, motifs: dict | None) -> float:
    """The width of one repeat, in inches, for a scale (the width of one motif)."""
    if not motifs:
        raise SystemExit(f"--scale is how wide one motif is on the shoe, and nobody has counted {Path(tile).name}'s motifs. "
                         f"Add it to {MOTIFS_FILE} beside the tile, give --motifs-across N (how many motifs one repeat "
                         "holds across), or give --repeat-in, the width of one whole repeat.")
    return scale_in * motifs["across"]


def scale_words(repeat_in: float, motifs: dict | None) -> str:
    """The scale in the customer's words: 'scale 1.25 (each star 1.25 in, 32 mm, across; one repeat 5 in wide)'."""
    if not motifs:
        return f"one repeat {repeat_in:g} in ({repeat_in * 25.4:.0f} mm) wide"
    scale = repeat_in / motifs["across"]
    return (f"scale {scale:g} (each {motifs['motif']} {scale:g} in, {scale * 25.4:.0f} mm, across; "
            f"one repeat {repeat_in:g} in wide)")


def brand_tiles(root: Path, brand: str) -> list[Path]:
    """A brand's print tiles: brands/<brand>/tile/tile-*.png, without the proofs."""
    folder = root / "brands" / brand / "tile"
    tiles = sorted(path for path in folder.glob("tile-*.png") if not path.stem.endswith("-proof")) if folder.is_dir() else []
    if not tiles:
        raise SystemExit(f"brands/{brand}/tile/ holds no tile-*.png.")
    return tiles


def pick(root: Path, slug: str, tiles: list[Path], repeat_in: float = PICKER_REPEAT_IN, piece: str | None = None,
         scale_in: float | None = None) -> dict:
    """Every tile on offer laid flat on one piece of this shoe, numbered, so the customer chooses the tile from the shoe.
    With scale_in, every tile whose motifs are counted is shown at that scale; the others at repeat_in."""
    sheet, piece, listed = picker_sheet(root, slug, tiles, repeat_in, piece, scale_in)
    if scale_in and all(item.get("scale_in") for item in listed):
        shown = f"Every tile is shown at scale {scale_in:g} (each motif {scale_in:g} in across)"
    elif scale_in and any(item.get("scale_in") for item in listed):
        shown = (f"Tiles with counted motifs are shown at scale {scale_in:g}; the others with one repeat {repeat_in:g} in wide "
                 "(see each tile's entry)")
    else:
        shown = f"Every tile is shown with one repeat {repeat_in:g} in wide"
    out = contact_sheet._save(sheet, _sheet_path(root, slug, "tile-picker"))
    return {"sheet": intake._relative(root, out), "piece": piece, "repeat_in": repeat_in, "tiles": listed,
            "note": shown + ", only to compare them; the scale is chosen next, "
                    "from a scale sheet of the tile they pick. A flat view of the printed piece, not a photo of a shoe. "
                    + MAY_HIDE + " Always say the number and the name. " + contact_sheet.SHOW_ONCE}


def picker_sheet(root: Path, slug: str, tiles: list[Path], repeat_in: float = PICKER_REPEAT_IN,
                 piece: str | None = None, scale_in: float | None = None) -> tuple[Image.Image, str, list[dict]]:
    """The tile picker as a picture, with the piece it shows and the numbered tiles. Writes nothing:
    the collection page draws a brand's picker with this."""
    if not 2 <= len(tiles) <= MAX_PICKER_TILES:
        raise SystemExit(f"The tile picker shows 2 to {MAX_PICKER_TILES} tiles. For one tile, use trial.")
    if not MIN_REPEAT_IN <= repeat_in <= MAX_REPEAT_IN:
        raise SystemExit(f"--repeat-in is how wide one repeat is on the shoe, in inches ({MIN_REPEAT_IN:g} to {MAX_REPEAT_IN:g}).")
    piece, mask, dpi = _piece(root, slug, piece)
    cells, listed = [], []
    for number, tile in enumerate(tiles, 1):
        art = intake.open_picture(tile).convert("RGB")
        title = tile_title(tile)
        motifs = tile_motifs(tile) if scale_in else None
        wide = min(MAX_REPEAT_IN, max(MIN_REPEAT_IN, scale_in * motifs["across"])) if motifs else repeat_in
        cells.append(contact_sheet._cell(_flat(art, wide, dpi, mask), f"{number}. {title}",
                                         PICKER_CELL[0], PICKER_CELL[1]))
        entry = {"number": number, "name": title, "file": _shown_path(root, tile),
                 "repeats": repeat_report(art)["repeats"], "repeat_in": wide}
        if motifs:
            entry.update(scale_in=scale_in, motif=motifs["motif"])
        listed.append(entry)
    return contact_sheet._grid(cells, 1 if len(cells) <= 3 else 2), piece, listed


def trial_untiled(root: Path, slug: str, picture: Path, sizes: list[float], pieces: list[str] | None = None,
                  place: dict | None = None) -> dict:
    """The scale sheet for an untiled picture: each piece as it will print, at each width of the whole picture."""
    if not 1 <= len(sizes) <= 4:
        raise SystemExit("Give one to four widths after --picture-in.")
    art = intake.open_picture(picture).convert("RGB")
    least, deciding = untiled_min_in(root, slug, art.size)
    for size in sizes:
        if not least <= size <= MAX_PICTURE_IN:
            raise SystemExit(f"Each width has to be {least + 0.05:.1f} in (the least that covers the {deciding} without "
                             f"repeating) to {MAX_PICTURE_IN:g} in; one of these is {size:g} in.")
    spots = placed(root, slug, place)
    pieces = pieces or list(spots)
    if any(piece not in spots for piece in pieces):
        raise SystemExit(f"The piece is one of: {', '.join(spots)}.")
    _px, dpi = catalog_print(root, slug, "right_quarter")
    title = tile_title(picture)
    cells = []
    for size in sizes:
        wide = max(8, round(size * dpi))
        scaled = art.resize((wide, max(8, round(wide * art.height / art.width))), Image.Resampling.LANCZOS)
        for piece in pieces:
            share = untiled_pieces(root, slug)[piece][0] / wide
            label = (f"{title}, {size:g} in wide, {piece}: this piece shows about {share * 100:.0f}% of the picture's width"
                     + (", soft" if size * PRINT_DPI / art.width > SOFT_STRETCH else ""))
            cells.append(contact_sheet._cell(_flat_untiled(root, slug, scaled, piece, spots[piece], size), label,
                                             TRIAL_CELL[0], TRIAL_CELL[1]))
    out = contact_sheet._save(contact_sheet._grid(cells, len(pieces)), _sheet_path(root, slug, "scale-trial"))
    return {"sheet": intake._relative(root, out), "pieces": pieces, "picture_in": sizes, "place": spots,
            "least_in": round(least + 0.05, 1), "sharp_up_to_in": round(art.width / PRINT_DPI, 1),
            "note": "The picture is not repeated: each piece shows its own part of it, and a wider picture means larger "
                    "shapes and less of the picture on each piece. The inside of the shoe is the outside mirrored. "
                    "A flat view of the printed pieces, not a photo of a shoe. " + MAY_HIDE + " " + contact_sheet.SHOW_ONCE}


def trial(root: Path, slug: str, tile: Path, sizes: list[float], piece: str | None = None, motifs: dict | None = None) -> dict:
    """The scale sheet: the tile laid flat on one piece at each scale, on one sheet the customer chooses from.
    sizes are repeat widths in inches; with motifs (tile_motifs) each row is labelled by its scale, the motif's width."""
    if not 1 <= len(sizes) <= 4:
        raise SystemExit("Give one to four scales after --scale.")
    for size in sizes:
        if not MIN_REPEAT_IN <= size <= MAX_REPEAT_IN:
            raise SystemExit(f"Each scale has to give a repeat {MIN_REPEAT_IN:g} to {MAX_REPEAT_IN:g} in wide on the shoe; "
                             f"one of these gives {size:g} in.")
    piece, mask, dpi = _piece(root, slug, piece)
    title = tile_title(tile)
    art = intake.open_picture(tile).convert("RGB")
    cells = []
    for size in sizes:
        across = mask.size[0] / dpi / size
        if motifs:
            scale = size / motifs["across"]
            label = (f"{title}, scale {scale:g}: each {motifs['motif']} {scale:g} in ({scale * 25.4:.0f} mm) across, "
                     f"about {across * motifs['across']:.0f} along this piece")
        else:
            label = (f"{title}: one repeat {size:g} in ({size * 25.4:.0f} mm) wide, "
                     f"about {across:.1f} repeats along this piece")
        cells.append(contact_sheet._cell(_flat(art, size, dpi, mask), label,
                                         TRIAL_CELL[0], TRIAL_CELL[1]))
    out = contact_sheet._save(contact_sheet._grid(cells, 1), _sheet_path(root, slug, "scale-trial"))
    result = {"sheet": intake._relative(root, out), "piece": piece, "repeats_in": sizes}
    if motifs:
        result["scales_in"] = [round(size / motifs["across"], 4) for size in sizes]
    return {**result,
            "note": "Call this the scale of the pattern, never its size: the scale is how wide one motif is on the shoe. "
                    "A flat view of the printed piece, not a photo of a shoe. " + MAY_HIDE + " " + contact_sheet.SHOW_ONCE}


# ---------------------------------------------------------------- the build

def lay(tile: Image.Image, size: tuple[int, int], origin: tuple[int, int]) -> Image.Image:
    """Fill a picture with the tile so that a tile corner sits at origin."""
    tw, th = tile.size
    out = Image.new("RGB", size)
    for x in range(origin[0] % tw - tw, size[0], tw):
        for y in range(origin[1] % th - th, size[1], th):
            out.paste(tile, (x, y))
    return out.convert("RGBA")


def scaled_tile(root: Path, pattern: dict, dpi: float) -> Image.Image:
    with Image.open(root / pattern["file"]) as source:
        art = source.convert("RGB")
    wide = max(8, round(pattern["repeat_in"] * dpi))
    return art.resize((wide, max(8, round(wide * art.height / art.width))), Image.Resampling.LANCZOS)


def _plaque(root: Path, slug: str, piece: str, box: tuple[int, int, int, int], print_px: int, ppm: float):
    """The rows of a piece (top, bottom, and which edge carries the line) that a white plaque covers, or None."""
    product_id = product_id_of(root, slug)
    profile = profiles.profile(product_id)
    spot = profile.get("default_logo")
    if not spot or profile["logo_spots"][spot]["piece"] != piece or intake.logo_file(root, slug) is None:
        return None
    zone = board.logo_zone(root, slug, "R", spot, print_px).getbbox()
    if zone is None:
        return None
    tall = box[3] - box[1]
    top, bottom = zone[1] - box[1], zone[3] - box[1]
    margin = round(PLAQUE_MARGIN_MM * ppm)
    if (top + bottom) / 2 <= tall / 2:      # the window is at the top of the piece
        return 0, min(tall, bottom + margin), "bottom"
    return max(0, top - margin), tall, "top"


def build(root: Path, slug: str, iteration: str | None = None) -> dict:
    intake.refuse_build(root, slug)     # the same gate as run_design.py, so a build by hand cannot go around it
    pattern = intake.pattern_of(root, slug)
    if pattern is None:
        raise SystemExit(f"No pattern is chosen for {slug}. Record it first: pattern_shoe.py choose --slug {slug} "
                         "--tile <file> --repeat-in <inches> --said \"<the customer's words>\"")
    iteration = iteration or board.next_iteration(root, slug)
    folder = iteration_dir(root, slug, iteration)
    if any(folder.glob("*_transforms.json")):
        raise SystemExit(f"{iteration} already has scenes. A saved iteration is never overwritten; use the next one.")
    product_id = product_id_of(root, slug)
    main = profiles.main_part(product_id)
    print_px, dpi = catalog_print(root, slug, "right_quarter")
    ppm = print_px / print_mm(print_px, dpi)
    record = panel_paint._record(root, slug)
    tile = scaled_tile(root, pattern, dpi)
    report: dict = {"iteration": iteration, "tile": pattern["file"], "repeat_px": tile.width,
                    "repeat_in": round(tile.width / dpi, 3), "pieces": {}, "warnings": []}
    untiled = bool(pattern.get("untiled"))
    if untiled:
        spots = placed(root, slug, pattern.get("place"))
        report.update(untiled=True, place=spots, picture_in=report.pop("repeat_in"))
        del report["repeat_px"]
    elif not (pattern.get("edges") or {}).get("repeats", True):
        report["warnings"].append("The tile's edges do not join cleanly: a line will show at every repeat.")

    def cut(piece: str) -> Image.Image:
        return untiled_piece(root, slug, tile, piece, spots["outside" if piece == "inside" else piece], pattern["repeat_in"])[0]

    def size_of(box):
        return box[2] - box[0], box[3] - box[1]

    scenes = []
    if auto_scene.is_slip_on(root, slug):
        box = panel_paint._box(record, "toe")
        size = size_of(box)
        view = panel_paint.bend_geometry(root, slug)
        if untiled:
            toe, back = cut("toe"), cut("back")
        else:
            toe = lay(tile, size, (size[0] // 2, 0))
            if int(profiles.logo_spots(product_id)["toe"]["turn"]) % 360 == 180:
                toe = toe.transpose(Image.Transpose.ROTATE_180)    # the toe reads from the front of the shoe
            flat_size = (int(view["t_max"]) + 2, int(view["h_max"]) + 2)
            back = panel_paint.bend_art(lay(tile, flat_size, flat_size), view).convert("RGBA")   # a repeat starts at the heel, on the sole edge
        layers = []
        for piece, art, piece_box in (("toe", toe, box), ("back", back, view["box"])):
            name = f"{piece}-{iteration}"
            file = auto_scene._save_asset(root, slug, name, art)
            layers.append(panel_paint.layer_for(name, file, piece_box, ppm))
            report["pieces"][piece] = {"file": file}
        report["sole_angle_degrees"] = round(view["degrees"], 2)
        if intake.logo_file(root, slug) is not None:
            report["warnings"].append("The logo was not placed: a slip-on has no default logo spot, and no white tab has "
                                      "been tried on one. Ask the customer where it goes and add it on the board.")
        scene = board.blank_scene(root, slug, "R")
        scene["layers"] = layers + scene["layers"]
        scenes.append(scene)
    for part in ([] if scenes else profiles.part_names(product_id)):
        layers = []
        for piece in record["parts"][part]["pieces"]:
            box = panel_paint._box(record, piece)
            size = size_of(box)
            if untiled and part == main and piece in ("outside", "inside"):
                art = cut(piece)
            elif part == main and piece == "outside":
                art = lay(tile, size, (0, size[1]))      # a repeat starts at the bottom heel corner (the left end)
            elif part == main and piece == "inside":
                out_size = size_of(panel_paint._box(record, "outside"))
                art = ImageOps.mirror(lay(tile, out_size, (0, out_size[1])))   # its heel is the right end
                if out_size != size:
                    art = ImageOps.fit(art, size, centering=(1.0, 1.0))
            else:
                rows = _plaque(root, slug, piece, box, print_px, ppm)
                start = rows[1] if rows and rows[2] == "bottom" else 0
                art = cut(piece) if untiled else lay(tile, size, (size[0] // 2, start))   # a repeat starts where the plaque ends
                if rows:
                    top, bottom, edge = rows
                    line = max(1, round(PLAQUE_LINE_MM * ppm))
                    draw = ImageDraw.Draw(art)
                    draw.rectangle([0, top, size[0], bottom], fill="#FFFFFF")
                    color = _line_color(tile)
                    draw.rectangle([0, bottom - line, size[0], bottom] if edge == "bottom" else [0, top, size[0], top + line],
                                   fill=color)
                    report["pieces"][piece] = {"plaque_mm": [round(top / ppm, 1), round(bottom / ppm, 1)]}
            name = f"{piece}-{iteration}"
            file = auto_scene._save_asset(root, slug, name, art)
            layers.append(panel_paint.layer_for(name, file, box, ppm))
            report["pieces"].setdefault(piece, {})["file"] = file
        scene = board.blank_scene(root, slug, "R", part)
        scene["layers"] = layers + scene["layers"]
        scenes.append(scene)
    for scene in scenes:
        scene_mod.export_scene(root, slug, iteration, scene)
    (design_dir(root, slug) / "current-iteration.txt").write_text(iteration, encoding="utf-8")
    report["sheet"] = intake._relative(root, contact_sheet.build_sheet(root, slug, iteration))
    return report


def _line_color(tile: Image.Image) -> str:
    """The tile's most used color that is not near white, for the thin line under the plaque."""
    small = tile.convert("RGB").resize((64, 64), Image.Resampling.BOX).quantize(colors=8).convert("RGB")
    for _, rgb in sorted(small.getcolors(maxcolors=4096), reverse=True):
        if min(rgb) < 200:
            return "#%02X%02X%02X" % rgb
    return "#000000"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("choose", help="Record the customer's tile and its scale on the shoe.")
    one.add_argument("--tile", required=True, help="A seamless tile picture. It is copied, not moved.")
    one.add_argument("--scale", type=float, help="How wide one motif (a star, a rosette) is on the shoe, in inches.")
    one.add_argument("--repeat-in", type=float, help="Instead of --scale: how wide one whole repeat of the tile is, in inches.")
    one.add_argument("--said", required=True, help="The customer's own words choosing the pattern and the scale.")
    zero = commands.add_parser("trial", help="Show the tile on one piece at up to four scales, for the customer to choose.")
    zero.add_argument("--tile", required=True)
    zero.add_argument("--scale", type=float, nargs="+", help="Scales to show: how wide one motif is on the shoe, in inches.")
    zero.add_argument("--repeat-in", type=float, nargs="+", help="Instead of --scale: widths of one whole repeat, in inches.")
    zero.add_argument("--piece", nargs="+", help="outside (the default on a lace-up), inside, tongue, vamp; toe or back on a slip-on. "
                      "An untiled picture takes several, and shows every piece when none is named.")
    two = commands.add_parser("build", help="Lay the tile on every piece, as a new iteration.")
    two.add_argument("--iteration")
    four = commands.add_parser("windows", help="Show where each piece's window falls on an untiled picture. Records nothing.")
    four.add_argument("--tile", help="The picture. Left out: the one recorded for this shoe.")
    four.add_argument("--picture-in", type=float, help="How wide the whole picture would be on the shoe, in inches.")
    four.add_argument("--place", nargs="+", metavar="PIECE=ACROSS,DOWN", help="Try a piece's window somewhere else, 0 to 1 each way.")
    five = commands.add_parser("bring", help="Take in a tile the customer brings: a named copy with its motif count beside it.")
    five.add_argument("--tile", required=True, help="The customer's tile picture.")
    five.add_argument("--name", required=True, help="What the customer calls the pattern. It labels every sheet.")
    five.add_argument("--motifs-across", type=float, help="How many motifs one repeat holds across. Left out: the tile has no scale, only a repeat width.")
    five.add_argument("--motif", help="What one motif is called (star, rosette, flower).")
    three = commands.add_parser("pick", help="Show every tile on offer on one piece, numbered, before the customer chooses a tile.")
    three.add_argument("--brand", help="A brand folder name: every tile in brands/<brand>/tile/.")
    three.add_argument("--tile", nargs="+", help="Tile pictures, when not a brand's whole set.")
    three.add_argument("--scale", type=float, default=PICKER_SCALE_IN, help="One scale for every tile whose motifs are counted: the width of one motif, in inches. Default 1.25.")
    three.add_argument("--repeat-in", type=float, help="Instead of --scale: one repeat width for every tile, in inches. Tiles with no motif count are shown at 3.5.")
    three.add_argument("--piece")
    one.add_argument("--picture-in", type=float, help="With --untiled: how wide the whole picture would be on the shoe, in inches.")
    zero.add_argument("--picture-in", type=float, nargs="+", help="With --untiled: widths of the whole picture to show, in inches.")
    for command in (one, zero):
        command.add_argument("--untiled", action="store_true",
                             help="The picture is one large pattern that is never repeated: each piece shows its own part of it.")
        command.add_argument("--place", nargs="+", metavar="PIECE=ACROSS,DOWN",
                             help="With --untiled: where a piece's window sits in the picture, 0 to 1 each way. "
                                  "Left out, the pieces are spread across the picture.")
        command.add_argument("--motifs-across", type=float,
                             help="How many motifs one repeat of the tile holds across, when tiles.json beside the tile does not say.")
        command.add_argument("--motif", help="What one motif is called (star, rosette, flower), for the labels.")
    for command in commands.choices.values():
        command.add_argument("--slug", required=True)
    args = parser.parse_args(argv)
    root = repo_root()
    if args.command == "bring":
        result = bring(root, args.slug, Path(args.tile), args.name, args.motifs_across, args.motif)
    elif args.command == "windows":
        result = window_map(root, args.slug, Path(args.tile) if args.tile else None, args.picture_in, parse_place(args.place))
    elif args.command == "pick":
        if bool(args.brand) == bool(args.tile):
            raise SystemExit("Give --brand <name> for all of a brand's tiles, or --tile with two or more pictures.")
        tiles = brand_tiles(root, args.brand) if args.brand else [Path(item) for item in args.tile]
        if args.repeat_in:
            result = pick(root, args.slug, tiles, args.repeat_in, args.piece)
        else:
            result = pick(root, args.slug, tiles, PICKER_REPEAT_IN, args.piece, args.scale)
    elif args.command in ("trial", "choose") and args.untiled:
        if args.scale or args.repeat_in or not args.picture_in:
            raise SystemExit("An untiled picture takes --picture-in: how wide the whole picture would be on the shoe, in inches. "
                             "It has no --scale and no --repeat-in, because nothing repeats.")
        if args.command == "trial":
            result = trial_untiled(root, args.slug, Path(args.tile), args.picture_in, args.piece, parse_place(args.place))
        else:
            result = choose(root, args.slug, Path(args.tile), args.picture_in, args.said, None, True, parse_place(args.place))
    elif args.command in ("trial", "choose"):
        if args.picture_in or args.place:
            raise SystemExit("--picture-in and --place go with --untiled.")
        if bool(args.scale) == bool(args.repeat_in):
            raise SystemExit("Give --scale (how wide one motif is on the shoe, in inches), or --repeat-in "
                             "(how wide one whole repeat is) for a tile with no countable motif. Not both.")
        tile = Path(args.tile)
        motifs = tile_motifs(tile, args.motifs_across, args.motif)
        if args.command == "trial":
            widths = [repeat_of(tile, scale, motifs) for scale in args.scale] if args.scale else args.repeat_in
            result = trial(root, args.slug, tile, widths, args.piece[0] if args.piece else None, motifs)
        else:
            width = repeat_of(tile, args.scale, motifs) if args.scale else args.repeat_in
            result = choose(root, args.slug, tile, width, args.said, motifs)
    else:
        result = build(root, args.slug, args.iteration)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
