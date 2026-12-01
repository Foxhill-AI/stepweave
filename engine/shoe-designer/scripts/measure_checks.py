"""Score an iteration's checklist from its pixels, so only the style check needs a person.

    measure_checks.py --slug S --iteration it001

Reads the saved right-shoe scenes (quarters and tongue), draws them, and measures six of the
seven Step 5 checks. Each result is pass or fail with the numbers behind it. `concept-style`
is left as null: whether the painting matches the concept is a look, not a measurement.

The result is written to 03-iterations/<it>/measured.json. It is evidence for a critique, not a
critique: critique.py still wants a score and all seven checks from whoever signs it.

What is measured, and the thresholds (edit the constants to tune):
- outside-seam: the outside quarter's front edge (where the laces show the tongue) and the
  tongue agree in color. CIE76 delta E at most TONGUE_DE.
- inside-seam: the same for the inside quarter, and the two quarters agree at the heel seam,
  both in mean color (HEEL_DE) and in how color runs up the edge (the horizon heights).
- clear-of-seams: no subject, word or logo comes within SEAM_MM of a piece's heel or toe end.
- safe-zone (layers named in --supporting, and layers saved with "supporting": true, are exempt): at most SAFE_OUTSIDE of each subject's pixels lie outside the dotted safe area.
  This also keeps subjects off the vent eyelets, which the safe area leaves out.
- sole-curve: lettering on the quarters fits the level stretch it runs along. None is a pass.
- lettering-colors: every word and logo color is in the design's text color template.
Extras (not part of the seven): coverage of each piece by the backdrops, letter height, and
how well a word stands out from what is under it.

A slip-on has one print file, a toe panel and a back panel, so two checks read differently:
- outside-seam and inside-seam: that end of the back panel and the toe panel's side color agree
  (SLIP_SEAM_DE). The guide does not say which side of the toe panel meets which end, so each end is
  compared with both sides together, and the difference between the toe's own two sides is reported.
- clear-of-seams: no subject, word or logo comes within SEAM_MM of the back panel's ends or of the
  toe panel's edge.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

import board
import panel_paint
import profiles
import scene as scene_mod
from printful_http import repo_root
from template_record import design_dir, iteration_dir, print_masks, product_id_of, safe_masks

TONGUE_DE = 18.0      # largest color distance between a quarter's front edge and the tongue
HEEL_DE = 12.0        # largest color distance between the two quarters at the heel seam
HEEL_PROFILE_DE = 16.0  # largest mean distance up the heel seam's edge, band by band
SEAM_MM = 10.0        # subjects stay this far from a piece's heel and toe ends
SAFE_OUTSIDE = 0.005  # share of a subject's pixels allowed outside the safe area
SAFE_OUTSIDE_TEXT = 0.03  # for words: the lettering line is allowed to run past the safe area's cautious toe end
EDGE_MM = 18.0        # width of the strip read along a piece's edge
MIN_LETTER_MM = 4.0
MIN_CONTRAST_L = 30.0  # lightness gap between a word and what is under it
COVERAGE = 0.995
SLIP_SEAM_DE = 18.0   # slip-on: largest color distance between a back panel's end and the toe panel's sides
SLIP_EDGE_MM = 6.0    # slip-on: width of the strip read at a seam, the strip the build takes its seam color from

CHECKS = ("outside-seam", "inside-seam", "clear-of-seams", "safe-zone", "sole-curve", "lettering-colors", "concept-style")


# ---------------------------------------------------------------- color

def _lab(rgb: np.ndarray) -> np.ndarray:
    """sRGB (0 to 255) to CIE Lab, D65."""
    c = rgb.astype(float) / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = c @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], axis=-1)


def _delta_e(a, b) -> float:
    return float(np.linalg.norm(_lab(np.array(a)) - _lab(np.array(b))))


def _hex(rgb) -> str:
    return "#%02X%02X%02X" % tuple(int(round(v)) for v in rgb)


def _mean_rgb(art: np.ndarray, where: np.ndarray) -> np.ndarray | None:
    """Mean color of the opaque pixels inside a boolean region. None when the region is empty."""
    region = where & (art[..., 3] > 200)
    return art[..., :3][region].mean(axis=0) if region.any() else None


def _edge(mask: Image.Image, side: str, band: int) -> np.ndarray:
    """A piece's left or right end, row by row, as a boolean square."""
    return np.asarray(panel_paint._edge_strip(mask.convert("L"), side, band)) >= 128


