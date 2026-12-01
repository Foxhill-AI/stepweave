"""Record a critique and apply only the transforms the user accepts.

The next iteration is a new folder. The reviewed iteration's scene is left
as it was. Mockups are requested only from public HTTPS URLs, using the
style ids saved in the catalog.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from mockup import _load_json, _require_https, main as request_mockups, require_style_ids, shoe_roles
from printful_http import repo_root
from PIL import Image

from scene import _asset_file, _layer, export_right, load_scene, move_layer, rotate_layer, scale_layer
from template_record import design_dir, iteration_dir

CHECKS = (
    "outside-seam",
    "inside-seam",
    "clear-of-seams",
    "safe-zone",
    "sole-curve",
    "lettering-colors",
    "concept-style",
)
# Critiques written before 2026-11-06 used this id for the style check.
LEGACY_CHECKS = {"bold-shapes": "concept-style"}
SCALE_RANGE = (0.5, 2.0)


def stop_rule_met(critique: dict) -> bool:
    checks = _checks(critique)
    score = _score(critique)
    return all(item["pass"] for item in checks) and score >= 8


def _score(critique: dict) -> float:
    try:
        score = float(critique["score"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit("The critique needs a score from 1 to 10.") from exc
    if score < 1 or score > 10:
        raise SystemExit("The critique needs a score from 1 to 10.")
    return score


def _checks(critique: dict) -> list[dict]:
    found = {LEGACY_CHECKS.get(item.get("id"), item.get("id")): item for item in critique.get("checks") or []}
    missing = [name for name in CHECKS if name not in found]
    if missing or len(found) != len(CHECKS):
        raise SystemExit(
            "A critique needs all 7 Step 5 checks: " + ", ".join(CHECKS) + "."
        )
    checks = []
    for name in CHECKS:
        item = found[name]
        if not isinstance(item.get("pass"), bool):
            raise SystemExit(f"The {name} check needs a pass or fail.")
        checks.append(item)
    return checks


def _proposals(critique: dict) -> list[dict]:
    proposals = critique.get("proposals") or []
    if not isinstance(proposals, list):
        raise SystemExit("Proposals must be a list.")
    seen = set()
    for proposal in proposals:
        name = str(proposal.get("id") or "")
        layer = str(proposal.get("layer") or "")
        if not name or not layer or name in seen:
            raise SystemExit("Each proposal needs its own id and layer.")
        seen.add(name)
        if layer.startswith("guide-"):
            raise SystemExit(f"{layer} is not a printable layer.")
        if proposal.get("scale_by") not in (None, ""):
            factor = float(proposal["scale_by"])
            if not SCALE_RANGE[0] <= factor <= SCALE_RANGE[1]:
                raise SystemExit(f"{name}: scale_by must be between 0.5 and 2.")
        if proposal.get("turn_deg") not in (None, "") and abs(float(proposal["turn_deg"])) > 180:
            raise SystemExit(f"{name}: turn_deg must be between -180 and 180.")
        if proposal.get("redraw") is not None and not str(proposal["redraw"]).strip():
            raise SystemExit(f"{name}: a redraw proposal needs a direction for the new picture.")
    return proposals


def describe(proposal: dict) -> str:
    """One line naming every change a proposal makes."""
    parts = []
    dx = float(proposal.get("dx_mm") or 0)
    dy = float(proposal.get("dy_mm") or 0)
    if dx or dy:
        parts.append(f"move dx {dx:g} mm, dy {dy:g} mm")
    if proposal.get("scale_by") not in (None, ""):
        parts.append(f"scale x{float(proposal['scale_by']):g}")
    if proposal.get("turn_deg") not in (None, ""):
        parts.append(f"turn {float(proposal['turn_deg']):g} deg")
    if proposal.get("redraw"):
        parts.append(f"redraw: {proposal['redraw']}")
    if proposal.get("file"):
        parts.append(f"new picture {proposal['file']}")
    return ", ".join(parts) or "no change"


def _swap_picture(scene: dict, name: str, file: str) -> None:
    """Put a redrawn picture in place. Width stays; height follows the new picture's shape."""
    layer = _layer(scene, name)
    if layer["kind"] != "image":
        raise SystemExit(f"{name} is not a picture, so it cannot be redrawn.")
    center = (
        float(layer.get("x", 0)) + float(layer["width"]) * float(layer.get("scale", 1)) / 2,
        float(layer.get("y", 0)) + float(layer["height"]) * float(layer.get("scale", 1)) / 2,
    )
    layer["file"] = file
    with Image.open(_asset_file(layer)) as art:
        aspect = art.height / art.width
    layer["height"] = round(float(layer["width"]) * aspect, 3)
    layer["y"] = round(center[1] - float(layer["height"]) * float(layer.get("scale", 1)) / 2, 3)
    layer["x"] = round(center[0] - float(layer["width"]) * float(layer.get("scale", 1)) / 2, 3)


