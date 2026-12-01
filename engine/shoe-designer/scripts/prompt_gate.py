"""The prompt gate: a lace-up's concept and panel prompts cannot be staged until a measured review backs them.

Why it exists: the first agent to write Witches Paper Forest's concept prompts skipped the "write from the picture,
in percentages, keep key art clear of the top, the heel and the toe" lessons, because they were prose at the end of
a long file. This makes the lessons a check that fails.

`gen_image.py stage` calls check() for the concepts and panels stages of a high-top or low-top. It refuses to stage
until designs/<slug>/01-concept/prompt-review-<stage>.md exists and holds measured numbers, and each picture's prompt
passes the lint below. A slip-on, a views stage and the tongue picture are not checked.

The review file (see lace-up-prompt-checklist.md for the full steps):

    # Prompt review: concepts
    Reference read at full size: witches-paper-forest_concept-03.png
    Overlay: designs/<slug>/01-concept/measure/<picture>-overlay.json    (the line concept_overlay.py prints; numbers, no picture)
    Lost top margin: 0%     (percent of the picture cropped off the top; 0 when asked at the visible shape)
    Key items:
    - concept-05 | witch | key | x=30 y=66 w=24 h=30
    - concept-05 | path | support | x=62 y=80 w=35 h=40
    Toe zone: the last 15% across holds only calm trunk and floor.
    Stray marks ruled out: yes (no wires, power lines, leash)

x and y are the centre of the item and w and h its size, all in percent of the printed side (x from the heel, y from
the top), taken from the numbers concept_overlay.py prints. A `key` item (main subject, a moon or ball, a face, wording) must sit below the clear
line, off the heel band and out of the toe zone. A `support` item (path, trees, mist) may run anywhere.

Risk setting: the brief may hold a line `Risk: Safe`, `Risk: Bold` or `Risk: Wild` (Safe when absent). Safe refuses any
key item the shoe would hide. Bold and Wild only report those as warnings, and still refuse a `hero` item
(`- name | face of the captain | hero | x= y= w= h=`): faces, wording, and anything the customer said must stay visible.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from template_record import design_dir

CHECKED_STAGES = ("concepts", "panels")
LACE_UP_STYLES = ("high-top", "low-top")
CLEAR_BELOW = 15.0
HEEL_BAND = 8.0
TOE_ZONE = 15.0
# The inside quarter's front (left end of its picture) is under the laces, and its heel is at the right end.
# Its low vent eyelets sit around 60-75% across, 78-90% down.
INSIDE_FREE_LEFT = 33.0
INSIDE_TOWARD_HEEL = 55.0
INSIDE_HEEL_EDGE = 94.0
INSIDE_VENTS_BELOW = 78.0
KEY_LINE = re.compile(r"^-\s*(?P<item>[a-z0-9-]+)\s*\|\s*(?P<what>[^|]+?)\s*\|\s*(?P<kind>key|hero|support)\s*\|\s*(?P<nums>.+)$", re.I | re.M)


def is_lace_up(root: Path, slug: str) -> bool:
    path = design_dir(root, slug) / "01-concept" / "intake.json"
    if not path.is_file():
        return False
    style = (json.loads(path.read_text(encoding="utf-8")).get("shoe") or {}).get("style")
    return style in LACE_UP_STYLES


def risk_of(root: Path, slug: str) -> str:
    """The design's risk setting: the customer's recorded answer (intake.py answer --item risk), else a line
    'Risk: Safe|Bold|Wild' in the brief. Safe when absent."""
    record = design_dir(root, slug) / "01-concept" / "intake.json"
    if record.is_file():
        answer = ((json.loads(record.read_text(encoding="utf-8")).get("answers") or {}).get("risk") or {}).get("value")
        if answer:
            return answer.lower()
    path = design_dir(root, slug) / "01-concept" / "brief.md"
    if path.is_file():
        found = re.search(r"^\W*Risk\W*:\s*(safe|bold|wild)", path.read_text(encoding="utf-8"), re.I | re.M)
        if found:
            return found.group(1).lower()
    return "safe"


def review_path(root: Path, slug: str, stage: str) -> Path:
    return design_dir(root, slug) / "01-concept" / f"prompt-review-{stage}.md"


def _nums(text: str) -> dict[str, float]:
    return {k.lower(): float(v) for k, v in re.findall(r"\b([xywh])\s*=\s*(-?\d+(?:\.\d+)?)", text, re.I)}


def _clear_line(profile: list[float], lo: float, hi: float) -> float:
    span = profile[max(0, int(lo)):min(100, int(hi)) + 1] or [0.0]
    return max(span) + CLEAR_BELOW


def _checked(name: str, stage: str) -> bool:
    if "tongue" in name:
        return False
    return stage == "concepts" or "outside" in name or "vamp" in name


def _check_inside(name: str, prompt: str, entries: list[dict], risk: str) -> tuple[list[str], list[str]]:
    """The inside backdrop: its key items belong toward the heel (right end), clear of the laces (left third)
    and the vent eyelets (low). Same risk rules as the outside: Safe refuses, Bold and Wild warn, `hero` refuses."""
    problems: list[str] = []
    warnings: list[str] = []
    low = prompt.lower()
    if len(re.findall(r"\d+(?:\.\d+)?\s*%", prompt)) < 4:
        problems.append(f"{name}: give the centerpiece's position and size as percentages (at least four).")
    if "wide to 1 tall" not in low and "aspect" not in low:
        problems.append(f"{name}: ask for the visible shape ('about 2.11 wide to 1 tall').")
    if "saturated" not in low:
        problems.append(f"{name}: ask for saturated, high-contrast color and no pastel. The inside came back pale on Spirit of 76.")
    if not re.search(r"laces|left third", low):
        problems.append(f"{name}: say the left third is kept free because the laces cover it.")
    mine = [e for e in entries if e["item"].lower() == name.lower() and e["kind"].lower() in ("key", "hero")]
    if not mine:
        problems.append(f"Review: no '- {name} | <what> | key | x= y= w= h=' line. The inside's centerpiece must be measured too.")
    for e in mine:
        n = _nums(e["nums"])
        who = f"{name} / {e['what']}"
        if not all(k in n for k in "xywh"):
            problems.append(f"Review: {who}: give x=, y=, w= and h=.")
            continue
        left, right, bottom = n["x"] - n["w"] / 2, n["x"] + n["w"] / 2, n["y"] + n["h"] / 2
        for label, value in (("x", n["x"]), ("y", n["y"])):
            if not re.search(rf"(?<![\d.]){value:g}\s*%", prompt):
                problems.append(f"{who}: the prompt never says {label}={value:g}%. Copy the review's numbers into the prompt.")
        geometry: list[str] = []
        if left < INSIDE_FREE_LEFT:
            geometry.append(f"{who}: left edge {left:.0f}% reaches into the left third (first {INSIDE_FREE_LEFT:.0f}%), which the laces cover.")
        if n["x"] < INSIDE_TOWARD_HEEL:
            geometry.append(f"{who}: centre {n['x']:.0f}% across is not toward the heel (right end, past {INSIDE_TOWARD_HEEL:.0f}%).")
        if right > INSIDE_HEEL_EDGE:
            geometry.append(f"{who}: right edge {right:.0f}% runs into the heel seam (past {INSIDE_HEEL_EDGE:.0f}%).")
        if bottom > INSIDE_VENTS_BELOW:
            geometry.append(f"{who}: bottom edge {bottom:.0f}% is down where the vent eyelets sit (below {INSIDE_VENTS_BELOW:.0f}%).")
        if risk == "safe" or e["kind"].lower() == "hero":
            problems.extend(g + " Move it or make it smaller." for g in geometry)
        else:
            warnings.extend(geometry)
    return problems, warnings


def check(root: Path, slug: str, stage: str, items: list[dict]) -> tuple[list[str], str]:
    """Return (problems, review text). No problems means the stage may be staged."""
    if stage not in CHECKED_STAGES or not is_lace_up(root, slug):
        return [], ""
    problems: list[str] = []
    warnings: list[str] = []
    risk = risk_of(root, slug)
    path = review_path(root, slug, stage)
    if not path.is_file():
        return [f"Missing {path.relative_to(root)}. Run concept_overlay.py on the chosen concept, work from the numbers it prints, "
                f"then write the review (format: see prompt_gate.py and lace-up-prompt-checklist.md)."], ""
    review = path.read_text(encoding="utf-8")

    if not re.search(r"^Reference read at full size:\s*\S+", review, re.M):
        problems.append("Review: add 'Reference read at full size: <file>'. Look at the picture before writing positions.")
    overlay_line = re.search(r"^Overlay:\s*(\S+)", review, re.M)
    overlay_json = None
    if not overlay_line:
        problems.append("Review: add the 'Overlay: <file>' line concept_overlay.py prints, so positions come from its numbers.")
    else:
        # The measurement is the .json. A review may still name the grid picture an older run wrote; no picture is needed.
        named = root / overlay_line.group(1)
        meta = named.with_name(named.name.replace("-overlay.png", "-overlay.json"))
        if not meta.is_file():
            problems.append(f"Review: measurement {meta.name} does not exist. Run concept_overlay.py and copy its 'Overlay:' line.")
        else:
            overlay_json = json.loads(meta.read_text(encoding="utf-8"))
    if stage == "panels" and overlay_json and str(overlay_json.get("image", "")).startswith("designs/"):
        # Numbers say where the shoe hides art, not where things sit in the concept. A helper reads that off the grid.
        import concept_overlay

        missing = concept_overlay.reading_problem(root, slug, root / overlay_json["image"])
        if missing:
            problems.append("Reading: " + missing)
    lost = re.search(r"^Lost top margin:\s*(\d+(?:\.\d+)?)\s*%", review, re.M)
    if not lost:
        problems.append("Review: add 'Lost top margin: N%' (0 when the picture is asked for at the visible shape).")
    lost_pct = float(lost.group(1)) if lost else 0.0
    if not re.search(r"^Toe zone:\s*\S+", review, re.M):
        problems.append("Review: add 'Toe zone: ...' saying what the last 15% across holds.")
    if not re.search(r"^Stray marks ruled out:\s*yes", review, re.M | re.I):
        problems.append("Review: add 'Stray marks ruled out: yes (...)' once the prompts name wires, power lines and leashes.")

    entries = [m.groupdict() for m in KEY_LINE.finditer(review)]
    profile = overlay_json["top_edge_pct"] if overlay_json else None
    floor = overlay_json.get("bottom_edge_pct") if overlay_json else None   # a low-top: where the vamp covers the quarter

    for item in items:
        name, prompt = item["name"], item["prompt"]
        low = prompt.lower()
        if "tongue" in name:
            continue
        if "painted" not in low:
            problems.append(f"{name}: name the finish once ('painted softly, glow and layered depth, slightly misty') and use the same words in every panel.")
        if not re.search(r"wire|power line", low):
            problems.append(f"{name}: add 'no wires, no power lines, no leash' (the model draws them across the upper middle).")
        if stage == "panels" and "backdrop" in name and not re.search(r"\bno (words|lettering|letters)\b", low):
            warnings.append(f"{name}: this picture is asked to carry painted words. The left shoe is a mirror, so painted words read "
                            "backwards there until left_words.py flips them back after the stop. Words set as type do not have this problem.")
        if stage == "panels" and "inside" in name:
            more_problems, more_warnings = _check_inside(name, prompt, entries, risk)
            problems.extend(more_problems)
            warnings.extend(more_warnings)
            continue
        if not _checked(name, stage):
            continue
        if len(re.findall(r"\d+(?:\.\d+)?\s*%", prompt)) < 4:
            problems.append(f"{name}: give positions and sizes as percentages (at least four), from the numbers concept_overlay.py prints. Adjectives drift.")
        if "toe" not in low:
            problems.append(f"{name}: say what the toe end holds ('the last 15% before the toe cap is calm dark ...').")
        if not re.search(r"(below|from|under)[^.]{0,40}top|top edge", low):
            problems.append(f"{name}: say how far key art sits below the top ('at least 15% below the top edge').")
        if stage == "panels" and "wide to 1 tall" not in low and "aspect" not in low:
            problems.append(f"{name}: ask for the visible shape ('about 2.1 wide to 1 tall', from auto_scene.visible_aspect), not the box's.")
        mine = [e for e in entries if e["item"].lower() == name.lower()]
        keys = [e for e in mine if e["kind"].lower() in ("key", "hero")]
        if not keys:
            problems.append(f"Review: no '- {name} | <what> | key | x= y= w= h=' line. Every checked picture needs its key items measured.")
        for e in keys:
            n = _nums(e["nums"])
            if not all(k in n for k in "xywh"):
                problems.append(f"Review: {name} / {e['what']}: give x=, y=, w= and h= (percent of the printed side).")
                continue
            left, right = n["x"] - n["w"] / 2, n["x"] + n["w"] / 2
            top, bottom = n["y"] - n["h"] / 2, n["y"] + n["h"] / 2
            need_top = (_clear_line(profile, left, right) if profile else CLEAR_BELOW) + lost_pct
            who = f"{name} / {e['what']}"
            for label, value in (("x", n["x"]), ("y", n["y"])):
                if not re.search(rf"(?<![\d.]){value:g}\s*%", prompt):
                    problems.append(f"{who}: the prompt never says {label}={value:g}%. Copy the review's numbers into the prompt so the two agree.")
            # Where the shoe would hide it. Safe refuses for every key item; Bold and Wild only for a `hero`
            # (faces, words and anything the customer named), and report the rest as warnings.
            geometry: list[str] = []
            if top < need_top:
                geometry.append(f"{who}: top edge {top:.0f}% down is above the clear line ({need_top:.0f}%). The collar or laces cut it.")
            if left < HEEL_BAND:
                geometry.append(f"{who}: left edge {left:.0f}% is inside the heel band (first {HEEL_BAND:.0f}%); it wraps to the seam.")
            if right > 100 - TOE_ZONE:
                geometry.append(f"{who}: right edge {right:.0f}% is in the toe zone (past {100 - TOE_ZONE:.0f}%); the toe cap and laces cut it.")
            lowest = min(95.0, min(floor[max(0, int(left)):min(100, int(right)) + 1] or [95.0])) if floor else 95.0
            if bottom > lowest:
                geometry.append(f"{who}: bottom edge {bottom:.0f}% runs under the " + ("vamp or the sole" if floor else "foxing line")
                                + f"; keep feet and the base above {lowest:.0f}%.")
            if risk == "safe" or e["kind"].lower() == "hero":
                problems.extend(g + " Move it or make it smaller." for g in geometry)
            else:
                warnings.extend(geometry)
    if warnings:
        review += (f"\nRisk setting: {risk}. Not refused, because the customer chose it; the shoe will hide part of these "
                   f"(tell the customer in a line, or mark an item `hero` to protect it):\n" + "\n".join(f"- {w}" for w in warnings) + "\n")
    return problems, review