def _profile(art: np.ndarray, region: np.ndarray, bands: int = 10) -> list[np.ndarray | None]:
    """Mean color of a region in horizontal bands from its top to its bottom."""
    rows = np.where(region.any(axis=1))[0]
    if rows.size == 0:
        return []
    edges = np.linspace(rows[0], rows[-1] + 1, bands + 1).astype(int)
    out = []
    for top, bottom in zip(edges[:-1], edges[1:]):
        keep = np.zeros_like(region)
        keep[top:bottom] = region[top:bottom]
        out.append(_mean_rgb(art, keep))
    return out


# ---------------------------------------------------------------- scenes

def _load(root: Path, slug: str, iteration: str, part: str | None) -> tuple[dict, str]:
    """The right shoe's scene for one print file, from the newest iteration at or before this one.

    A print file nobody edited since an earlier iteration stays in that iteration's folder.
    """
    parent = design_dir(root, slug) / "03-iterations"
    names = sorted((p.name for p in parent.iterdir() if p.is_dir() and p.name <= iteration), reverse=True)
    for name in names:
        if scene_mod.scene_file(parent / name, slug, name, "R", part).is_file():
            return scene_mod.load_scene(parent / name, slug, name, "R", part), name
    raise SystemExit(f"No scene for the {part or 'quarters'} file at or before {iteration}.")


def _subjects(scene: dict) -> list[dict]:
    """The layers that carry a subject, words or a logo. Backdrops, fills and guides do not."""
    return [layer for layer in scene["layers"]
            if layer.get("visible", True) and not layer["name"].startswith("guide-")
            and layer["kind"] in ("image", "text", "logo", "polygon") and not layer.get("backdrop")]


def _alpha(scene: dict, layer: dict, masks) -> np.ndarray:
    art = scene_mod.render_layer(scene, layer["name"], masks)
    return np.asarray(art.getchannel("A")) > 128   # solid pixels; a soft glow does not count


def _sole_curve(scene: dict, where: str, along: str) -> dict:
    """Does each line of lettering on the main print file fit the stretch it runs along?"""
    words = [layer for layer in scene["layers"] if layer["kind"] == "text" and layer.get("visible", True)]
    misfits = []
    for layer in words:
        fit = scene_mod.lettering_fit(scene, layer["name"])
        if fit is not None and not fit["fits"]:
            misfits.append(f"{layer['name']} needs {fit['needs_mm']} mm, room {fit['room_mm']} mm")
    return _verdict(
        not misfits,
        f"No lettering on {where}." if not words else
        (f"Lettering fits {along}." if not misfits else "; ".join(misfits) + "."),
        {"words": [layer["name"] for layer in words]})


def _lettering_colors(root: Path, slug: str, scenes: tuple) -> dict:
    """Is every word and logo color in the design's text color template?"""
    palette_path = design_dir(root, slug) / "01-concept" / "palette.md"
    allowed = {row["hex"].upper() for row in board._palette_rows(palette_path.read_text(encoding="utf-8"))} \
        if palette_path.is_file() else set()
    allowed |= {"#FFFFFF", "#000000"}
    lettered = [(scene, layer) for scene in scenes for layer in scene["layers"]
                if layer["kind"] in ("text", "logo") and layer.get("visible", True)]
    bad = []
    for scene, layer in lettered:
        for role in ("fill", "stroke"):
            color = str(layer.get(role) or "").upper()
            if color and color not in allowed:
                bad.append(f"{layer['name']} {role} {color}")
    return _verdict(
        not bad,
        "No words or logos." if not lettered else
        ("All word and logo colors are in the text color template." if not bad else
         "Not in the text color template: " + ", ".join(bad) + "."),
        {"not_in_template": bad})