def apply_decisions(scene: dict, critique: dict, decisions: dict) -> tuple[dict, list[dict]]:
    """Copy the scene and apply only the proposals that were accepted.

    A proposal can move, scale (scale_by), and turn (turn_deg) a layer. A redraw
    proposal is applied only once its new picture exists, named in its file field.
    """
    proposals = _proposals(critique)
    missing = [proposal["id"] for proposal in proposals if proposal["id"] not in decisions]
    if missing:
        raise SystemExit(
            "Accept or reject " + ", ".join(missing) + " before applying it."
        )
    updated = json.loads(json.dumps(scene))
    notes = []
    for proposal in proposals:
        accepted = bool(decisions[proposal["id"]])
        if accepted:
            name = proposal["layer"]
            if proposal.get("redraw"):
                if not proposal.get("file"):
                    raise SystemExit(f"{proposal['id']} asks for a redraw. Draw the new picture before applying it.")
                _swap_picture(updated, name, str(proposal["file"]))
            move_layer(
                updated,
                name,
                dx_mm=float(proposal.get("dx_mm") or 0),
                dy_mm=float(proposal.get("dy_mm") or 0),
            )
            if proposal.get("scale_by") not in (None, ""):
                current = float(_layer(updated, name).get("scale", 1))
                scale_layer(updated, name, current * float(proposal["scale_by"]))
            if proposal.get("turn_deg") not in (None, ""):
                current = float(_layer(updated, name).get("rotation") or 0)
                rotate_layer(updated, name, current + float(proposal["turn_deg"]))
        notes.append({**proposal, "accepted": accepted})
    return updated, notes


def _critique_markdown(critique: dict) -> str:
    lines = [
        "# Critique",
        "",
        f"Score: {_score(critique):g} / 10",
        "",
        "## Step 5 checks",
        "",
    ]
    for item in _checks(critique):
        state = "pass" if item["pass"] else "fail"
        note = item.get("note") or ""
        lines.append(f"- {item['id']}: {state}. {note}".rstrip())
    lines.extend(["", "## Proposed transforms", ""])
    for proposal in _proposals(critique):
        lines.append(
            f"- {proposal['id']}: {proposal['layer']} {describe(proposal)}. "
            f"{proposal.get('note') or ''}".rstrip()
        )
    lines.append("")
    if stop_rule_met(critique):
        lines.append("Stop rule met. All Step 5 checks pass and the score is 8 or higher.")
    else:
        lines.append("Stop rule is not met.")
    lines.append("")
    return "\n".join(lines)


def _changes_markdown(notes: list[dict]) -> str:
    lines = ["# Changes", ""]
    if not notes:
        lines.append("- No transforms were proposed.")
    for note in notes:
        if note["accepted"]:
            lines.append(f"- Accepted {note['id']}: {note['layer']} {describe(note)}.")
        else:
            lines.append(
                f"- Rejected {note['id']}: {note['layer']} {describe(note)}. "
                "It was not applied."
            )
    lines.append("")
    return "\n".join(lines)


def _write_review(folder: Path, critique: dict, notes: list[dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "critique.md").write_text(_critique_markdown(critique), encoding="utf-8")
    (folder / "changes.md").write_text(_changes_markdown(notes), encoding="utf-8")
    (folder / "critique.json").write_text(json.dumps(critique, indent=2), encoding="utf-8")


def prepare_mockup(root: Path, slug: str, urls_path: Path) -> list:
    """Check the URLs and the saved style ids. Do not upload."""
    catalog_path = design_dir(root, slug) / "02-template" / "catalog.json"
    catalog = _load_json(catalog_path)
    _require_https(_load_json(urls_path), shoe_roles(catalog))
    return require_style_ids(catalog)


def review(
    root: Path,
    slug: str,
    iteration: str,
    nxt: str,
    critique: dict,
    decisions: dict,
    urls_path: Path | None = None,
) -> Path:
    """Write the review on this iteration and export the next one from accepted moves."""
    _checks(critique)
    _score(critique)
    if urls_path is not None:
        prepare_mockup(root, slug, urls_path)
        request_mockups(["--slug", slug, "--iteration", iteration, "--urls", str(urls_path)])
    current = iteration_dir(root, slug, iteration)
    scene_path = current / f"{slug}_{iteration}_transforms.json"
    if not scene_path.is_file():
        raise SystemExit(f"Missing {scene_path}. Export the iteration before reviewing it.")
    before = scene_path.read_bytes()
    next_print = iteration_dir(root, slug, nxt) / "print" / f"{slug}_{nxt}_R.png"
    if next_print.exists():
        raise SystemExit(f"{next_print.name} already exists. Start a new iteration.")
    if stop_rule_met(critique):
        _write_review(current, critique, [])
        if scene_path.read_bytes() != before:
            raise SystemExit("The reviewed scene was changed.")
        raise SystemExit(
            "Stop rule met. All Step 5 checks pass and the score is 8 or higher. "
            "Do not start another iteration unless the customer asks to continue."
        )
    scene = load_scene(current, slug, iteration)
    updated, notes = apply_decisions(scene, critique, decisions)
    _write_review(current, critique, notes)
    if scene_path.read_bytes() != before:
        raise SystemExit("The reviewed scene was changed.")
    export_right(root, slug, nxt, updated)
    if scene_path.read_bytes() != before:
        raise SystemExit("The reviewed scene was changed.")
    return iteration_dir(root, slug, nxt)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply accepted critique transforms.")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--iteration", required=True)
    parser.add_argument("--next", required=True)
    parser.add_argument("--critique", required=True)
    parser.add_argument("--decisions", required=True)
    parser.add_argument("--urls", default="")
    args = parser.parse_args(argv)
    critique = _load_json(Path(args.critique))
    decisions = _load_json(Path(args.decisions))
    urls = Path(args.urls) if args.urls else None
    try:
        folder = review(
            repo_root(),
            args.slug,
            args.iteration,
            args.next,
            critique,
            decisions,
            urls,
        )
    except SystemExit as exc:
        message = str(exc)
        if message.startswith("Stop rule met"):
            print(message)
            return 0
        raise
    print(f"Next iteration: {folder}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
