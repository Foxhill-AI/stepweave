"""Fit a generated painting to one panel, bend a back painting to the sole, and match the back panel's ends at the seams.

A panel painting is a backdrop layer: one picture that fills the toe panel or
the whole back panel, under the movable subjects. Its pixels line up 1:1 with
the print square, so the layer needs no turn. Files are never overwritten.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps, ImageStat

from printful_http import repo_root
from template_record import catalog_print, design_dir, print_masks, print_mm, product_id_of


def _print_size(root: Path, slug: str) -> tuple[int, float]:
    """Print-square pixels and pixels per millimeter, from the design's catalog."""
    print_px, dpi = catalog_print(root, slug)
    return print_px, print_px / print_mm(print_px, dpi)


def _record(root: Path, slug: str) -> dict:
    path = design_dir(root, slug) / "02-template" / "template-record.json"
    if not path.is_file():
        raise SystemExit(f"Missing {path}. Record the template first.")
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["shoes"]["R"] if "shoes" in data else data


def _box(record: dict, panel: str) -> tuple[int, int, int, int]:
    if "parts" in record:
        # A shoe with several print files names its pieces: outside, inside, vamp, tongue.
        pieces = {name: piece for part in record["parts"].values() for name, piece in part["pieces"].items()}
        if panel not in pieces:
            raise SystemExit(f"The panel is one of: {', '.join(pieces)}.")
        x0, y0, x1, y1 = pieces[panel]["box_print"]
        return x0, y0, x1 + 1, y1 + 1
    key = {"toe": "toe_panel", "back": "back_panel"}.get(panel)
    if not key:
        raise SystemExit("The panel is toe or back.")
    x0, y0, x1, y1 = record[key]["box_print"]
    return x0, y0, x1 + 1, y1 + 1


