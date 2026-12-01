"""Generate one picture with a Gemini image model and save it in the design's assets/raw folder.

The prompt and any reference pictures go to Google. Nothing is sent without --yes, which
the agent passes only after the customer has seen the prompt and approved it. Apply the
content rule to the prompt and to every reference first. Files are never overwritten.

Every picture that comes back is written down in designs/<slug>/picture-prompts.md: the
prompt, the model, the references and the date, so the picture can be made again.

A stage of pictures (concepts, reference views, panel paintings) is approved once, not one
batch at a time:

    gen_image.py stage   --slug S --stage concepts --file prompts.json   list every prompt; nothing is sent
    gen_image.py approve --slug S --stage concepts                       after the customer's one yes
    gen_image.py run     --slug S --stage concepts                       send the approved prompts

prompts.json is a list of {"name", "prompt", "refs": [files]}. The approval covers exactly those
prompts and reference pictures. A prompt that was changed, or one that was never listed, is refused.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import sys
import time
from pathlib import Path

import requests

from printful_http import load_env, repo_root
from template_record import design_dir

DEFAULT_MODEL = "gemini-3.1-flash-image"
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def _next_file(folder: Path, name: str) -> Path:
    first = folder / f"{name}.png"
    if not first.exists():
        return first
    number = 2
    while (folder / f"{name}-{number:02d}.png").exists():
        number += 1
    return folder / f"{name}-{number:02d}.png"


PROMPTS_FILE = "picture-prompts.md"


def record_prompt(
    root: Path, slug: str, picture: str, prompt: str, refs: list, model: str, day: str | None = None, note: str = ""
) -> Path:
    """Add one picture's prompt to the design's picture-prompts.md. Earlier entries are never changed."""
    design = design_dir(root, slug)
    path = design / PROMPTS_FILE
    day = day or time.strftime("%Y-%m-%d")
    if path.is_file():
        text = path.read_text(encoding="utf-8")
        text = re.sub(r"^\*\*Last updated\*\*: .*$", f"**Last updated**: {day}", text, count=1, flags=re.M)
    else:
        text = (
            f"# {slug} — picture prompts\n\n"
            "**Summary**: The words sent to the image model for each generated picture in this design, "
            "with the model and the reference pictures, so a picture can be made again.\n"
            "**Sources**: Written by `gen_image.py` each time a picture comes back.\n"
            f"**Last updated**: {day}\n\n---\n"
        )

    def shown(ref) -> str:
        ref = Path(ref)
        try:
            ref = ref.resolve().relative_to(root.resolve())
        except ValueError:
            pass
        return str(ref).replace("\\", "/")

    lines = [f"\n## {Path(picture).name} — {day}\n", f"- **Picture:** `{shown(picture)}`", f"- **Model:** {model}"]
    lines.append("- **References:** " + (", ".join(f"`{shown(ref)}`" for ref in refs) if refs else "none"))
    if note:
        lines.append(f"- **Note:** {note}")
    lines += ["", "**Prompt:**", "", *("> " + line if line else ">" for line in prompt.strip().splitlines()), ""]
    path.write_text(text.rstrip("\n") + "\n" + "\n".join(lines), encoding="utf-8", newline="\n")
    return path


ASPECTS = ("1:1", "3:2", "2:3", "4:3", "3:4", "16:9", "9:16", "21:9")
SIZES = ("1K", "2K", "4K")


def build_body(prompt: str, refs: list[Path], aspect: str | None = None, size: str | None = None) -> dict:
    """aspect and size are for a picture that must be wide or large (a backdrop to drape over a piece)."""
    parts: list[dict] = [{"text": prompt}]
    for ref in refs:
        mime = mimetypes.guess_type(ref.name)[0] or "image/png"
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(ref.read_bytes()).decode()}})
    config: dict = {"responseModalities": ["TEXT", "IMAGE"]}
    shape = {key: value for key, value in (("aspectRatio", aspect), ("imageSize", size)) if value}
    if shape:
        config["imageConfig"] = shape
    return {"contents": [{"parts": parts}], "generationConfig": config}


def generate(root: Path, slug: str, name: str, prompt: str, refs: list[Path], model: str,
             aspect: str | None = None, size: str | None = None) -> Path:
    load_env()
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise SystemExit("Set GEMINI_API_KEY in the environment or in .env at the repo root.")
    try:
        response = requests.post(
            ENDPOINT.format(model=model),
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            data=json.dumps(build_body(prompt, refs, aspect, size)),
            timeout=180,
        )
    except requests.RequestException as exc:
        # The key is in a header, never in the URL, so the error's own words do not carry it.
        raise SystemExit(f"Gemini could not be reached for {name}: {type(exc).__name__}. Nothing was saved; "
                         "run it again.") from exc
    if response.status_code != 200:
        # The key is in a header, never in the URL, so this message does not carry it.
        raise SystemExit(f"Gemini returned {response.status_code}: {response.text[:600]}")
    try:
        answer = response.json()
    except ValueError:
        answer = {}
    if not isinstance(answer, dict):
        answer = {}
    first = (answer.get("candidates") or [{}])[0] or {}
    parts = (first.get("content") or {}).get("parts") or []
    for part in parts:
        data = (part.get("inlineData") or part.get("inline_data") or {}).get("data")
        if data:
            folder = design_dir(root, slug) / "assets" / "raw"
            folder.mkdir(parents=True, exist_ok=True)
            out = _next_file(folder, name)
            out.write_bytes(base64.b64decode(data))
            asked = ", ".join(item for item in (aspect, size) if item)
            record_prompt(root, slug, out, prompt, refs, model, note=f"Asked for {asked}." if asked else "")
            return out
    text = " ".join(part.get("text", "") for part in parts).strip()
    # A refused prompt comes back with no picture and its reason beside it, not in the text.
    why = (answer.get("promptFeedback") or {}).get("blockReason") or first.get("finishReason") or ""
    reason = f"Reason given: {why}. " if why and why != "STOP" else ""
    raise SystemExit(f"Gemini returned no picture. {reason}{text[:400]}".rstrip())


STAGES_FILE = "picture-stages.json"
STAGE_NAMES = ("concepts", "views", "panels")

# Added to every concept prompt when it is sent, so it cannot be forgotten or reworded. A concept is a picture of
# a shoe; the scene belongs on the canvas, not behind it. Staging prints it, so the customer's yes covers it.
CONCEPT_BACKGROUND = (
    "Background: the shoe stands alone on a plain, flat, seamless light grey studio background (#E6E6E6), with only "
    "a soft contact shadow under the sole. The painted scene exists only on the shoe's canvas. Nothing from the scene "
    "appears behind, around or under the shoe, and the scene is not continued as a band, strip or panorama behind it: "
    "no scenery, no sky, no ground, no props, no pattern, no gradient, no text."
)
BACKGROUND_TRIES = 2  # a concept that comes back with a scene behind the shoe is made once more


def sent_prompt(stage: str, prompt: str) -> str:
    """The words that go to the model: the approved prompt, plus the fixed background sentence for a concept."""
    return f"{prompt.rstrip()} {CONCEPT_BACKGROUND}" if stage == "concepts" else prompt


def background_is_plain(picture: Path, frame: float = 0.04, tolerance: int = 38, share: float = 0.85) -> bool:
    """True when each side of the picture's outer frame is nearly one color: a studio background, not a scene.

    The usual miss is the scene painted as a wide band behind the shoe, which reaches the left and right sides
    only, so each side is judged on its own. Measured on the 44 concepts saved by 2026-11-19: the four with a
    band scored 0.36 to 0.59 on their worst side, every plain one 0.94 or more.
    """
    import numpy as np
    from PIL import Image

    with Image.open(picture) as source:
        small = source.convert("RGB")
        small.thumbnail((400, 400))
        pixels = np.asarray(small).astype(int)
    band = max(1, round(min(pixels.shape[:2]) * frame))
    sides = [pixels[:band].reshape(-1, 3), pixels[-band:].reshape(-1, 3),
             pixels[:, :band].reshape(-1, 3), pixels[:, -band:].reshape(-1, 3)]
    middle = np.median(np.concatenate(sides), axis=0)
    return min(float((np.abs(side - middle).max(axis=1) <= tolerance).mean()) for side in sides) >= share


def _rel(root: Path, ref) -> str:
    ref = Path(ref)
    try:
        ref = ref.resolve().relative_to(root.resolve())
    except ValueError:
        pass
    return str(ref).replace("\\", "/")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _stages(root: Path, slug: str) -> dict:
    path = design_dir(root, slug) / STAGES_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _save_stages(root: Path, slug: str, stages: dict) -> None:
    path = design_dir(root, slug) / STAGES_FILE
    path.write_text(json.dumps(stages, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _item(root: Path, name: str, prompt: str, refs: list) -> dict:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name or ""):
        raise SystemExit(f"{name!r} is not a picture name. Use lowercase letters, numbers and hyphens.")
    if not str(prompt or "").strip():
        raise SystemExit(f"The prompt for {name} is empty.")
    shown = []
    for ref in refs or []:
        path = Path(ref)
        if not path.is_file():
            raise SystemExit(f"Reference {ref} for {name} is not a file.")
        shown.append({"file": _rel(root, path), "sha": _digest(path)})
    return {"name": name, "prompt": str(prompt).strip(), "refs": shown, "done": None}


SHOW_PAGE = ("In your message, give one plain line per picture saying what it shows, name any reference picture, "
             "and link this page for the exact words. Do not paste the prompts into the chat.")


def prompts_page(root: Path, slug: str, stage: str) -> Path:
    """Where the customer reads a stage's exact prompts."""
    return design_dir(root, slug) / f"prompts-{stage}.md"


