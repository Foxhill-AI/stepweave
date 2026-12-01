"""Set the tongue wording: its text, colors, line breaks and size, with no board work.

    from tongue_defaults import apply_tongue_text
    report = apply_tongue_text(root, slug, scene, "Obsidian Grove")

The tongue's logo window is small and fixed by the guide (see `band` in profiles.py, checked
against the labeled grid photos in docs/high-top-calibration and docs/low-top-calibration). This
fills it the way a person would on the board:

- Colors come from the design's text color template. An accent (gold, amber, orange) is tried
  first, then white, then the rest. The first with a lightness gap of MIN_CONTRAST_L from what is
  under the window wins; if none has, the color with the biggest gap does, and the report says so.
- The outline is the template color farthest in lightness from the fill.
- Wording is broken onto one, two or three centered lines, at word boundaries only, and the break
  that lets the letters be largest is kept. A break must give clearly larger letters, not just
  different ones.
- The wording is then moved down by a third of its own height, when the window has the room, except on the
  women's high-top 525, where it stays at the top (see DROP_SHARE_BY_PRODUCT). On the others the
  collar clips wording that sits at the very top of the window on a high-top; see the Paper Forest
  lessons). If there is no room at full size it is made up to 8% smaller to make some. The report says
  how far it moved.
- Letters are set as large as the window allows. When the best size is under MIN_LETTER_MM the
  wording is too long for the tongue, and the report says so, with the size it got.

A customer's logo picture is never changed: this only touches wording the shoe draws itself.
"""

from __future__ import annotations

import colorsys
import itertools
import math
from pathlib import Path

import numpy as np

import board
import scene as scene_mod
from measure_checks import MIN_CONTRAST_L, MIN_LETTER_MM, _lab
from template_record import design_dir

MAX_LINES = 3
ACCENT_HUE = (20, 60)       # degrees: orange through gold and yellow
ACCENT_SATURATION = 0.5
LINE_GAIN = 1.05            # another line must make the letters at least this much larger
DROP_SHARE = 1 / 3          # move the wording down by this share of its own height, room allowing
# Women's high-top (525): the customer's photos of Surf Monster showed the wording clear of the collar and
# cut off at its sides instead, so it stays at the top of the window. The men's 513 and the low-tops keep the drop.
DROP_SHARE_BY_PRODUCT = {525: 0.0}
SHRINK_STEPS = (1.0, 0.98, 0.96, 0.94, 0.92)   # a little smaller is allowed to make room to drop


def _rgb(hex_color: str) -> np.ndarray:
    return np.array([int(hex_color[i:i + 2], 16) for i in (1, 3, 5)])


def _lightness(hex_color: str) -> float:
    return float(_lab(_rgb(hex_color))[0])


def _is_accent(hex_color: str) -> bool:
    r, g, b = (v / 255 for v in _rgb(hex_color))
    hue, saturation, value = colorsys.rgb_to_hsv(r, g, b)
    return ACCENT_HUE[0] <= hue * 360 <= ACCENT_HUE[1] and saturation >= ACCENT_SATURATION and value >= 0.55


def pick_colors(template: list[str], ground_rgb) -> dict:
    """The fill and outline for words over a ground color, from the text color template."""
    ground_l = float(_lab(np.array(ground_rgb, dtype=float))[0])
    template = [color.upper() for color in template]
    gap_of = lambda color: abs(_lightness(color) - ground_l)  # noqa: E731
    accents = sorted((c for c in template if _is_accent(c)), key=gap_of, reverse=True)
    order = accents + [c for c in template if c == "#FFFFFF"] + [c for c in template if c != "#FFFFFF" and not _is_accent(c)]
    gaps = {color: gap_of(color) for color in order}
    fill = next((color for color in order if gaps[color] >= MIN_CONTRAST_L), None)
    enough = fill is not None
    if fill is None:
        fill = max(order, key=lambda color: gaps[color])
    others = [c for c in template if c != fill] or ["#000000"]
    stroke = max(others, key=lambda color: abs(_lightness(color) - _lightness(fill)))
    return {"fill": fill, "stroke": stroke, "lightness_gap": round(gaps[fill], 1), "enough_contrast": enough}


def _breaks(words: list[str]) -> list[str]:
    """Every way to set the words on one to MAX_LINES lines, fewest lines first."""
    out = []
    for lines in range(1, min(MAX_LINES, len(words)) + 1):
        for cuts in itertools.combinations(range(1, len(words)), lines - 1):
            edges = (0, *cuts, len(words))
            out.append("\n".join(" ".join(words[a:b]) for a, b in zip(edges[:-1], edges[1:])))
    return out