def _new_file(path: Path) -> Path:
    if path.exists():
        raise SystemExit(f"{path.name} already exists. Pick a new name; assets are never overwritten.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def layer_for(name: str, file: str, box: tuple[int, int, int, int], ppm: float) -> dict:
    """The backdrop layer that puts a fitted painting exactly on its panel."""
    x0, y0, x1, y1 = box
    return {
        "name": name,
        "kind": "image",
        "file": file,
        "backdrop": True,
        "x": round(x0 / ppm, 3),
        "y": round(y0 / ppm, 3),
        "width": round((x1 - x0) / ppm, 3),
        "height": round((y1 - y0) / ppm, 3),
        "scale": 1,
        "rotation": 0,
        "flip": False,
        "visible": True,
        "locked": False,
    }


def fit(root: Path, slug: str, panel: str, image: Path, name: str, turn: int = 0,
        focus: tuple[float, float] = (0.5, 0.5), mirror: bool = False, scale: float = 1.0,
        shift_mm: float = 0.0) -> dict:
    """Crop the painting to the panel's shape, at print size. The toe usually takes turn 180.

    scale below 1 shrinks the whole painting inside the panel, so more of it shows when the panel
    wraps round the foot. The rest of the panel is filled with the painting's own border color and
    the painting's edges fade into it, so the panel is still covered edge to edge. shift_mm moves the
    shrunken painting down the file (toward the throat for a toe turned 180)."""
    record = _record(root, slug)
    box = _box(record, panel)
    size = (box[2] - box[0], box[3] - box[1])
    with Image.open(image) as source:
        art = source.convert("RGBA")
    if mirror:
        art = ImageOps.mirror(art)
    if turn:
        art = art.rotate(turn, expand=True, resample=Image.Resampling.BICUBIC)
    if scale < 1:
        if not 0.3 <= scale < 1:
            raise SystemExit("scale is between 0.3 and 1.")
        side = int(min(size) * scale)
        small = ImageOps.fit(art, (side, side), Image.Resampling.LANCZOS, centering=focus)
        rgb = art.convert("RGB")
        # The ground is the painting's sky: the lighter 40% of its border pixels, so dark clouds touching
        # the border do not darken the fill.
        strips = [rgb.crop((0, 0, rgb.width, 6)), rgb.crop((0, rgb.height - 6, rgb.width, rgb.height)),
                  rgb.crop((0, 0, 6, rgb.height)), rgb.crop((rgb.width - 6, 0, rgb.width, rgb.height))]
        pixels = sorted((px for strip in strips for px in strip.getdata()), key=sum)
        light = pixels[int(len(pixels) * 0.6):]
        ground = tuple(round(sum(px[i] for px in light) / len(light)) for i in range(3))
        fade = max(2, int(side * 0.06))
        fill = Image.new("L", (side, side), 0)
        fill.paste(255, (fade, fade, side - fade, side - fade))
        fill = fill.filter(ImageFilter.GaussianBlur(fade / 2))
        dy = round(shift_mm * _print_size(root, slug)[1])
        canvas = Image.new("RGBA", size, ground + (255,))
        canvas.paste(small, ((size[0] - side) // 2, (size[1] - side) // 2 + dy), fill)
        art = canvas
    else:
        art = ImageOps.fit(art, size, Image.Resampling.LANCZOS, centering=focus)
    out = _new_file(design_dir(root, slug) / "assets" / f"{name}.png")
    art.save(out, "PNG")
    return layer_for(name, out.resolve().relative_to(root.resolve()).as_posix(), box, _print_size(root, slug)[1])


def sole_angle(back_mask: Image.Image, box: tuple[int, int, int, int], notch_x: int) -> float:
    """How steeply the back panel's sole edge tilts, in degrees, measured from the guide's own shape.

    The sole edge is a shallow V with the heel notch at the bottom. Each side is nearly straight. The
    ends and the rounded notch are left out of the fit, and the two sides are averaged."""
    import math

    import numpy as np

    mask = np.asarray(back_mask.crop(box)) > 127
    notch = notch_x - box[0]
    bottom = {}
    for x in range(mask.shape[1]):
        rows = np.flatnonzero(mask[:, x])
        if len(rows):
            bottom[x] = int(rows.max())
    left_half, right_half = notch, mask.shape[1] - notch
    windows = (
        range(int(0.15 * left_half), int(0.85 * left_half)),
        range(notch + int(0.15 * right_half), notch + int(0.85 * right_half)),
    )
    angles = []
    for window in windows:
        xs = [x for x in window if x in bottom]
        if len(xs) < 50:
            continue
        slope = np.polyfit(xs, [bottom[x] for x in xs], 1)[0]
        angles.append(abs(math.degrees(math.atan(slope))))
    if not angles:
        raise SystemExit("Could not measure the sole edge from the back panel's shape.")
    return sum(angles) / len(angles)


def bend_geometry(root: Path, slug: str, angle: float | None = None) -> dict:
    """Where every pixel of a slip-on's back panel sits once the shoe is sewn.

    `t` is the distance along the sole away from the heel and `h` the height above the sole edge, both in
    print pixels, for each pixel of the back panel's box. `t_max` and `h_max` are the largest of each on
    the piece: the size of the picture one half of the panel shows. The two halves mirror at the heel."""
    import math

    import numpy as np

    record = _record(root, slug)
    if "parts" in record:
        raise SystemExit("bend is for a slip-on's back panel. A lace-up's pieces are painted as they are.")
    print_px, ppm = _print_size(root, slug)
    box = _box(record, "back")
    notch = record["sole_edge"]["heel_notch_print"]
    masks = print_masks("R", print_px, product_id_of(root, slug))
    degrees = sole_angle(masks["back"], box, int(notch[0])) if angle is None else float(angle)
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    ys, xs = np.mgrid[box[1]:box[3], box[0]:box[2]].astype(float)
    dx, dy = xs - notch[0], ys - notch[1]
    left = dx < 0
    wx_l, wy_l = c * dx + s * dy, -s * dx + c * dy  # left half: turned clockwise
    wx_r, wy_r = c * dx - s * dy, s * dx + c * dy  # right half: turned counter-clockwise
    t = np.abs(np.where(left, -wx_l, wx_r))  # distance along the sole, away from the heel
    h = np.where(left, -wy_l, -wy_r)  # height above the sole edge
    cover = np.asarray(masks["back"].crop(box)) > 127
    return {"box": box, "notch": notch, "degrees": degrees, "ppm": ppm, "t": t, "h": h, "cover": cover,
            "t_max": float(t[cover].max()), "h_max": float(h[cover].max())}


def bend_art(art: Image.Image, geometry: dict) -> Image.Image:
    """Lay a picture on the back panel, bent to the sole. Its right edge lands on the heel and its bottom on the sole edge."""
    import numpy as np

    t, h = geometry["t"], geometry["h"]
    art = art.convert("RGB")
    zoom = max(geometry["t_max"] / art.width, geometry["h_max"] / art.height, 1e-6)  # picture pixels to print pixels
    scaled = art.resize((max(1, round(art.width * zoom)), max(1, round(art.height * zoom))), Image.Resampling.LANCZOS)
    src = np.asarray(scaled).astype(float)
    col = np.clip(src.shape[1] - 1 - t, 0, src.shape[1] - 1)
    row = np.clip(src.shape[0] - 1 - h, 0, src.shape[0] - 1)
    c0, r0 = np.floor(col).astype(int), np.floor(row).astype(int)
    c1, r1 = np.minimum(c0 + 1, src.shape[1] - 1), np.minimum(r0 + 1, src.shape[0] - 1)
    fc, fr = (col - c0)[..., None], (row - r0)[..., None]
    out = (src[r0, c0] * (1 - fc) * (1 - fr) + src[r0, c1] * fc * (1 - fr)
           + src[r1, c0] * (1 - fc) * fr + src[r1, c1] * fc * fr)
    return Image.fromarray(out.clip(0, 255).astype("uint8"))


def bend(root: Path, slug: str, image: Path, name: str, center: str = "right", angle: float | None = None) -> dict:
    """Make the back painting for a slip-on so it looks right once the shoe is sewn.

    The back panel is cut with its sole edge in a shallow V: from the heel notch each side rises
    toward its end. Flat art laid on it tips by that slope on the finished shoe, so clouds slant and
    things that should fall straight down lean. This turns each half of the art to follow its half of
    the edge (the left half clockwise, the right half counter-clockwise, by the measured slope) so the
    art sits parallel to the sole. The two halves mirror each other at the heel, so there is no jump
    where they meet. `center` says which edge of the picture lands on the heel.

    The result is fitted to the back panel's size, like fit. Run seams on it afterward."""
    if center not in ("left", "right"):
        raise SystemExit("center is left or right.")
    geometry = bend_geometry(root, slug, angle)
    with Image.open(image) as source:
        art = source.convert("RGB")
    if center == "left":
        art = ImageOps.mirror(art)  # the right edge of the working picture is the heel
    path = _new_file(design_dir(root, slug) / "assets" / f"{name}.png")
    bend_art(art, geometry).save(path, "PNG")
    layer = layer_for(name, path.resolve().relative_to(root.resolve()).as_posix(), geometry["box"], geometry["ppm"])
    return {"sole_angle_degrees": round(geometry["degrees"], 2), "heel_notch": geometry["notch"], "layer": layer}


def _edge_strip(mask: Image.Image, side: str, band: int) -> Image.Image:
    """The part of a panel mask within band pixels of its left or right edge, row by row."""
    width, height = mask.size
    strip = Image.new("L", mask.size, 0)
    pixels = mask.load()
    out = strip.load()
    for y in range(height):
        xs = [x for x in range(0, width, 2) if pixels[x, y] >= 128]
        if not xs:
            continue
        if side == "left":
            start = xs[0]
            for x in range(start, min(width, start + band)):
                out[x, y] = 255 if pixels[x, y] >= 128 else 0
        else:
            end = xs[-1]
            for x in range(max(0, end - band), end + 1):
                out[x, y] = 255 if pixels[x, y] >= 128 else 0
    return strip


def seam_color(toe_art: Image.Image, toe_mask: Image.Image, band: int) -> tuple[int, int, int]:
    """The average color along both side edges of the toe panel."""
    strips = Image.new("L", toe_mask.size, 0)
    strips.paste(255, mask=_edge_strip(toe_mask, "left", band))
    strips.paste(255, mask=_edge_strip(toe_mask, "right", band))
    mean = ImageStat.Stat(toe_art.convert("RGB"), strips).mean
    return tuple(round(value) for value in mean[:3])


def blend_ends(back_art: Image.Image, color: tuple[int, int, int], band: int) -> Image.Image:
    """Fade both ends of the back painting toward the seam color over band pixels."""
    width, height = back_art.size
    ramp = Image.new("L", (width, 1), 0)
    for x in range(width):
        distance = min(x, width - 1 - x)
        ramp.putpixel((x, 0), max(0, round(255 * (1 - distance / band))) if distance < band else 0)
    ramp = ramp.resize((width, height)).filter(ImageFilter.GaussianBlur(2))
    flat = Image.new("RGBA", (width, height), color + (255,))
    blended = Image.composite(flat, back_art, ramp)
    blended.putalpha(back_art.getchannel("A"))
    return blended


def seams(root: Path, slug: str, toe_file: Path, back_file: Path, name: str, band_mm: float = 18) -> dict:
    """Write a new back painting whose ends match the toe panel's side color."""
    record = _record(root, slug)
    if "parts" in record:
        raise SystemExit(
            "seams matches a slip-on's back panel to its toe panel. A lace-up's pieces meet under "
            "stitching, so paint each piece and keep what crosses a seam bold and simple."
        )
    print_px, ppm = _print_size(root, slug)
    band = max(4, round(band_mm * ppm))
    masks = print_masks("R", print_px, product_id_of(root, slug))
    toe_box, back_box = _box(record, "toe"), _box(record, "back")
    with Image.open(toe_file) as toe, Image.open(back_file) as back:
        toe_art, back_art = toe.convert("RGBA"), back.convert("RGBA")
    if toe_art.size != (toe_box[2] - toe_box[0], toe_box[3] - toe_box[1]):
        raise SystemExit(f"{toe_file.name} is not fitted to the toe panel. Run fit first.")
    if back_art.size != (back_box[2] - back_box[0], back_box[3] - back_box[1]):
        raise SystemExit(f"{back_file.name} is not fitted to the back panel. Run fit first.")
    toe_mask = masks["toe"].crop(toe_box)
    color = seam_color(toe_art, toe_mask, max(4, round(6 * ppm)))
    out = _new_file(design_dir(root, slug) / "assets" / f"{name}.png")
    blend_ends(back_art, color, band).save(out, "PNG")
    layer = layer_for(name, out.resolve().relative_to(root.resolve()).as_posix(), back_box, ppm)
    return {"seam_color": "#%02X%02X%02X" % color, "layer": layer}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("fit", help="Fit a painting to one piece of the shoe.")
    one.add_argument("--slug", required=True)
    one.add_argument("--panel", required=True,
                     help="Slip-on: toe or back. Lace-up: outside, inside, vamp, or tongue.")
    one.add_argument("--image", required=True)
    one.add_argument("--name", required=True, help="Asset and layer name, lowercase-hyphens.")
    one.add_argument("--turn", type=int, default=0, help="Degrees counterclockwise. The toe reads from the front at 180.")
    one.add_argument("--focus", type=float, nargs=2, default=(0.5, 0.5), metavar=("X", "Y"),
                     help="Which part of the painting to keep when cropping, 0 to 1.")
    one.add_argument("--mirror", action="store_true", help="Flip the painting left to right first.")
    one.add_argument("--scale", type=float, default=1.0,
                     help="Shrink the painting inside the panel (0.3 to 1) so more of it shows; the rest is its border color.")
    one.add_argument("--shift-mm", type=float, default=0.0,
                     help="With --scale: move the shrunken painting down the file by this many millimeters.")
    bnd = sub.add_parser("bend", help="Make a slip-on's back painting so it sits parallel to the sole once sewn.")
    bnd.add_argument("--slug", required=True)
    bnd.add_argument("--image", required=True)
    bnd.add_argument("--name", required=True)
    bnd.add_argument("--center", choices=("left", "right"), default="right",
                     help="Which edge of the picture lands on the heel. The halves mirror there.")
    bnd.add_argument("--angle", type=float, default=None, help="Override the measured sole slope, in degrees.")
    two = sub.add_parser("seams", help="Match the back painting's ends to the toe panel's side color.")
    two.add_argument("--slug", required=True)
    two.add_argument("--toe", required=True)
    two.add_argument("--back", required=True)
    two.add_argument("--name", required=True)
    two.add_argument("--band-mm", type=float, default=18)
    args = parser.parse_args(argv)
    root = repo_root()
    design = design_dir(root, args.slug).resolve()

    def _under_design(raw: str) -> Path:
        path = Path(raw)
        path = path if path.is_absolute() else root / path
        path = path.resolve()
        if design not in path.parents and path != design:
            raise SystemExit(f"{path.name} must live under the design folder.")
        return path

    if args.command == "fit":
        result = fit(
            root,
            args.slug,
            args.panel,
            _under_design(args.image),
            args.name,
            args.turn,
            tuple(args.focus),
            args.mirror,
            args.scale,
            args.shift_mm,
        )
    elif args.command == "bend":
        result = bend(root, args.slug, _under_design(args.image), args.name, args.center, args.angle)
    else:
        result = seams(
            root,
            args.slug,
            _under_design(args.toe),
            _under_design(args.back),
            args.name,
            args.band_mm,
        )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