def write_prompts_page(root: Path, slug: str, stage: str, entry: dict) -> Path:
    """The page the customer's yes covers: every prompt as it will be sent, and every reference picture."""
    page = prompts_page(root, slug, stage)
    count = len(entry["items"])
    status = (f"Approved {entry['approved_at']}." if entry.get("approved")
              else "Waiting for your yes. Nothing has been sent.")
    lines = [f"# Prompts for the {stage} stage", "",
             f"**Summary**: The exact words for {count} picture{'s' if count != 1 else ''}, as they go to Google's image model.",
             f"**Sources**: (source: designs/{slug}/{STAGES_FILE})",
             f"**Last updated**: {time.strftime('%Y-%m-%d')}", "", "---", "", status, ""]
    if entry.get("gate_skipped"):
        lines += [f"A placement check was skipped for this stage: {entry['gate_skipped']}", ""]
    for number, item in enumerate(entry["items"], 1):
        lines += [f"## {number}. {item['name']}", "", sent_prompt(stage, item["prompt"]), ""]
        if item["refs"]:
            lines.append("Reference pictures sent with it:")
            for ref in item["refs"]:
                link = os.path.relpath(root / ref["file"], page.parent).replace("\\", "/")
                lines.append(f"- [{Path(ref['file']).name}]({link})")
        else:
            lines.append("No reference picture is sent with it.")
        lines.append("")
    page.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return page