def _letters(scene: dict, masks, size: int) -> list[dict]:
    """Letter height and how far each word or logo stands out from what is under it."""
    out = []
    under = np.asarray(scene_mod.composite({**scene, "layers": [
        layer for layer in scene["layers"] if layer["kind"] not in ("text", "logo")]}))
    for layer in scene["layers"]:
        if layer["kind"] not in ("text", "logo") or not layer.get("visible", True):
            continue
        alpha = _alpha(scene, layer, masks)
        if not alpha.any():
            continue
        ys, xs = np.where(alpha)
        box = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)
        ground = _mean_rgb(under, _box_mask(size, box))
        fill = layer.get("fill")
        gap = None
        if ground is not None and fill:
            f = np.array([int(fill[i:i + 2], 16) for i in (1, 3, 5)])
            gap = round(abs(float(_lab(f)[0] - _lab(ground)[0])), 1)
        height = float(layer["size_mm"]) * float(layer.get("scale", 1)) if layer.get("size_mm") else None
        out.append({
            "layer": layer["name"], "height_mm": None if height is None else round(height, 1), "lightness_gap": gap,
            "ok": (height is None or height >= MIN_LETTER_MM) and (gap is None or gap >= MIN_CONTRAST_L)})
    return out


def measure_slip_on(root: Path, slug: str, iteration: str, supporting: tuple[str, ...] = ()) -> dict:
    """The same seven checks for a slip-on: one print file, a toe panel and a back panel."""
    product_id = product_id_of(root, slug)
    scene, came_from = _load(root, slug, iteration, None)
    size = int(scene["print_px"])
    ppm = size / float(scene["width_mm"])
    masks = print_masks("R", size, product_id)
    safe = safe_masks("R", size, product_id)
    art = np.asarray(scene_mod.composite(scene))
    pieces = {name: np.asarray(mask.convert("L")) >= 128 for name, mask in masks.items()}
    safe_px = {name: np.asarray(mask.convert("L")) >= 128 for name, mask in safe.items()}
    results: dict[str, dict] = {}

    # --- seams: each end of the back panel meets a side of the toe panel
    strip = max(4, round(SLIP_EDGE_MM * ppm))
    toe_side = {side: _mean_rgb(art, _edge(masks["toe"], side, strip) & pieces["toe"]) for side in ("left", "right")}
    toe_both = _mean_rgb(art, (_edge(masks["toe"], "left", strip) | _edge(masks["toe"], "right", strip)) & pieces["toe"])
    toe_gap = None if toe_side["left"] is None or toe_side["right"] is None else round(_delta_e(toe_side["left"], toe_side["right"]), 1)
    halves = panel_paint._record(root, slug).get("halves") or []
    outside = next((half["id"] for half in halves if half.get("outside_or_inside") == "outside"), "larger-x")
    ends = {"outside-seam": "right" if outside == "larger-x" else "left"}
    ends["inside-seam"] = "left" if ends["outside-seam"] == "right" else "right"
    reach = round(30 * ppm)
    for check, side in ends.items():
        end = _edge(masks["back"], side, strip) & pieces["back"]
        # Only what shows: the sole covers the panel below the safe area's bottom near that end.
        cols = np.where(pieces["back"].any(axis=0))[0]
        near = np.zeros((size, size), bool)
        if side == "right":
            near[:, cols[-1] - reach:] = True
        else:
            near[:, :cols[0] + reach] = True
        rows = np.where((safe_px["back"] & near).any(axis=1))[0]
        if rows.size:
            end[rows[-1] + 1:] = False
        rgb = _mean_rgb(art, end)
        gap = None if rgb is None or toe_both is None else round(_delta_e(rgb, toe_both), 1)
        results[check] = _verdict(
            gap is not None and gap <= SLIP_SEAM_DE,
            f"Back panel's {check.split('-')[0]} end vs the toe panel's sides: delta E {gap} (limit {SLIP_SEAM_DE}). "
            f"The toe panel's own two sides differ by {toe_gap}.",
            {"delta_e": gap, "toe_sides_delta_e": toe_gap, "end": side})

    # --- subjects: seams and safe area
    safe_all = safe_px["toe"] | safe_px["back"]
    seam_px = round(SEAM_MM * ppm)
    seam_zone = {
        "back": (_edge(masks["back"], "left", seam_px) | _edge(masks["back"], "right", seam_px)) & pieces["back"],
        "toe": (_edge(masks["toe"], "left", seam_px) | _edge(masks["toe"], "right", seam_px)) & pieces["toe"],
    }
    near_seam, outside_safe, notes_safe = [], [], []
    for layer in _subjects(scene):
        alpha = _alpha(scene, layer, masks)
        total = int(alpha.sum())
        if total == 0:
            continue
        share = float((alpha & ~safe_all).sum()) / total
        held = layer["name"] in supporting or bool(layer.get("supporting"))
        limit = SAFE_OUTSIDE_TEXT if layer["kind"] == "text" else SAFE_OUTSIDE
        if share > limit and not held:
            outside_safe.append(layer["name"])
        notes_safe.append(f"{layer['name']}: {share:.1%} outside" + (" (supporting art, allowed)" if held and share > limit else ""))
        for piece, zone in seam_zone.items():
            if (alpha & zone).any():
                near_seam.append(f"{layer['name']} on the {piece} panel")
    results["clear-of-seams"] = _verdict(
        not near_seam,
        ("Every subject and word stays at least %g mm from the back panel's ends and the toe panel's edge." % SEAM_MM)
        if not near_seam else "Within %g mm of a seam: %s." % (SEAM_MM, ", ".join(near_seam)),
        {"too_close": near_seam})
    results["safe-zone"] = _verdict(
        not outside_safe,
        "; ".join(notes_safe) + f" (limit {SAFE_OUTSIDE:.1%}, words {SAFE_OUTSIDE_TEXT:.0%})." if notes_safe else "No subjects to check.",
        {"outside_safe": outside_safe})

    # --- lettering
    results["sole-curve"] = _sole_curve(scene, "the back panel", "the half of the sole edge it runs along")
    results["lettering-colors"] = _lettering_colors(root, slug, (scene,))
    results["concept-style"] = {"pass": None, "note": "Needs a look: does the painting match the concept, and do the subjects read at shoe size?"}

    # --- extras
    extras: dict = {"coverage": {name: round(float((art[..., 3][mask] > 250).mean()), 4) for name, mask in pieces.items()},
                    "letters": _letters(scene, masks, size)}
    holes = [name for name, share in extras["coverage"].items() if share < COVERAGE]
    extras["coverage_ok"] = not holes
    extras["coverage_holes"] = holes

    failed = [name for name in CHECKS if results[name]["pass"] is False]
    out = {"iteration": iteration, "quarters_from": came_from, "checks": results, "extras": extras,
           "failed": failed, "needs_a_look": ["concept-style"],
           "thresholds": {"slip_seam_de": SLIP_SEAM_DE, "seam_mm": SEAM_MM, "safe_outside": SAFE_OUTSIDE}}
    path = iteration_dir(root, slug, iteration) / "measured.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return out


