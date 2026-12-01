"""One picture in place of many: contact sheets for the customer and for the AI.

    contact_sheet.py photos --slug S --iteration it001
        The four named Printful views (outside, inside, front, heel) on one sheet, written to
        03-iterations/<it>/mockups/sheet.jpg. A request makes about 24 files; only these four
        are ever looked at. mockup.request_photos writes this sheet by itself after every request.

    contact_sheet.py build --slug S --iteration it001
        The concept beside the right shoe's print files (quarters and tongue), written to
        03-iterations/<it>/sheet-build.jpg. This is the first-iteration sheet, shown before any
        photo exists. auto_scene.py build writes it by itself.

    contact_sheet.py concepts --slug S
        The generated concepts on one numbered sheet, written to 01-concept/<slug>_concepts-sheet.jpg.
        The customer picks by number; intake.py pick records it.

Each view is cropped to its content so the shoe fills its cell, and labeled. Nothing is sent
anywhere. The raw files are not changed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

import scene as scene_mod
from printful_http import repo_root
from template_record import design_dir, iteration_dir

VIEWS = ("outside", "inside", "front", "heel")
EXTRA_VIEWS = ("top",)   # shown too when a product has one
CELL = 800
CELL_H = 660   # photos are wider than tall; a shorter cell wastes less room
LABEL_PX = 44
GAP = 12
PAPER = (245, 245, 243)
INK = (30, 30, 30)
# Every sheet (concepts, build, photos) reaches the customer one time. A picture the agent opens is shown to the
# customer, so opening a sheet and then sending it too shows it twice. Every script that names a sheet prints this.
SHOW_ONCE = ("Open this sheet once to check it: that is the copy the customer sees. "
             "Do not send or attach it as well; link the file in your message.")


def _crop_to_content(image: Image.Image, margin: float = 0.04) -> Image.Image:
    """Trim the plain border (white photo background, or transparent print file) around the subject."""
    rgba = image.convert("RGBA")
    flat = Image.new("RGB", rgba.size, (255, 255, 255))
    flat.paste(rgba, mask=rgba.getchannel("A"))
    diff = ImageChops.difference(flat, Image.new("RGB", flat.size, (255, 255, 255))).convert("L")
    box = diff.point(lambda value: 255 if value > 40 else 0).getbbox()
    if box is None:
        return flat
    pad = round(max(box[2] - box[0], box[3] - box[1]) * margin)
    box = (max(0, box[0] - pad), max(0, box[1] - pad), min(flat.width, box[2] + pad), min(flat.height, box[3] + pad))
    return flat.crop(box)


SAFE_LINE = ("The dashed line is the safe area: outside it the sole, the seams and the binding of the opening "
             "cover the print, so a whole shape belongs inside it.")


def dashed_edge(mask: Image.Image, weight: int | None = None) -> tuple[Image.Image, Image.Image]:
    """The outline of a mask as dashes, and a slightly wider copy to put under it: (light, dark), both L pictures."""
    import numpy as np

    weight = (weight or max(3, mask.size[0] // 400)) | 1      # a rank filter's size is odd
    solid = mask.convert("L").point(lambda value: 255 if value > 127 else 0)
    edge = ImageChops.difference(solid.filter(ImageFilter.MaxFilter(3)), solid.filter(ImageFilter.MinFilter(3)))
    ys, xs = np.mgrid[0:mask.size[1], 0:mask.size[0]]
    step = weight * 6
    dashes = Image.fromarray(((((xs + ys) // step) % 2 == 0) * 255).astype("uint8"))
    edge = ImageChops.multiply(edge, dashes)
    return edge.filter(ImageFilter.MaxFilter(weight)), edge.filter(ImageFilter.MaxFilter(weight + 4))


def draw_safe_line(picture: Image.Image, safe: Image.Image, at: tuple[int, int] = (0, 0),
                   color: str = "#FFFFFF") -> None:
    """Draw a piece's safe area on a flat view as a dashed line with a dark edge, so it shows on any art.
    A wash over the hidden part was tried on 2026-11-21 and read as a printing fault; a line does not change the art."""
    light, dark = dashed_edge(safe)
    picture.paste("#1A1A1A", at, dark)
    picture.paste(color, at, light)


def _cell(image: Image.Image, label: str, width: int, height: int) -> Image.Image:
    cell = Image.new("RGB", (width, height + LABEL_PX), PAPER)
    art = _crop_to_content(image)
    art.thumbnail((width, height), Image.Resampling.LANCZOS)
    cell.paste(art, ((width - art.width) // 2, LABEL_PX + (height - art.height) // 2))
    ImageDraw.Draw(cell).text((10, 8), label, font=scene_mod._font(26), fill=INK)
    return cell


def _grid(cells: list[Image.Image], columns: int) -> Image.Image:
    rows = -(-len(cells) // columns)
    width, height = cells[0].size
    sheet = Image.new("RGB", (columns * width + (columns + 1) * GAP, rows * height + (rows + 1) * GAP), PAPER)
    for index, cell in enumerate(cells):
        row, column = divmod(index, columns)
        sheet.paste(cell, (GAP + column * (width + GAP), GAP + row * (height + GAP)))
    return sheet


def _save(sheet: Image.Image, path: Path) -> Path:
    sheet.save(path, "JPEG", quality=86, optimize=True)
    return path


def photo_sheet(mockups: Path) -> Path:
    """The named views in a mockups folder as one 2-column sheet, mockups/sheet.jpg."""
    found = [(name, mockups / f"{name}.jpg") for name in VIEWS + EXTRA_VIEWS if (mockups / f"{name}.jpg").is_file()]
    missing = [name for name in VIEWS if not (mockups / f"{name}.jpg").is_file()]
    if not found:
        raise SystemExit(f"No named views (outside, inside, front, heel) in {mockups}.")
    cells = []
    for name, path in found:
        with Image.open(path) as picture:
            cells.append(_cell(picture, name.upper(), CELL, CELL_H))
    sheet = _grid(cells, 2)
    if missing:
        ImageDraw.Draw(sheet).text((GAP, sheet.height - 30), "Missing views: " + ", ".join(missing),
                                   font=scene_mod._font(22), fill=(180, 40, 40))
    return _save(sheet, mockups / "sheet.jpg")


def _print_file(root: Path, slug: str, iteration: str, part: str | None) -> Path | None:
    """The right shoe's print file from the newest iteration at or before this one."""
    parent = design_dir(root, slug) / "03-iterations"
    for name in sorted((p.name for p in parent.iterdir() if p.is_dir() and p.name <= iteration), reverse=True):
        path = scene_mod.print_file(parent / name, slug, name, "R", part)
        if path.is_file():
            return path
    return None