def _largest_scale(scene: dict, layer: dict, zone) -> float:
    """The biggest scale at which the logo's ink stays inside the zone. 0 when it never fits."""
    layer["scale"] = 0.05
    if not board.logo_fits(scene, layer, zone):
        return 0.0
    low, high = 0.05, 8.0
    for _ in range(14):
        mid = (low + high) / 2
        layer["scale"] = mid
        if board.logo_fits(scene, layer, zone):
            low = mid
        else:
            high = mid
    return low


def _ground(scene: dict, zone) -> np.ndarray:
    """The mean color of everything under the logo, over the logo window."""
    below = {**scene, "layers": [item for item in scene["layers"] if item["kind"] != "logo"]}
    art = np.asarray(scene_mod.composite(below))
    window = np.asarray(zone.convert("L")) >= 128
    region = window & (art[..., 3] > 200)
    return art[..., :3][region].mean(axis=0) if region.any() else np.array([128.0, 128.0, 128.0])


def apply_tongue_text(root: Path, slug: str, scene: dict, text: str) -> dict:
    """Write the wording into the tongue scene's logo layer, in place. Returns what was decided."""
    layer = next((item for item in scene["layers"] if item["kind"] == "logo" and item.get("placement") == "tongue"), None)
    if layer is None:
        raise SystemExit("This tongue scene has no logo spot for wording.")
    if layer.get("file"):
        return {"skipped": "The design has a logo picture on the tongue. It was left as it is."}
    words = text.split()
    if not words:
        raise SystemExit("The tongue wording is empty.")
    zone = board.logo_zone(root, slug, "R", "tongue", int(scene["print_px"]))
    palette_file = design_dir(root, slug) / "01-concept" / "palette.md"
    template = [row["hex"] for row in board._palette_rows(palette_file.read_text(encoding="utf-8"))] \
        if palette_file.is_file() else []
    template = template or ["#FFFFFF", "#000000"]
    colors = pick_colors(template, _ground(scene, zone))
    layer.update({"text": text, "fill": colors["fill"], "stroke": colors["stroke"], "stroke_mm": 0.5,
                  "size_mm": 10, "scale": 1, "rotation": layer.get("rotation", 0)})
    best_text, best_scale = None, 0.0
    for candidate in _breaks(words):
        layer["text"] = candidate
        scale = _largest_scale(scene, layer, zone)
        if best_text is None or scale > best_scale * LINE_GAIN:
            best_text, best_scale = candidate, scale
    if best_scale <= 0:
        raise SystemExit("The wording does not fit the tongue window at any size. Shorten it.")
    layer["text"] = best_text
    top_y = layer["y"]
    drop_share = DROP_SHARE_BY_PRODUCT.get(board.product_id_of(root, slug), DROP_SHARE)
    base_scale = math.floor(best_scale * 1000) / 1000
    best_drop, best_pick = -1.0, (base_scale, top_y)
    for shrink in SHRINK_STEPS:
        scale = math.floor(base_scale * shrink * 1000) / 1000
        layer["scale"] = scale
        want = layer["size_mm"] * scale * drop_share
        for part in (1.0, 0.75, 0.5, 0.25, 0.0):
            layer["y"] = top_y + want * part
            if board.logo_fits(scene, layer, zone):
                if want * part > best_drop + 1e-6:
                    best_drop, best_pick = want * part, (scale, layer["y"])
                break
        if best_drop >= want - 1e-6:
            break
    layer["scale"], layer["y"] = best_pick
    height = layer["size_mm"] * layer["scale"]
    report = {"text": best_text.replace("\n", " / "), "lines": best_text.count("\n") + 1,
              "fill": colors["fill"], "stroke": colors["stroke"], "lightness_gap": colors["lightness_gap"],
              "letter_height_mm": round(height, 1), "dropped_mm": round(layer["y"] - top_y, 1), "warnings": []}
    if height < MIN_LETTER_MM:
        report["warnings"].append(
            f"The letters came out {height:.1f} mm, under the {MIN_LETTER_MM:g} mm minimum. The wording is too long for the tongue; shorten it.")
    if not colors["enough_contrast"]:
        report["warnings"].append(
            f"No color in the text color template stands out from the tongue by {MIN_CONTRAST_L:g} lightness points. "
            f"Best was {colors['fill']} at {colors['lightness_gap']}. Change the tongue backdrop or add a color.")
    return report