def measure(root: Path, slug: str, iteration: str, supporting: tuple[str, ...] = ()) -> dict:
    product_id = product_id_of(root, slug)
    if len(profiles.part_names(product_id)) == 1:
        return measure_slip_on(root, slug, iteration, supporting)
    quarters = profiles.main_part(product_id)
    tongue_name = next(name for name in profiles.part_names(product_id) if name != quarters)
    q_scene, q_from = _load(root, slug, iteration, None)
    t_scene, t_from = _load(root, slug, iteration, tongue_name)
    size = int(q_scene["print_px"])
    ppm = size / float(q_scene["width_mm"])
    q_masks = print_masks("R", size, product_id, quarters)
    t_masks = print_masks("R", size, product_id, tongue_name)
    q_safe = safe_masks("R", size, product_id, quarters)
    t_safe = safe_masks("R", size, product_id, tongue_name)
    q_art = np.asarray(scene_mod.composite(q_scene))
    t_art = np.asarray(scene_mod.composite(t_scene))
    band = max(4, round(EDGE_MM * ppm))
    pieces = {name: np.asarray(mask.convert("L")) >= 128 for name, mask in q_masks.items()}
    tongue_piece = np.zeros((size, size), bool)
    for mask in t_masks.values():
        tongue_piece |= np.asarray(mask.convert("L")) >= 128
    tongue_only = np.asarray(t_masks["tongue"].convert("L")) >= 128
    results: dict[str, dict] = {}

    # --- seams: the colors the laces and the heel bring together
    tongue_rgbs: list = []
    if "vamp" in t_masks:
        # A low-top's quarters meet the vamp along its two sides. The vamp carries the subject in its middle,
        # so read its side edges, and take the closer of the two.
        vamp = np.asarray(t_masks["vamp"].convert("L")) >= 128
        tongue_rgbs = [_mean_rgb(t_art, _edge(t_masks["vamp"], side, band) & vamp) for side in ("left", "right")]
    else:
        tongue_rgbs = [_mean_rgb(t_art, tongue_only)]
    tongue_rgbs = [rgb for rgb in tongue_rgbs if rgb is not None]
    tongue_rgb = tongue_rgbs[0] if tongue_rgbs else None
    # Only the rows above the sole line show; the picture below them is covered.
    shows = {}
    for piece, mask in q_safe.items():
        rows = np.zeros((size, size), bool)
        box = mask.getbbox()
        rows[box[1]:box[3] + 1] = True
        shows[piece] = rows
    front = {"outside": "right", "inside": "left"}   # the toe end of each piece, under the laces
    heel_end = {"outside": "left", "inside": "right"}
    fronts = {}
    for piece, side in front.items():
        rgb = _mean_rgb(q_art, _edge(q_masks[piece], side, band) & pieces[piece] & shows[piece])
        fronts[piece] = None if rgb is None or not tongue_rgbs else round(min(_delta_e(rgb, ref) for ref in tongue_rgbs), 1)
    results["outside-seam"] = _verdict(
        fronts["outside"] is not None and fronts["outside"] <= TONGUE_DE,
        f"Outside quarter's lace edge vs tongue: delta E {fronts['outside']} (limit {TONGUE_DE}).",
        {"delta_e": fronts["outside"]})
    heel_a = _mean_rgb(q_art, _edge(q_masks["outside"], heel_end["outside"], band) & pieces["outside"] & shows["outside"])
    heel_b = _mean_rgb(q_art, _edge(q_masks["inside"], heel_end["inside"], band) & pieces["inside"] & shows["inside"])
    heel = None if heel_a is None or heel_b is None else round(_delta_e(heel_a, heel_b), 1)
    prof_a = _profile(q_art, _edge(q_masks["outside"], heel_end["outside"], band) & pieces["outside"] & shows["outside"])
    prof_b = _profile(q_art, _edge(q_masks["inside"], heel_end["inside"], band) & pieces["inside"] & shows["inside"])
    # Align by position inside each piece's own height, since the pieces sit at different heights.
    pairs = [(a, b) for a, b in zip(prof_a, prof_b) if a is not None and b is not None]
    profile = round(float(np.mean([_delta_e(a, b) for a, b in pairs])), 1) if pairs else None
    inside_ok = (fronts["inside"] is not None and fronts["inside"] <= TONGUE_DE
                 and heel is not None and heel <= HEEL_DE and profile is not None and profile <= HEEL_PROFILE_DE)
    results["inside-seam"] = _verdict(
        inside_ok,
        f"Inside quarter's lace edge vs tongue: delta E {fronts['inside']} (limit {TONGUE_DE}). "
        f"Heel seam: mean delta E {heel} (limit {HEEL_DE}), up the edge {profile} (limit {HEEL_PROFILE_DE}).",
        {"inside_vs_tongue": fronts["inside"], "heel_delta_e": heel, "heel_profile_delta_e": profile})

    # --- subjects: seams and safe area
    safe_all = np.zeros((size, size), bool)
    for mask in q_safe.values():
        safe_all |= np.asarray(mask.convert("L")) >= 128
    tongue_safe = np.zeros((size, size), bool)
    for mask in t_safe.values():
        tongue_safe |= np.asarray(mask.convert("L")) >= 128
    near_seam, outside_safe, notes_seam, notes_safe = [], [], [], []
    seam_px = round(SEAM_MM * ppm)
    for scene, masks, safe, label in ((q_scene, q_masks, safe_all, "quarters"), (t_scene, t_masks, tongue_safe, "tongue")):
        for layer in _subjects(scene):
            alpha = _alpha(scene, layer, masks)
            total = int(alpha.sum())
            if total == 0:
                continue
            share = float((alpha & ~safe).sum()) / total
            held = layer["name"] in supporting or bool(layer.get("supporting"))
            limit = SAFE_OUTSIDE_TEXT if layer["kind"] == "text" else SAFE_OUTSIDE
            if share > limit and not held:
                outside_safe.append(layer["name"])
            notes_safe.append(f"{layer['name']} ({label}): {share:.1%} outside" + (" (supporting art, allowed)" if held and share > limit else ""))
            if label == "quarters":
                for piece, mask in pieces.items():
                    cols = np.where(mask.any(axis=0))[0]
                    left, right = cols[0], cols[-1]
                    zone = np.zeros_like(mask)
                    zone[:, left:left + seam_px] = True
                    zone[:, right - seam_px + 1:right + 1] = True
                    if (alpha & mask & zone).any():
                        near_seam.append(f"{layer['name']} on {piece}")
    results["clear-of-seams"] = _verdict(
        not near_seam,
        ("Every subject and word stays at least %g mm from the heel and toe ends." % SEAM_MM)
        if not near_seam else "Within %g mm of a piece's end: %s." % (SEAM_MM, ", ".join(near_seam)),
        {"too_close": near_seam})
    results["safe-zone"] = _verdict(
        not outside_safe,
        "; ".join(notes_safe) + f" (limit {SAFE_OUTSIDE:.1%}, words {SAFE_OUTSIDE_TEXT:.0%})." if notes_safe else "No subjects to check.",
        {"outside_safe": outside_safe})

    # --- lettering
    results["sole-curve"] = _sole_curve(q_scene, "the quarters", "the level stretch along the sole")
    results["lettering-colors"] = _lettering_colors(root, slug, (q_scene, t_scene))
    results["concept-style"] = {"pass": None, "note": "Needs a look: does the painting match the concept, and do the subjects read at shoe size?"}

    # --- extras
    extras: dict = {"coverage": {}, "letters": []}
    for name, mask in pieces.items():
        extras["coverage"][name] = round(float((q_art[..., 3][mask] > 250).mean()), 4)
    extras["coverage"]["tongue"] = round(float((t_art[..., 3][tongue_piece] > 250).mean()), 4)
    extras["letters"] = _letters(q_scene, q_masks, size) + _letters(t_scene, t_masks, size)
    holes = [name for name, share in extras["coverage"].items() if share < COVERAGE]
    extras["coverage_ok"] = not holes
    extras["coverage_holes"] = holes

    failed = [name for name in CHECKS if results[name]["pass"] is False]
    out = {"iteration": iteration, "quarters_from": q_from, "tongue_from": t_from, "checks": results, "extras": extras,
           "failed": failed, "needs_a_look": ["concept-style"],
           "thresholds": {"tongue_de": TONGUE_DE, "heel_de": HEEL_DE, "heel_profile_de": HEEL_PROFILE_DE,
                          "seam_mm": SEAM_MM, "safe_outside": SAFE_OUTSIDE}}
    path = iteration_dir(root, slug, iteration) / "measured.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return out