def stage_prompts(root: Path, slug: str, stage: str, items: list[dict], gate_skip: str | None = None,
                  gate: bool = False) -> dict:
    """List a stage's prompts for the customer. Nothing is sent. Any earlier approval of the stage is dropped.

    gate=True (the `stage` command, for prompts an agent wrote) runs prompt_gate.check on a lace-up's concepts and
    panels stage and refuses until the measured review exists and the prompts pass. gate_skip is a reason, recorded.
    """
    if stage not in STAGE_NAMES:
        raise SystemExit(f"The stage is one of {', '.join(STAGE_NAMES)}.")
    if not items:
        raise SystemExit("A stage needs at least one prompt.")
    listed = [_item(root, item.get("name"), item.get("prompt"), item.get("refs")) for item in items]
    names = [item["name"] for item in listed]
    if len(set(names)) != len(names):
        raise SystemExit("Two prompts in a stage share a picture name.")
    import agent_runs  # here, not at the top, as intake is below
    for item in listed:
        # Every prompt passes here on its way to Google, whoever wrote it, so the content rule is applied here too.
        hit = agent_runs.content_rule_hit(item["prompt"])
        if hit:
            raise SystemExit(f"The content rule blocks the prompt for {item['name']} ({hit}). "
                             "Change the idea. Nothing was staged or sent.")
    import intake  # here, not at the top: intake's own imports are heavier than a single picture needs
    unanswered = intake.gate_problems(root, slug, stage)
    if unanswered:
        raise SystemExit("This stage cannot be staged yet. Nothing was staged or sent.\n- " + "\n- ".join(unanswered))
    review = ""
    if gate and not gate_skip:
        import prompt_gate
        problems, review = prompt_gate.check(root, slug, stage, listed)
        if problems:
            lines = "\n- ".join(problems)
            raise SystemExit(f"The prompt gate refused this stage. Fix these, then stage again:\n- {lines}\n"
                             "(See lace-up-prompt-checklist.md. Nothing was staged or sent.)")
    stages = _stages(root, slug)
    stages[stage] = {"approved": False, "approved_at": None, "items": listed}
    if gate_skip:
        stages[stage]["gate_skipped"] = gate_skip
    if review:
        stages[stage]["review"] = review
    _save_stages(root, slug, stages)
    write_prompts_page(root, slug, stage, stages[stage])
    return stages[stage]