def build_sheet(root: Path, slug: str, iteration: str) -> Path:
    """The chosen concept beside the right shoe's print files, as iteration/sheet-build.jpg."""
    import board
    import profiles
    from template_record import product_id_of

    product_id = product_id_of(root, slug)
    main = profiles.main_part(product_id)
    names = profiles.part_names(product_id)
    cells = []
    concept = board.concept_image(root, slug)
    if concept is not None:
        with Image.open(concept) as picture:
            cells.append(_cell(picture, "CONCEPT", CELL, CELL))
    else:
        import intake

        pattern = intake.pattern_of(root, slug)
        if pattern is not None:
            with Image.open(root / pattern["file"]) as picture:
                label = "PATTERN PICTURE (laid once, not repeated)" if pattern.get("untiled") else "PATTERN TILE (one repeat)"
                cells.append(_cell(picture, label, CELL, CELL))
    for part in names:
        path = _print_file(root, slug, iteration, None if part == main else part)
        if path is not None:
            with Image.open(path) as picture:
                shown, lined = picture.convert("RGBA"), False
            try:      # the safe area of every piece, so a shape the sole or a seam will cover is seen before the photos
                from template_record import safe_masks

                flat = Image.new("RGB", shown.size, "#FFFFFF")
                flat.paste(shown, (0, 0), shown)
                for safe in safe_masks("R", shown.size[0], product_id, part).values():
                    if safe.size == flat.size:
                        draw_safe_line(flat, safe)
                        lined = True
                shown = flat
            except (SystemExit, OSError, KeyError, ValueError):
                pass
            cells.append(_cell(shown, f"{part.upper()} (right shoe print file" + ("; dashed line: safe area)" if lined else ")"),
                               CELL, CELL))
    if not cells:
        raise SystemExit("Nothing to show: no concept and no print files.")
    return _save(_grid(cells, min(3, len(cells))), iteration_dir(root, slug, iteration) / "sheet-build.jpg")


def concept_sheet(root: Path, slug: str) -> dict:
    """Number the generated concepts and put them on one sheet for the customer to pick from.

    Each picture made by the concepts stage is copied to 01-concept/<slug>_concept-NN.png, and NN is the number
    drawn on it: a large white number on a dark circle, top left. A concept that came back with a scene behind
    the shoe is left off the sheet and named in `left_out`.
    """
    import gen_image
    import intake

    stage = gen_image._stages(root, slug).get("concepts") or {}
    shown, left_out = [], []
    for item in stage.get("items", []):
        if not item.get("done"):
            continue
        if item.get("background") == "not plain":
            left_out.append(item["name"])
            continue
        entry = intake.register_concept(root, slug, root / item["done"], f"Generated as {item['name']}.")
        shown.append((intake.concept_number(entry), root / entry["file"]))
    if not shown:
        raise SystemExit("There is no generated concept to show. Run the concepts stage first (gen_image.py run --stage concepts).")
    cells = []
    for number, path in shown:
        with Image.open(path) as picture:
            cell = _cell(picture, "", CELL, CELL_H)
        draw = ImageDraw.Draw(cell)
        draw.ellipse((14, 14, 110, 110), fill=(20, 20, 20), outline=(255, 255, 255), width=4)
        draw.text((62, 62), str(number), font=scene_mod._font(60), fill=(255, 255, 255), anchor="mm")
        cells.append(cell)
    path = _save(_grid(cells, 2 if len(cells) > 1 else 1), design_dir(root, slug) / "01-concept" / f"{slug}_concepts-sheet.jpg")
    return {"sheet": path.resolve().relative_to(root.resolve()).as_posix(), "numbers": [number for number, _ in shown],
            "left_out": left_out,
            "next": f"{SHOW_ONCE} Under each number, say in a line what the concept is and what its "
                    f"toe does. After they pick: intake.py pick --slug {slug} --number <N> --said \"<their words>\""}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mode", choices=("photos", "build", "concepts"))
    parser.add_argument("--slug", required=True)
    parser.add_argument("--iteration", help="Needed for photos and build.")
    args = parser.parse_args(argv)
    root = repo_root()
    if args.mode == "concepts":
        import json
        print(json.dumps(concept_sheet(root, args.slug), indent=2))
        return 0
    if not args.iteration:
        parser.error("--iteration is needed for photos and build")
    if args.mode == "photos":
        path = photo_sheet(iteration_dir(root, args.slug, args.iteration) / "mockups")
    else:
        path = build_sheet(root, args.slug, args.iteration)
    print(path)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