def _box_mask(size: int, box: tuple[int, int, int, int]) -> np.ndarray:
    mask = np.zeros((size, size), bool)
    mask[box[1]:box[3], box[0]:box[2]] = True
    return mask


def _verdict(ok: bool, note: str, data: dict) -> dict:
    return {"pass": bool(ok), "note": note, **data}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True)
    parser.add_argument("--iteration", required=True)
    parser.add_argument("--supporting", default="",
                        help="Comma-separated layer names that are supporting art. They may run past the safe line "
                             "toward the laces; the main subject and words may not.")
    args = parser.parse_args(argv)
    result = measure(repo_root(), args.slug, args.iteration, tuple(n for n in args.supporting.split(",") if n))
    for name in CHECKS:
        item = result["checks"][name]
        mark = "LOOK" if item["pass"] is None else "pass" if item["pass"] else "FAIL"
        print(f"{mark:4}  {name:17} {item['note']}")
    extras = result["extras"]
    print(f"\ncoverage: {extras['coverage']}" + ("" if extras["coverage_ok"] else f"  HOLES in {extras['coverage_holes']}"))
    for letter in extras["letters"]:
        print(f"letters: {letter['layer']} {letter['height_mm']} mm, lightness gap {letter['lightness_gap']}, {'ok' if letter['ok'] else 'CHECK'}")
    print(f"\nWrote measured.json. Failed: {result['failed'] or 'none'}. Needs a look: concept-style.")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
