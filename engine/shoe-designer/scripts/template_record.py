"""Measure the Printful slip-on guides and write one design's template folder.

Panel outlines come from the transparent regions on the saved guides.
The guides do not label which back-panel half is the outside of the foot.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

import profiles

SKILL_DIR = Path(__file__).resolve().parents[1]
GUIDE_DIR = SKILL_DIR / "templates"
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
ITERATION = re.compile(r"it[0-9]{3}")
# Per-shoe data lives in profiles.py. PRODUCTS is the same table under its older name.
PRODUCTS = profiles.PROFILES
FONT_CANDIDATES = (
    Path(r"C:\Windows\Fonts\arialbd.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/Library/Fonts/Arial Bold.ttf"),
)


def guides_for(product_id: int, part: str | None = None) -> tuple[dict, Path]:
    """The saved guides for one print file of a shoe, from its profile. No part means the main one."""
    product = profiles.profile(product_id)
    return profiles.part(product_id, part)["guides"], SKILL_DIR / product["guides_dir"]


def role_for(product_id: int, shoe: str, part: str | None = None) -> str:
    """The catalog role of one print file, such as right_quarter or left_tongue."""
    guides, _ = guides_for(product_id, part)
    if shoe not in guides:
        raise SystemExit("The shoe is R or L.")
    return guides[shoe]["role"]


def product_id_of(root: Path, slug: str) -> int:
    """The shoe recorded for this design. A design with no catalog has no shoe yet."""
    path = design_dir(root, slug) / "02-template" / "catalog.json"
    if not path.is_file():
        raise SystemExit(
            f"Missing {path}. Run catalog.py --slug {slug} --style <style> --cut <cut> first."
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    return catalog_product_id(data)


def catalog_product_id(catalog: dict) -> int:
    """The product a catalog names. Stops when it names none, or one this skill does not build."""
    product_id = catalog.get("product_id")
    if product_id is None:
        raise SystemExit("The catalog names no product. Run catalog.py again.")
    profiles.profile(product_id)
    return int(product_id)


def catalog_print(root: Path, slug: str, role: str = "right_quarter") -> tuple[int, int]:
    """Print-file pixels (one side of the square) and dpi for one role, from the design's catalog."""
    path = design_dir(root, slug) / "02-template" / "catalog.json"
    if not path.is_file():
        raise SystemExit(
            f"Missing {path}. Run catalog.py --slug {slug} --style <style> --cut <cut> before exporting."
        )
    catalog = json.loads(path.read_text(encoding="utf-8"))
    return _shoe_print_px(catalog, role), int(catalog["placements"][role].get("dpi") or 150)


def print_mm(print_px: int, dpi: int) -> float:
    """The print square's side in millimeters."""
    return print_px / dpi * 25.4


def design_dir(root: Path, slug: str) -> Path:
    if not SLUG.fullmatch(slug or ""):
        raise SystemExit(
            "The design slug must be lowercase letters, numbers, and hyphens."
        )
    designs = (root / "designs").resolve()
    folder = (designs / slug).resolve()
    if folder.parent != designs:
        raise SystemExit("The design slug must stay inside designs/.")
    return folder


def iteration_dir(root: Path, slug: str, iteration: str) -> Path:
    if not ITERATION.fullmatch(iteration or ""):
        raise SystemExit("The iteration must look like it001.")
    return design_dir(root, slug) / "03-iterations" / iteration


def require_shoe_roles(mapped: dict, keys: list[str], roles=("left_quarter", "right_quarter")) -> None:
    """Stop when a print file the shoe needs is missing or claimed twice. Do not invent one."""
    missing = [role for role in sorted(roles) if mapped["roles"][role] is None]
    if mapped["conflicts"] or missing:
        report = {
            "error": "Could not map Printful placements onto the left and right shoes.",
            "missing": missing,
            "conflicts": mapped["conflicts"],
            "unmapped": mapped["unmapped"],
            "raw_placement_keys": keys,
        }
        raise SystemExit(json.dumps(report, indent=2))


def require_pixel_size(spec: dict | None, key: str) -> dict:
    if spec is None:
        raise SystemExit(
            f"No pixel size for placement {key}. Refusing to invent print-file dimensions."
        )
    width = spec.get("width")
    height = spec.get("height")
    if width is None or height is None:
        raise SystemExit(
            f"No pixel size for placement {key}. Refusing to invent print-file dimensions."
        )
    return spec


