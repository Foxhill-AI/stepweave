"""Make painted words read correctly on the left shoe.

The left shoe is a mirror of the right. Lettering set as type is drawn again upright, but words painted into a
picture (a label on a can, a sign) are part of the picture and come out backwards. This flips one box of one
picture back for the left shoe only, with a soft edge, saves the left shoe, and writes the final files again when
they exist.

    python left_words.py --slug S --layer inside --box 0.61 0.42 0.75 0.84

--layer  the picture layer that holds the words, by the start of its name (inside, outside, figure)
--box    the part to flip back, as shares of that picture: left, top, right, bottom. Take a box around the whole
         object the words sit on (the can, the sign), not the letters alone, so the flip has no visible edge.

Run it after the right shoe has passed the stop rule: the left shoe exists only then.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

import board
from printful_http import repo_root
from template_record import design_dir


def flip_back(root: Path, slug: str, layer_start: str, box: tuple[float, float, float, float]) -> dict:
    design = design_dir(root, slug)
    current = (design / "current-iteration.txt").read_text(encoding="utf-8").strip()
    draft = board.load_draft(root, slug, current, "L")        # stops when the left shoe is still locked
    layers = [layer for layer in draft["scene"]["layers"] if layer["name"].startswith(layer_start) and layer.get("file")]
    if not layers:
        raise SystemExit(f"No picture layer starts with '{layer_start}' on the left shoe.")
    layer = layers[0]
    left, top, right, bottom = box
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise SystemExit("--box is left, top, right, bottom as shares of the picture, each from 0 to 1.")
    source = root / layer["file"]
    picture = Image.open(source).convert("RGBA")
    area = (round(left * picture.width), round(top * picture.height), round(right * picture.width), round(bottom * picture.height))
    patch = picture.crop(area).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    soft = max(2, min(patch.size) // 14)
    mask = Image.new("L", patch.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([soft, soft, patch.width - soft, patch.height - soft], radius=soft * 2, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(soft / 2))
    picture.paste(patch, area[:2], mask)
    target = source.with_name(f"{source.stem}-left.png")
    number = 2
    while target.exists():                                    # nothing is overwritten
        target = source.with_name(f"{source.stem}-left-{number:02d}.png")
        number += 1
    picture.save(target)
    layer["file"] = target.resolve().relative_to(root.resolve()).as_posix()
    board.save_draft(root, slug, draft)
    saved = board.save_iteration(root, slug, draft)
    result = {"left_saved_as": saved, "picture": layer["file"]}
    if board.final_state(root, slug).get("written"):
        board.finalize_design(root, slug, replace=True)
        result["final_files"] = "written again"
    result["next"] = "Look at the left shoe's print file once, beside the right, and check the words read left to right."
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--layer", required=True)
    parser.add_argument("--box", nargs=4, type=float, required=True, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
    args = parser.parse_args(argv)
    print(json.dumps(flip_back(repo_root(), args.slug, args.layer, tuple(args.box)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
