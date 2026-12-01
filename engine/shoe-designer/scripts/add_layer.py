"""Add one generated picture to a lace-up's quarters as its own layer, anchored on another layer, as a new iteration.

Why it exists: something that touches the main subject (soda bursting from a can, smoke from a pipe, a kite on a
string) cannot be painted into the backdrop. The subject is a separate picture, so the two never meet. Ask for the
element by itself on plain black, then place it here with its root on the exact spot of the subject it leaves.

    python add_layer.py --slug S --from it004 --image designs/S/assets/raw/bubble-stream.png --name bubble-stream \
        --on figure --at 0.83 0.58 --anchor 0.04 0.60 --width-mm 128 --turn 7

--on      the layer it is anchored on, by the start of its name (figure, outside, inside)
--at      the spot on that layer, as shares of its box: across from its left edge, down from its top
--anchor  the spot of the new picture that lands there, as shares of the picture before it is turned
--turn    degrees clockwise, so a stream falls toward the toe
--key     black (default) makes a picture painted on plain black see-through by its brightness; none keeps it as it is
--under   put it under the anchor layer instead of on top

The numbers for --at come from a helper's reading of the subject picture, not from a guess. The layer is marked as
supporting art, so it may run under the laces. A face is still protected: have a helper check the saved iteration.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np
from PIL import Image

import board
import contact_sheet
import measure_checks
from printful_http import repo_root
from template_record import design_dir


def keyed(picture: Image.Image, key: str) -> Image.Image:
    """A picture painted on plain black, made see-through by its own brightness, so glow and gloss keep their softness."""
    if key == "none":
        return picture.convert("RGBA")
    rgb = np.asarray(picture.convert("RGB"), dtype=float)
    peak = rgb.max(2)
    alpha = np.clip((peak - 10) / 150.0, 0, 1) ** 0.85
    color = np.clip(rgb / np.maximum(peak, 1)[..., None] * np.maximum(peak, 150)[..., None], 0, 255)
    return Image.fromarray(np.dstack([color, alpha * 255]).astype("uint8"), "RGBA")


def add(root: Path, slug: str, base: str, image: Path, name: str, on: str, at: tuple[float, float],
        anchor: tuple[float, float], width_mm: float, turn: float = 0.0, key: str = "black", under: bool = False) -> dict:
    draft = board.load_draft(root, slug, base)
    layers = draft["scene"]["layers"]
    hosts = [layer for layer in layers if layer["name"].startswith(on) and layer["kind"] == "image"]
    if not hosts:
        raise SystemExit(f"No picture layer starts with '{on}' in {base}. Layers: {', '.join(layer['name'] for layer in layers)}.")
    host = hosts[0]
    scale = float(host.get("scale", 1))
    spot = (float(host["x"]) + at[0] * float(host["width"]) * scale, float(host["y"]) + at[1] * float(host["height"]) * scale)

    art = keyed(Image.open(image), key)
    wide, tall = art.size
    turned = art.rotate(-turn, expand=True, resample=Image.Resampling.BICUBIC) if turn else art
    mm = width_mm / wide                                  # millimetres per pixel of the picture
    angle = math.radians(turn)
    dx, dy = (anchor[0] * wide - wide / 2) * mm, (anchor[1] * tall - tall / 2) * mm
    centre = (spot[0] - (dx * math.cos(angle) - dy * math.sin(angle)), spot[1] - (dx * math.sin(angle) + dy * math.cos(angle)))
    file = design_dir(root, slug) / "assets" / f"{name}-{base}.png"
    number = 2
    while file.exists():                                  # nothing is overwritten
        file = file.with_name(f"{name}-{base}-{number:02d}.png")
        number += 1
    turned.save(file)
    layer = {"name": name, "kind": "image", "file": file.resolve().relative_to(root.resolve()).as_posix(),
             "x": round(centre[0] - turned.width * mm / 2, 3), "y": round(centre[1] - turned.height * mm / 2, 3),
             "width": round(turned.width * mm, 3), "height": round(turned.height * mm, 3),
             "scale": 1, "rotation": 0, "flip": False, "visible": True, "locked": False, "supporting": True}
    layers[:] = [item for item in layers if item["name"] != name]
    layers.insert(layers.index(host) + (0 if under else 1), layer)
    board.save_draft(root, slug, draft)
    target = board.save_iteration(root, slug, draft)
    measured = measure_checks.measure(root, slug, target)
    sheet = contact_sheet.build_sheet(root, slug, target)
    return {"iteration": target, "layer": layer, "anchored_at_mm": [round(v, 1) for v in spot],
            "measured_failed": measured["failed"], "sheet": sheet.resolve().relative_to(root.resolve()).as_posix(),
            "next": "Have a helper look at the saved outside piece: does the new layer leave the right spot, and does it cover "
                    "any face? Then open the build sheet once and link it."}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--from", dest="base", required=True, help="the iteration to build on")
    parser.add_argument("--image", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--on", default="figure")
    parser.add_argument("--at", nargs=2, type=float, required=True, metavar=("ACROSS", "DOWN"))
    parser.add_argument("--anchor", nargs=2, type=float, default=(0.0, 0.5), metavar=("ACROSS", "DOWN"))
    parser.add_argument("--width-mm", type=float, required=True)
    parser.add_argument("--turn", type=float, default=0.0)
    parser.add_argument("--key", choices=("black", "none"), default="black")
    parser.add_argument("--under", action="store_true")
    args = parser.parse_args(argv)
    root = repo_root()
    image = Path(args.image)
    import json

    print(json.dumps(add(root, args.slug, args.base, image if image.is_absolute() else root / image, args.name, args.on,
                         tuple(args.at), tuple(args.anchor), args.width_mm, args.turn, args.key, args.under), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