def _font(size: int) -> ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def _row_counts(mask: Image.Image) -> list[int]:
    data = mask.tobytes()
    width, height = mask.size
    return [data[y * width : (y + 1) * width].count(255) for y in range(height)]


def _close(mask: Image.Image) -> Image.Image:
    return mask.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5))


def open_guide(path: Path, spec: dict | None = None) -> Image.Image:
    """A saved guide as RGBA, cut down to its print area.

    Most guides are the print square. A guide whose print area is inset names it in its
    profile as `crop`: left, top, and side, in the 3000-unit template Printful describes.
    """
    if not path.is_file():
        raise SystemExit(f"Missing the upper guide {path.name}.")
    template = Image.open(path).convert("RGBA")
    crop = (spec or {}).get("crop")
    if crop:
        unit = template.size[0] / 3000
        left, top, side = (round(value * unit) for value in crop)
        template = template.crop((left, top, left + side, top + side))
    return template


def guide_pieces(template: Image.Image, product_id: int, part: str | None = None) -> list[Image.Image]:
    """The piece masks on one guide, top to bottom, at the guide's own size."""
    spec = profiles.part(product_id, part)
    mask = _piece_mask(template)
    if profiles.profile(product_id)["safe_line"] == "black-dots":
        # Stitch lines, and the laces drawn over a tongue, are guide marks, not gaps in the print.
        # Close them first: laces cut a tongue into bands that would read as separate pieces.
        steps = max(2, round(spec.get("close_lines", 10 / 3000) * template.size[0]))
        mask = _close_lines(mask, steps)
        if spec.get("close_notches"):
            mask = _close_notches(mask, max(2, round(spec["close_notches"] * template.size[0])))
    return list(_split_pieces(mask, len(spec["pieces"])))


def _close_notches(mask: Image.Image, reach: int) -> Image.Image:
    """Fill the nicks that laces and eyelets leave in a piece's side edges.

    Each row is widened to the rows within `reach` above and below it, then narrowed back,
    so a nick shorter than twice the reach closes and the outline itself stays put.
    """
    grown = mask
    for step in range(1, reach + 1):
        grown = ImageChops.lighter(grown, ImageChops.lighter(_shift(mask, step), _shift(mask, -step)))
    shrunk = grown
    for step in range(1, reach + 1):
        shrunk = ImageChops.darker(shrunk, ImageChops.darker(_shift(grown, step, 255), _shift(grown, -step, 255)))
    return ImageChops.lighter(shrunk, mask)


def _shift(mask: Image.Image, rows: int, fill: int = 0) -> Image.Image:
    moved = Image.new("L", mask.size, fill)
    moved.paste(mask, (0, rows))
    return moved


def _split_pieces(mask: Image.Image, count: int = 2) -> tuple[Image.Image, ...]:
    width, _height = mask.size
    counts = _row_counts(mask)
    threshold = max(40, int(width * 0.02))
    runs: list[tuple[int, int, int]] = []
    start = None
    total = 0
    for y, row in enumerate(counts + [0]):
        if row > threshold:
            if start is None:
                start = y
                total = 0
            total += row
        elif start is not None:
            runs.append((total, start, y - 1))
            start = None
    runs.sort(reverse=True)
    if len(runs) < count:
        raise SystemExit(
            "The shoe template does not have a front piece and a back piece."
            if count == 2
            else f"The shoe template does not have {count} piece(s)."
        )
    chosen = sorted(runs[:count], key=lambda item: item[1])
    pieces = []
    for _, y0, y1 in chosen:
        piece = Image.new("L", mask.size, 0)
        piece.paste(mask.crop((0, y0, width, y1 + 1)), (0, y0))
        pieces.append(_close(piece))
    return tuple(pieces)


def _piece_mask(template: Image.Image) -> Image.Image:
    alpha = template.getchannel("A")
    return alpha.point(lambda value: 255 if value < 128 else 0)


def _spans(mask: Image.Image) -> list[tuple[int, int, int]]:
    width, height = mask.size
    data = mask.tobytes()
    spans = []
    for x in range(width):
        top = None
        bottom = None
        for y in range(height):
            if data[y * width + x] >= 128:
                if top is None:
                    top = y
                bottom = y
        if top is not None and bottom is not None:
            spans.append((x, top, bottom))
    if not spans:
        raise SystemExit("A guide piece has no pixels.")
    return spans