def approve_stage(root: Path, slug: str, stage: str) -> dict:
    """Record the customer's one yes for every prompt and reference picture listed in the stage."""
    stages = _stages(root, slug)
    entry = stages.get(stage)
    if not entry:
        raise SystemExit(f"Nothing is staged for {stage}. Run stage first and show the customer the list.")
    for item in entry["items"]:
        for ref in item["refs"]:
            path = root / ref["file"]
            if not path.is_file() or _digest(path) != ref["sha"]:
                raise SystemExit(f"{ref['file']} changed since it was staged. Stage {stage} again.")
    entry["approved"] = True
    entry["approved_at"] = time.strftime("%Y-%m-%d %H:%M")
    _save_stages(root, slug, stages)
    write_prompts_page(root, slug, stage, entry)
    return entry


def approved_item(root: Path, slug: str, stage: str, name: str, prompt: str, refs: list) -> dict:
    """The approved entry that matches this picture exactly, or a refusal that says why."""
    entry = _stages(root, slug).get(stage)
    if not entry or not entry.get("approved"):
        raise SystemExit(f"The {stage} stage is not approved. Stage it, link the customer its prompts page, and approve it.")
    match =next((item for item in entry["items"] if item["name"] == name), None)
    if match is None:
        raise SystemExit(f"{name} is not in the approved {stage} stage. Stage it again with this picture added.")
    if match["prompt"] != str(prompt).strip():
        raise SystemExit(f"The prompt for {name} is not the one the customer approved. Stage {stage} again.")
    now = {ref["file"]: ref["sha"] for ref in _item(root, name, prompt, refs)["refs"]}
    if now != {ref["file"]: ref["sha"] for ref in match["refs"]}:
        raise SystemExit(f"The reference pictures for {name} are not the ones the customer approved. Stage {stage} again.")
    return match


def run_stage(root: Path, slug: str, stage: str, model: str, say=print) -> list[str]:
    """Send every approved prompt in the stage that has no picture yet. A failure stops the run; run it again to go on."""
    entry = _stages(root, slug).get(stage)
    if not entry or not entry.get("approved"):
        raise SystemExit(f"The {stage} stage is not approved. Stage it, link the customer its prompts page, and approve it.")
    made = []
    for item in entry["items"]:
        if item["done"]:
            say(f"{item['name']}: already made ({item['done']})")
            continue
        refs = [root / ref["file"] for ref in item["refs"]]
        approved_item(root, slug, stage, item["name"], item["prompt"], refs)
        plain = True
        for attempt in range(BACKGROUND_TRIES if stage == "concepts" else 1):
            out = generate(root, slug, item["name"], sent_prompt(stage, item["prompt"]), refs, model)
            plain = stage != "concepts" or background_is_plain(out)
            if plain:
                break
            say(f"{item['name']}: {_rel(root, out)} came back with a scene behind the shoe"
                + ("; making it once more." if attempt + 1 < BACKGROUND_TRIES else "."))
        stages = _stages(root, slug)
        for current in stages[stage]["items"]:
            if current["name"] == item["name"]:
                current["done"] = _rel(root, out)
                if not plain:
                    current["background"] = "not plain"
        _save_stages(root, slug, stages)
        made.append(_rel(root, out))
        say(f"{item['name']}: {made[-1]}" + ("" if plain else
            "  BACKGROUND NOT PLAIN: tell the customer in a line that the scene behind this shoe is not part of the "
            "design, or leave this concept off the sheet."))
    return made


