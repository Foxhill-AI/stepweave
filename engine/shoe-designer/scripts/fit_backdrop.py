"""Move or shrink one quarter backdrop in a new iteration, padding the gap softly.

    fit_backdrop.py --slug S --from it002 [--to it003] [--piece outside|inside]
                    [--shift-down-mm 20] [--scale 0.9]

A repair for a backdrop whose important art sits where the piece cuts it off (the top of a
high-top's outside quarter, say). Prefer asking for the picture at the visible shape instead
(auto_scene.visible_aspect); use this when the picture is already made.

- --shift-down-mm moves the art down. The strip left above it is the picture's own top edge,
  stretched and blurred, joined by a soft feather. The art's bottom is cut by the same amount, which
  the foxing hides, so look at where the figures' feet land.
- --scale (0.5 to 1) shrinks the art, anchored at its bottom-left (heel) corner, and pads the top and the
  right (toe) end the same way. Above about 0.9 the gap is small. Well below that, the toe end turns
  into a dark blur: the report says so, and the better fix is to send the picture back to the model and
  have it paint the missing forest (a new picture, which the customer approves like any stage).
- Both can be used together. The scene is copied from --from, only the backdrop layer's picture changes,
  and both print files are written as the new iteration. Nothing is overwritten.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

import board
import scene as scene_mod
from printful_http import repo_root
from template_record import design_dir, iteration_dir

FEATHER_PX = 60
BLUR_PX = 30
PADDED_WARN = 0.10    # warn when the soft pad covers more than this share of the picture's width


def refit(art: Image.Image, scale: float, shift_px: int) -> tuple[Image.Image, dict]:
    """The art scaled about its bottom-left corner and moved down, with the gaps filled softly."""
    art = art.convert("RGB")
    width, height = art.size
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    small = art.resize((w, h), Image.Resampling.LANCZOS)
    top = height - h + shift_px                      # where the art's top edge lands (never negative)
    full = Image.new("RGB", (width, height))
    full.paste(small, (0, top))
    pad_rows, pad_cols = top, width - w
    pad = np.pad(np.asarray(small), ((top, 0), (0, pad_cols), (0, 0)), mode="edge")
    pad = Image.fromarray(pad).crop((0, 0, width, height)).filter(ImageFilter.GaussianBlur(BLUR_PX))
    mask = Image.new("L", (width, height), 0)
    mask.paste(255, (0, max(0, top), w, height))
    soft = np.asarray(mask.filter(ImageFilter.GaussianBlur(FEATHER_PX / 2)), dtype=float)
    soft[max(0, top) + FEATHER_PX:, :FEATHER_PX] = 255   # keep the heel edge solid
    soft[height - FEATHER_PX:, :] = 255                  # and the bottom edge
    out = Image.composite(full, pad, Image.fromarray(np.clip(soft, 0, 255).astype("uint8")))
    return out, {"pad_top_share": round(pad_rows / height, 3), "pad_right_share": round(pad_cols / width, 3)}


def fit(root: Path, slug: str, source: str, target: str | None, piece: str, shift_mm: float, scale: float) -> dict:
    if not 0.5 <= scale <= 1:
        raise SystemExit("--scale must be between 0.5 and 1.")
    if shift_mm < 0:
        raise SystemExit("--shift-down-mm cannot be negative.")
    design = design_dir(root, slug)
    folder = iteration_dir(root, slug, source)
    mains = sorted(p for p in folder.glob("*_transforms.json") if "tongue" not in p.name and "_L" not in p.name)
    if not mains:
        raise SystemExit(f"{source} has no quarters scene to start from.")
    scene = json.loads(mains[-1].read_text(encoding="utf-8"))
    layer = next((l for l in scene["layers"] if l.get("backdrop") and l["name"].startswith(f"{piece}-")), None)
    if layer is None:
        raise SystemExit(f"{source} has no {piece} backdrop layer.")
    target = target or board.next_iteration(root, slug)
    ppm = int(scene["print_px"]) / float(scene["width_mm"])
    with Image.open(root / layer["file"]) as picture:
        art = picture.convert("RGB")
    new, pads = refit(art, scale, round(shift_mm * ppm))
    out = design / "assets" / f"{piece}-{target}.png"
    if out.exists():
        raise SystemExit(f"{out.name} already exists. Use a new iteration name.")
    new.save(out, "PNG")
    layer["name"], layer["file"] = f"{piece}-{target}", out.resolve().relative_to(root.resolve()).as_posix()
    scene_mod.export_scene(root, slug, target, scene)
    tongue = folder / f"{slug}_{source}_tongue_transforms.json"
    if tongue.is_file():
        scene_mod.export_scene(root, slug, target, json.loads(tongue.read_text(encoding="utf-8")))
    (design / "current-iteration.txt").write_text(target, encoding="utf-8")
    import contact_sheet

    report = {"from": source, "to": target, "piece": piece, "shift_down_mm": shift_mm, "scale": scale, **pads,
              "sheet": contact_sheet.build_sheet(root, slug, target).resolve().relative_to(root.resolve()).as_posix(),
              "sheets": contact_sheet.SHOW_ONCE, "warnings": []}
    if pads["pad_right_share"] > PADDED_WARN:
        report["warnings"].append(
            f"The toe end is {pads['pad_right_share'] * 100:.0f}% padded with a blurred copy of the picture's edge, so it will be dark and "
            "empty. Offer to have the model paint the missing forest, and show the build sheet before photos.")
    if shift_mm and pads["pad_top_share"] > 0:
        report["warnings"].append("The art's bottom was cut by the shift. Check that figures' feet are still above the foxing.")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True)
    parser.add_argument("--from", dest="source", required=True)
    parser.add_argument("--to")
    parser.add_argument("--piece", choices=("outside", "inside"), default="outside")
    parser.add_argument("--shift-down-mm", type=float, default=0.0)
    parser.add_argument("--scale", type=float, default=1.0)
    args = parser.parse_args(argv)
    print(json.dumps(fit(repo_root(), args.slug, args.source, args.to, args.piece, args.shift_down_mm, args.scale), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