def _end_box(spans: list[tuple[int, int, int]], side: str) -> list[int]:
    anchor = spans[0][0] if side == "left" else spans[-1][0]
    chosen = [span for span in spans if abs(span[0] - anchor) <= 12]
    xs = [span[0] for span in chosen]
    tops = [span[1] for span in chosen]
    bottoms = [span[2] for span in chosen]
    return [min(xs), min(tops), max(xs), max(bottoms)]


def _scale_box(box: list[int] | tuple[int, ...], source: int, size: int) -> list[int]:
    factor = size / source
    return [round(edge * factor) for edge in box]


def _scale_point(point: tuple[int, int], source: int, size: int) -> list[int]:
    factor = size / source
    return [round(point[0] * factor), round(point[1] * factor)]


_MASK_CACHE: dict[tuple[str, int], dict[str, Image.Image]] = {}


def print_masks(shoe: str, print_px: int, product_id: int, part: str | None = None) -> dict[str, Image.Image]:
    """One mask per piece at print-file size, from the saved guide for that print file. Named by the profile."""
    guides, guide_dir = guides_for(product_id, part)
    if shoe not in guides:
        raise SystemExit("Finish the right shoe first.")
    part = part or profiles.main_part(product_id)
    key = (int(product_id), shoe, print_px, part)
    if key in _MASK_CACHE:
        return _MASK_CACHE[key]
    path = guide_dir / guides[shoe]["file"]
    template = open_guide(path, profiles.part(product_id, part))
    size = (print_px, print_px)
    names = profiles.part(product_id, part)["pieces"]
    pieces = guide_pieces(template, product_id, part)
    masks = {
        name: piece.resize(size, Image.Resampling.NEAREST)
        for name, piece in zip(names, pieces)
    }
    _MASK_CACHE[key] = masks
    return masks