def _stage_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gen_image.py " + argv[0])
    parser.add_argument("--slug", required=True)
    parser.add_argument("--stage", required=True, choices=STAGE_NAMES)
    parser.add_argument("--file", help="stage only: a JSON list of {name, prompt, refs}.")
    parser.add_argument("--skip-gate", metavar="REASON", help="stage only: skip the lace-up prompt gate. The reason is recorded and shown to the customer.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args(argv[1:])
    root = repo_root()
    if argv[0] == "stage":
        if not args.file:
            raise SystemExit("stage needs --file with the prompts.")
        entry = stage_prompts(root, args.slug, args.stage, json.loads(Path(args.file).read_text(encoding="utf-8")),
                              gate_skip=args.skip_gate, gate=True)
        print(f"Stage {args.stage}: {len(entry['items'])} pictures. Model {args.model}. Nothing was sent.\n")
        if entry.get("gate_skipped"):
            print(f"PROMPT GATE SKIPPED: {entry['gate_skipped']}. Tell the customer.\n")
        if entry.get("review"):
            # The review and its numbers are the agent's working notes. Only what the shoe
            # will hide under the chosen risk level is the customer's business.
            _, found, hidden = entry["review"].partition("\nRisk setting:")
            print("Prompt gate passed. The measured review is for you only: do not show the customer the review, "
                  "or its numbers.\n")
            if found:
                print("Tell the customer each of these in one plain line (no percentages):\nRisk setting:" + hidden.rstrip() + "\n")
        import intake
        toe = intake.answer_of(root, args.slug, intake.TOE) if args.stage == "panels" else None
        if toe:
            print(f"Toe end, as the customer chose: {toe}\nCheck that the outside prompt asks for exactly that.\n")
        for item in entry["items"]:
            refs = [ref["file"] for ref in item["refs"]] or "none"
            print(f"- {item['name']}\n  references: {refs}\n  prompt: {item['prompt']}\n")
        if args.stage == "concepts":
            print(f"Added to the end of every concept prompt when it is sent (the page includes it):\n  {CONCEPT_BACKGROUND}\n")
        print(f"The list above is for you. The customer's page: {_rel(root, prompts_page(root, args.slug, args.stage))}\n{SHOW_PAGE}\n"
              f"After one yes, run: gen_image.py approve --slug {args.slug} --stage {args.stage}")
    elif argv[0] == "approve":
        entry = approve_stage(root, args.slug, args.stage)
        print(f"Approved {len(entry['items'])} prompts for {args.stage} at {entry['approved_at']}.")
    else:
        made = run_stage(root, args.slug, args.stage, args.model)
        print(json.dumps({"stage": args.stage, "made": made}, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    given = sys.argv[1:] if argv is None else argv
    if given and given[0] in ("stage", "approve", "run"):
        return _stage_main(given)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", required=True)
    parser.add_argument("--name", required=True, help="Output name, lowercase-hyphens.")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--ref", action="append", default=[], help="A reference picture. Repeatable.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--aspect", choices=ASPECTS, help="The picture's shape, width to height. Left out: the model's own.")
    parser.add_argument("--size", choices=SIZES, help="How large the picture comes back. Left out: the model's own (about 1K).")
    parser.add_argument("--yes", action="store_true", help="The customer approved sending this prompt.")
    args = parser.parse_args(argv)
    root = repo_root()
    refs = [Path(item) for item in args.ref]
    for ref in refs:
        if not ref.is_file():
            raise SystemExit(f"Reference {ref} is not a file.")
    if not args.yes:
        print(f"Model: {args.model}\nShape and size: {args.aspect or 'as the model chooses'}, {args.size or 'as the model chooses'}\nReferences: {[str(r) for r in refs]}\nPrompt:\n{args.prompt}")
        raise SystemExit("Nothing was sent. Show this to the customer and run again with --yes.")
    out = generate(root, args.slug, args.name, args.prompt, refs, args.model, args.aspect, args.size)
    print(json.dumps({"file": str(out.relative_to(root)).replace("\\", "/"), "model": args.model}, indent=2))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
