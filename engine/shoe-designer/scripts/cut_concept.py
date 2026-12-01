"""Cut one subject out of the concept, a reference view, or a generated picture, as a picture layer.

The background that touches the crop's edges is keyed out, so the subject
keeps the concept's own brushwork. Files are never overwritten.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter  # noqa: F401

from printful_http import repo_root
from template_record import design_dir


def _hex(color: str) -> tuple[int, int, int]:
    text = color.strip().lstrip("#")
    if len(text) != 6:
        raise SystemExit(f"Color {color} is not a 6-digit hex value.")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def key_color(image: Image.Image) -> tuple[int, int, int]:
    """The background color: the commonest color along the picture's outer edge.

    It was the median of the four corners. A wide row of things can reach two corners (a lamp post at each end), and
    then the median is a mix of the subject's color and the background's, nothing is cut, and the whole picture
    prints as a green rectangle (Robot Busker's inside subject, 2026-11-23).
    """
    import numpy as np

    rgb = np.asarray(image.convert("RGB")).astype(int)
    edge = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    bins = edge // 32                                    # near colors together
    keys, counts = np.unique(bins, axis=0, return_counts=True)
    commonest = keys[counts.argmax()]
    near = edge[(bins == commonest).all(axis=1)]
    return tuple(int(value) for value in np.median(near, axis=0))

def cut(image: Image.Image, key: tuple[int, int, int] | None, tolerance: int, soften_px: float,
        everywhere: bool = False) -> Image.Image:
    """Clear the background connected to the edges. Matching color inside the subject stays unless everywhere."""
    art = image.convert("RGBA")
    if key is None:
        return art
    flat = Image.new("RGB", art.size, key)
    red, green, blue = ImageChops.difference(art.convert("RGB"), flat).split()
    distance = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    near = distance.point(lambda value: 255 if value <= tolerance else 0)
    if everywhere:
        background = near
    else:
        w, h = near.size
        pixels = near.load()
        edge = [(x, y) for x in range(w) for y in (0, h - 1)] + [(x, y) for y in range(h) for x in (0, w - 1)]
        for point in edge:
            if pixels[point] == 255:
                ImageDraw.floodfill(near, point, 128)
        background = near.point(lambda value: 255 if value == 128 else 0)
    strongest = max(range(3), key=lambda index: key[index])
    if key[strongest] - sorted(key)[1] > 120:
        # A green or blue key leaves a tint on the subject's edges. No channel may outshine the other two.
        channels = list(art.split())
        others = [channels[index] for index in range(3) if index != strongest]
        channels[strongest] = ImageChops.darker(channels[strongest], ImageChops.lighter(*others))
        art = Image.merge("RGBA", channels)
    alpha = ImageChops.subtract(art.getchannel("A"), background)
    if soften_px > 0:
        alpha = alpha.filter(ImageFilter.GaussianBlur(soften_px))
    art.putalpha(alpha)
    return art


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True)
    parser.add_argument("--source", required=True, help="An image in the design's 01-concept or assets/raw folder.")
    parser.add_argument("--box", type=int, nargs=4, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
                        help="Crop in the source's pixels. The whole picture when left out.")
    parser.add_argument("--name", required=True, help="Asset name, lowercase-hyphens.")
    parser.add_argument("--key", default="auto", help="auto, none, or a #RRGGBB background color.")
    parser.add_argument("--tolerance", type=int, default=40, help="Largest per-channel difference from the key color.")
    parser.add_argument("--everywhere", action="store_true",
                        help="Also clear the key color inside the subject, such as gaps between a runner's arm and body.")
    parser.add_argument("--soften", type=float, default=1.0, help="Edge softening in pixels.")
    parser.add_argument("--scale", type=float, default=1.0, help="Upscale factor for the cut-out.")
    args = parser.parse_args(argv)
    root = repo_root()
    allowed = [design_dir(root, args.slug) / "01-concept", design_dir(root, args.slug) / "assets" / "raw"]
    source = Path(args.source)
    source = source if source.is_absolute() else root / source
    if not any(folder.resolve() in source.resolve().parents for folder in allowed):
        raise SystemExit("Cut layers from 01-concept (the concept and its reference views) or from generated pictures in assets/raw only.")
    out = design_dir(root, args.slug) / "assets" / f"{args.name}.png"
    if out.exists():
        raise SystemExit(f"{out.name} already exists. Pick a new name; assets are never overwritten.")
    with Image.open(source) as picture:
        crop = picture.convert("RGBA")
    if args.box:
        crop = crop.crop(tuple(args.box))
    if args.scale != 1:
        crop = crop.resize((round(crop.width * args.scale), round(crop.height * args.scale)), Image.Resampling.LANCZOS)
    key = None if args.key == "none" else key_color(crop) if args.key == "auto" else _hex(args.key)
    art = cut(crop, key, args.tolerance, args.soften, args.everywhere)
    box = art.getchannel("A").getbbox()
    if box is None:
        raise SystemExit("Nothing was left after cutting. Lower the tolerance or pick another box.")
    art = art.crop(box)
    out.parent.mkdir(parents=True, exist_ok=True)
    art.save(out, "PNG")
    print(json.dumps({
        "file": out.resolve().relative_to(root.resolve()).as_posix(),
        "pixels": list(art.size),
        "key": None if key is None else "#%02X%02X%02X" % key,
        "from": source.resolve().relative_to(root.resolve()).as_posix(),
        "box": args.box,
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