def deepest_point(mask: Image.Image) -> tuple[int, int]:
    """A pixel far from every edge of the mask, found by shrinking it."""
    factor = 4
    small = mask.resize((max(1, mask.width // factor), max(1, mask.height // factor)), Image.Resampling.NEAREST)
    last = small
    while small.getbbox() is not None:
        last = small
        small = small.filter(ImageFilter.MinFilter(3))
    box = last.getbbox()
    if box is None:
        raise SystemExit("A guide piece has no pixels.")
    pixels = last.load()
    middle = (box[1] + box[3]) // 2
    for y in [middle] + list(range(box[1], box[3])):
        for x in range(box[0], box[2]):
            if pixels[x, y]:
                return x * factor + factor // 2, y * factor + factor // 2
    raise SystemExit("A guide piece has no pixels.")


_SAFE_CACHE: dict[tuple[str, int], dict[str, Image.Image]] = {}


def _close_lines(piece: Image.Image, steps: int) -> Image.Image:
    """Fill thin lines drawn across a piece. Small filters, repeated, stay fast on a full-size guide."""
    for _ in range(steps):
        piece = piece.filter(ImageFilter.MaxFilter(3))
    for _ in range(steps):
        piece = piece.filter(ImageFilter.MinFilter(3))
    return piece


def _solid(piece: Image.Image, reach: int = 9) -> Image.Image:
    """The piece with the lines drawn across it filled in."""
    # A stitch line that runs to the rim is an open channel. Close it before filling holes.
    piece = piece.filter(ImageFilter.MaxFilter(reach)).filter(ImageFilter.MinFilter(reach))
    outside = Image.new("L", (piece.width + 2, piece.height + 2), 0)
    outside.paste(piece, (1, 1))
    ImageDraw.floodfill(outside, (0, 0), 128)
    return outside.point(lambda value: 0 if value == 128 else 255).crop((1, 1, piece.width + 1, piece.height + 1))


def _dotted_safe_areas(template: Image.Image, pieces: dict, insets_px: dict, work: int) -> dict:
    """Safe areas on a guide whose pieces are crossed by stitch lines.

    Every drawn line is a wall. The piece is flooded from its rim, and stitch lines
    run to the rim, so the flood reaches everything except what the dotted line
    encloses. A piece with no dotted line takes an inset, when its profile gives one.
    """
    small = template.resize((work, work), Image.Resampling.LANCZOS)
    wall = small.getchannel("A").point(lambda value: 255 if value > 40 else 0).filter(ImageFilter.MaxFilter(3))
    areas = {}
    for name, piece in pieces.items():
        piece = _solid(piece.resize((work, work), Image.Resampling.NEAREST))
        if name in insets_px:
            region = piece
            for _ in range(max(1, round(insets_px[name] / 2))):
                region = region.filter(ImageFilter.MinFilter(5))
        else:
            core = piece.filter(ImageFilter.MinFilter(9))
            reach = ImageChops.multiply(core, ImageChops.invert(wall)).point(lambda value: 128 if value else 0)
            rim = ImageChops.subtract(core, core.filter(ImageFilter.MinFilter(3)))
            box = rim.getbbox()
            pixels = rim.load()
            for y in range(box[1], box[3]):
                for x in range(box[0], box[2]):
                    if pixels[x, y] and reach.getpixel((x, y)) == 128:
                        ImageDraw.floodfill(reach, (x, y), 255)
            enclosed = reach.point(lambda value: 255 if value == 128 else 0)
            # Close the stitch lines that cross the safe area, without growing past the dotted line.
            closed = enclosed.filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.MinFilter(15))
            region = ImageChops.multiply(closed, piece)
        share = region.histogram()[255] / max(1, piece.histogram()[255])
        if not 0.1 <= share <= 0.9:
            raise SystemExit(f"The dotted safe line on the {name} piece did not close. Refusing to guess it.")
        areas[name] = region
    return areas


def safe_masks(shoe: str, print_px: int, product_id: int, part: str | None = None) -> dict[str, Image.Image]:
    """The safe print areas inside the dotted lines on the saved guide, at print-file size."""
    guides, guide_dir = guides_for(product_id, part)
    if shoe not in guides:
        raise SystemExit("Finish the right shoe first.")
    part = part or profiles.main_part(product_id)
    key = (int(product_id), shoe, print_px, part)
    if key in _SAFE_CACHE:
        return _SAFE_CACHE[key]
    path = guide_dir / guides[shoe]["file"]
    if not path.is_file():
        raise SystemExit(f"Missing the upper guide {path.name}.")
    template = open_guide(path, profiles.part(product_id, part))
    names = profiles.part(product_id, part)["pieces"]
    product = profiles.profile(product_id)
    work = 1000
    if product["safe_line"] == "black-dots":
        pieces = dict(zip(names, guide_pieces(template, product_id, part)))
        # Millimeters scale by the real print square, whatever size the masks are asked for.
        side_mm = product["print_side_mm"]
        insets = {
            name: mm * work / side_mm
            for name, mm in (product.get("safe_inset_mm") or {}).items()
            if name in pieces
        }
        printed = print_masks(shoe, print_px, product_id, part)
        masks = {
            name: ImageChops.multiply(region.resize((print_px, print_px), Image.Resampling.NEAREST), printed[name])
            for name, region in _dotted_safe_areas(template, pieces, insets, work).items()
        }
        _SAFE_CACHE[key] = masks
        return masks
    pieces = dict(zip(names, _split_pieces(_piece_mask(template))))
    small = template.resize((work, work), Image.Resampling.LANCZOS)
    dark = small.convert("L").point(lambda value: 255 if value < 170 else 0)
    dark = ImageChops.multiply(dark, small.getchannel("A").point(lambda value: 255 if value > 60 else 0))
    barrier = dark.filter(ImageFilter.MaxFilter(7))
    masks = {}
    for name, piece in pieces.items():
        piece = piece.resize((work, work), Image.Resampling.NEAREST)
        free = ImageChops.multiply(piece, ImageChops.invert(barrier)).point(lambda value: 128 if value else 0)
        seed = deepest_point(piece)
        if free.getpixel(seed) != 128:
            raise SystemExit(f"Could not find the safe area of the {name} panel on the guide.")
        ImageDraw.floodfill(free, seed, 255)
        region = free.point(lambda value: 255 if value == 255 else 0).filter(ImageFilter.MaxFilter(7))
        region = ImageChops.multiply(region, piece)
        share = region.histogram()[255] / max(1, piece.histogram()[255])
        if not 0.15 <= share <= 0.9:
            raise SystemExit(f"The dotted safe line on the {name} panel did not close. Refusing to guess it.")
        masks[name] = region.resize((print_px, print_px), Image.Resampling.NEAREST)
    # Resizing can push the safe area a pixel or two past the piece's edge. It never prints there.
    printed = print_masks(shoe, print_px, product_id, part)
    masks = {name: ImageChops.multiply(mask, printed[name]) for name, mask in masks.items()}
    _SAFE_CACHE[key] = masks
    return masks


def measure_guide(path: Path, print_px: int) -> dict:
    if not path.is_file():
        raise SystemExit(f"Missing the upper guide {path.name}.")
    template = Image.open(path).convert("RGBA")
    source = template.size[0]
    if template.size[1] != source:
        raise SystemExit(f"{path.name} is not square. Refusing to invent a fit.")
    toe, back = _split_pieces(_piece_mask(template))
    toe_box = list(toe.getbbox() or ())
    back_box = list(back.getbbox() or ())
    if len(toe_box) != 4 or len(back_box) != 4:
        raise SystemExit(f"{path.name} is missing a toe panel or a back panel.")
    if toe_box[1] >= back_box[1]:
        raise SystemExit(
            "The upper guide does not place the toe panel above the back panel."
        )
    spans = _spans(back)
    left_end = _end_box(spans, "left")
    right_end = _end_box(spans, "right")
    notch_y = max(span[2] for span in spans)
    notch_xs = [span[0] for span in spans if span[2] == notch_y]
    heel = (round(sum(notch_xs) / len(notch_xs)), notch_y)
    return {
        "template_px": source,
        "toe_panel": {
            "name": "toe panel",
            "guide_label": "FRONT",
            "box_template": toe_box,
            "box_print": _scale_box(toe_box, source, print_px),
        },
        "back_panel": {
            "name": "back panel",
            "guide_label": "BACK",
            "box_template": back_box,
            "box_print": _scale_box(back_box, source, print_px),
        },
        "seams": {
            "outside": {
                "name": "outside seam",
                "labeled_on_guide": False,
                "note": "The guide does not label the outside seam.",
            },
            "inside": {
                "name": "inside seam",
                "labeled_on_guide": False,
                "note": "The guide does not label the inside seam.",
            },
            "ends": [
                {
                    "id": "back-left-end",
                    "name": "back-panel left end",
                    "box_template": left_end,
                    "box_print": _scale_box(left_end, source, print_px),
                },
                {
                    "id": "back-right-end",
                    "name": "back-panel right end",
                    "box_template": right_end,
                    "box_print": _scale_box(right_end, source, print_px),
                },
            ],
        },
        "sole_edge": {
            "name": "sole edge",
            "heel_notch_template": [heel[0], heel[1]],
            "heel_notch_print": _scale_point(heel, source, print_px),
            "note": (
                "The long edge of the back panel farthest from the toe panel, "
                "through the heel notch."
            ),
        },
        "halves": [
            {
                "id": "smaller-x",
                "name": "back half, smaller x",
                "from": "back-left-end",
                "to": "heel notch",
                "outside_or_inside": "not labeled on the guide",
            },
            {
                "id": "larger-x",
                "name": "back half, larger x",
                "from": "back-right-end",
                "to": "heel notch",
                "outside_or_inside": "not labeled on the guide",
            },
        ],
        "_draw": {
            "back": back,
            "spans": spans,
            "template": template,
        },
    }


def _flatten(template: Image.Image) -> Image.Image:
    page = Image.new("RGBA", template.size, (255, 255, 255, 255))
    page.alpha_composite(template)
    return page


def _draw_marks(measure: dict) -> Image.Image:
    canvas = _flatten(measure["_draw"]["template"])
    draw = ImageDraw.Draw(canvas)
    spans = measure["_draw"]["spans"]
    for x, _top, bottom in spans:
        draw.line((x, bottom - 2, x, bottom), fill=(0, 140, 70, 255), width=3)
    for end in measure["seams"]["ends"]:
        x0, y0, x1, y1 = end["box_template"]
        draw.rectangle((x0 - 4, y0, x1 + 4, y1), outline=(210, 90, 0, 255), width=8)
    font = _font(42)
    left = measure["seams"]["ends"][0]["box_template"]
    right = measure["seams"]["ends"][1]["box_template"]
    heel = measure["sole_edge"]["heel_notch_template"]
    draw.text(
        (left[2] + 24, (left[1] + left[3]) // 2),
        "seam",
        font=font,
        fill=(210, 90, 0, 255),
        stroke_width=3,
        stroke_fill=(255, 255, 255, 255),
    )
    draw.text(
        (right[0] - 160, (right[1] + right[3]) // 2),
        "seam",
        font=font,
        fill=(210, 90, 0, 255),
        stroke_width=3,
        stroke_fill=(255, 255, 255, 255),
    )
    draw.text(
        (heel[0] - 90, heel[1] - 70),
        "sole edge",
        font=font,
        fill=(0, 110, 55, 255),
        stroke_width=3,
        stroke_fill=(255, 255, 255, 255),
    )
    back = measure["back_panel"]["box_template"]
    mid_y = (back[1] + back[3]) // 2
    draw.text(
        ((left[2] + heel[0]) // 2 - 80, mid_y),
        "unlabeled half",
        font=font,
        fill=(20, 60, 140, 255),
        stroke_width=3,
        stroke_fill=(255, 255, 255, 255),
    )
    draw.text(
        ((heel[0] + right[0]) // 2 - 80, mid_y),
        "unlabeled half",
        font=font,
        fill=(20, 60, 140, 255),
        stroke_width=3,
        stroke_fill=(255, 255, 255, 255),
    )
    return canvas


def _public_measure(measure: dict) -> dict:
    return {key: value for key, value in measure.items() if not key.startswith("_")}


def _shoe_print_px(catalog: dict, role: str) -> int:
    spec = catalog.get("placements", {}).get(role)
    if not spec or spec.get("width_px") is None or spec.get("height_px") is None:
        raise SystemExit(
            f"No pixel size for placement {role}. Refusing to invent print-file dimensions."
        )
    width = int(spec["width_px"])
    height = int(spec["height_px"])
    if width != height:
        raise SystemExit(
            f"Placement {role} is not square. Refusing to invent a fit."
        )
    return width


def specs_markdown(slug: str, catalog: dict, shoes: dict) -> str:
    right = catalog["placements"]["right_quarter"]
    left = catalog["placements"]["left_quarter"]
    lines = [
        f"# {slug} template specs",
        "",
        "Print files are one square per shoe. The toe panel and the back panel are regions inside that square.",
        "Sizes below are the Printful catalog values. Panel marks are measured from the saved guides.",
        "",
        "## Print files",
        "",
        f"- Right shoe (`shoe_right`): {right['width_px']} × {right['height_px']} px at {right['dpi']} DPI.",
        f"- Left shoe (`shoe_left`): {left['width_px']} × {left['height_px']} px at {left['dpi']} DPI.",
        "- The same print file is used for every size. The catalog variant is only for the mockup photo.",
        "- The dotted line on each copied guide is the safe zone. White outside the pieces is not printed.",
        f"- Product {catalog_product_id(catalog)} ({profiles.profile(catalog['product_id'])['title']}) has no tongue file.",
        "",
        "## Seams",
        "",
        "- **Outside seam**: not labeled on the Printful guide.",
        "- **Inside seam**: not labeled on the Printful guide.",
        "- The two seams are the short ends of the back panel. Both are marked on the template copy.",
        (
            "- **Tested:** on the right shoe the larger-x half (right end) is the outside of the foot. "
            "No approval is needed for this shoe."
            if shoes["R"]["seams"]["outside"].get("tested")
            else "- Approve which end is the outside seam before any art is placed."
        ),
        "",
    ]
    for code, title in (("R", "Right shoe"), ("L", "Left shoe")):
        shoe = shoes[code]
        left_end = shoe["seams"]["ends"][0]["box_print"]
        right_end = shoe["seams"]["ends"][1]["box_print"]
        heel = shoe["sole_edge"]["heel_notch_print"]
        lines.extend(
            [
                f"## {title}",
                "",
                f"- Toe panel (FRONT): print-file box {shoe['toe_panel']['box_print']}.",
                f"- Back panel (BACK): print-file box {shoe['back_panel']['box_print']}.",
                f"- Back-panel left end: print-file box {left_end}.",
                f"- Back-panel right end: print-file box {right_end}.",
                f"- Sole edge: {shoe['sole_edge']['note']} Heel notch at {heel}.",
                "- Back half, smaller x: from the left end to the heel notch. The guide does not say this is outside or inside.",
                "- Back half, larger x: from the right end to the heel notch. The guide does not say this is outside or inside.",
                "",
            ]
        )
    lines.extend(
        [
            "Marked files are for review. Do not upload them.",
            "",
        ]
    )
    return "\n".join(lines)


def measure_pieces(path: Path, print_px: int, names, product_id: int | None = None, part: str | None = None) -> dict:
    """Where each piece sits on a guide's print area, in its pixels and in print pixels."""
    spec = profiles.part(product_id, part) if product_id is not None else None
    template = open_guide(path, spec)
    source = template.size[0]
    if template.size[1] != source:
        raise SystemExit(f"{path.name} is not square. Refusing to invent a fit.")
    pieces = {}
    masks = (
        guide_pieces(template, product_id, part)
        if product_id is not None
        else _split_pieces(_piece_mask(template), len(names))
    )
    for name, piece in zip(names, masks):
        box = list(piece.getbbox() or ())
        if len(box) != 4:
            raise SystemExit(f"{path.name} is missing its {name} piece.")
        pieces[name] = {"box_template": box, "box_print": _scale_box(box, source, print_px)}
    return {"template_px": source, "pieces": pieces, "_template": template}


def _parts_specs(slug: str, catalog: dict, shoes: dict) -> str:
    product_id = catalog_product_id(catalog)
    product = profiles.profile(product_id)
    lines = [
        f"# {slug} template specs",
        "",
        f"Product {product_id} ({product['title']}). Each shoe has {len(product['parts'])} print files.",
        "Sizes below are the Printful catalog values. Piece boxes are measured from the saved guides.",
        "",
        "## Print files",
        "",
    ]
    for code, title in (("R", "Right shoe"), ("L", "Left shoe")):
        for part, spec in product["parts"].items():
            role = spec["guides"][code]["role"]
            placement = catalog["placements"][role]
            lines.append(
                f"- {title}, {spec['title']} (`{placement['api_placement']}`): "
                f"{placement['width_px']} × {placement['height_px']} px at {placement['dpi']} DPI. "
                f"Pieces: {', '.join(spec['pieces'])}."
            )
    lines.extend(
        [
            "- The same print files are used for every size. The catalog variant is only for the mockup photo.",
            "- The dotted line on each copied guide is the safe zone. White outside the pieces is not printed.",
            "- Thin solid lines across a piece are stitch lines. They are guide marks, not gaps in the print.",
            "",
            "## Outside and inside",
            "",
            "- The quarters guide prints OUTSIDE beside the upper piece and INSIDE beside the lower piece.",
            "- The tongue piece has no dotted line on the guide. Its safe area is a margin this skill adds.",
            "",
        ]
    )
    for code, title in (("R", "Right shoe"), ("L", "Left shoe")):
        lines.extend([f"## {title}", ""])
        for part, record in shoes[code]["parts"].items():
            for name, piece in record["pieces"].items():
                lines.append(f"- {part}, {name} piece: print-file box {piece['box_print']}.")
        lines.append("")
    lines.extend(["Marked files are for review. Do not upload them.", ""])
    return "\n".join(lines)


def _write_parts(template_dir: Path, slug: str, catalog: dict, product_id: int) -> tuple[dict, str]:
    """Copy and measure every guide of a shoe that has more than one print file per shoe."""
    product = profiles.profile(product_id)
    shoes: dict = {"R": {"parts": {}}, "L": {"parts": {}}}
    for part, spec in product["parts"].items():
        _, guide_dir = guides_for(product_id, part)
        for code, guide in spec["guides"].items():
            source = guide_dir / guide["file"]
            if not source.is_file():
                raise SystemExit(f"Missing the upper guide {guide['file']}.")
            destination = template_dir / guide["file"]
            shutil.copyfile(source, destination)
            measure = measure_pieces(
                destination, _shoe_print_px(catalog, guide["role"]), spec["pieces"], product_id, part
            )
            if spec.get("crop"):
                measure["print_area_on_guide"] = list(spec["crop"])
            marked_name = f"{slug}_template-marked-{code}-{part}.png"
            _flatten(measure.pop("_template")).save(template_dir / marked_name)
            measure.update(
                source_file=guide["file"], template_id=guide["template_id"],
                role=guide["role"], marked_file=marked_name,
            )
            shoes[code]["parts"][part] = measure
    if product["outside_labeled_on_guide"]:
        for code in shoes:
            quarters = shoes[code]["parts"][profiles.main_part(product_id)]["pieces"]
            shoes[code]["halves"] = [
                {"id": name, "piece": name, "outside_or_inside": name, "labeled_on_guide": True,
                 "box_print": quarters[name]["box_print"]}
                for name in ("outside", "inside")
                if name in quarters
            ]
    return shoes, _parts_specs(slug, catalog, shoes)


# Outside ends found by a real Printful photo (a color test print: left half red, right half blue).
# Product -> shoe code -> the back-panel half that is the outside of the foot.
# Both slip-ons, right shoe: Printful photos of test prints showed the larger-x half on the outside of the foot
# (men's template 558003, women's template 558060). The left shoe is built as the mirror of the right.
TESTED_OUTSIDE = {574: {"R": "larger-x"}, 575: {"R": "larger-x"}}
_HALF_END = {"smaller-x": "back-left-end", "larger-x": "back-right-end"}


def apply_tested_outside(product_id: int, code: str, measure: dict) -> bool:
    """Write a tested outside end into a measured shoe. Returns True when one was written."""
    half = TESTED_OUTSIDE.get(product_id, {}).get(code)
    if not half:
        return False
    other = "smaller-x" if half == "larger-x" else "larger-x"
    measure["seams"]["outside"] = {"name": "outside seam", "labeled_on_guide": False, "tested": True,
                                   "end": _HALF_END[half], "half": half}
    measure["seams"]["inside"] = {"name": "inside seam", "labeled_on_guide": False, "tested": True,
                                  "end": _HALF_END[other], "half": other}
    for item in measure["halves"]:
        item["outside_or_inside"] = "outside" if item["id"] == half else "inside"
    return True


def write_design(root: Path, slug: str, catalog: dict) -> Path:
    folder = design_dir(root, slug)
    template_dir = folder / "02-template"
    for name in ("01-concept", "02-template", "03-iterations", "04-final"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    readme = folder / "README.md"
    if not readme.exists():
        readme.write_text(
            f"# {slug}\n\nStatus: template recorded\nCurrent best iteration: none\n",
            encoding="utf-8",
        )
    product_id = catalog_product_id(catalog)
    if len(profiles.profile(product_id)["parts"]) > 1:
        shoes, specs = _write_parts(template_dir, slug, catalog, product_id)
        record = {
            "slug": slug,
            "product_id": product_id,
            "style": PRODUCTS[product_id]["style"],
            "cut": PRODUCTS[product_id]["cut"],
            "print_files_shared_across_sizes": True,
            "shoes": shoes,
        }
        (template_dir / "catalog.json").write_text(json.dumps(catalog, indent=2), encoding="utf-8")
        (template_dir / "template-record.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        (template_dir / "specs.md").write_text(specs, encoding="utf-8")
        return folder
    guides, guide_dir = guides_for(product_id)
    shoes = {}
    for code, guide in guides.items():
        source = guide_dir / guide["file"]
        if not source.is_file():
            raise SystemExit(f"Missing the upper guide {guide['file']}.")
        destination = template_dir / guide["file"]
        shutil.copyfile(source, destination)
        print_px = _shoe_print_px(catalog, guide["role"])
        measure = measure_guide(destination, print_px)
        marked = _draw_marks(measure)
        marked_name = f"{slug}_template-marked-{code}.png"
        marked.save(template_dir / marked_name)
        public = _public_measure(measure)
        public["source_file"] = guide["file"]
        public["template_id"] = guide["template_id"]
        public["marked_file"] = marked_name
        apply_tested_outside(product_id, code, public)
        shoes[code] = public
    record = {
        "slug": slug,
        "product_id": product_id,
        "cut": PRODUCTS[product_id]["cut"],
        "print_files_shared_across_sizes": True,
        "shoes": shoes,
    }
    (template_dir / "catalog.json").write_text(
        json.dumps(catalog, indent=2), encoding="utf-8"
    )
    (template_dir / "template-record.json").write_text(
        json.dumps(record, indent=2), encoding="utf-8"
    )
    (template_dir / "specs.md").write_text(
        specs_markdown(slug, catalog, shoes), encoding="utf-8"
    )
    return folder
