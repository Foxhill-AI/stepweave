"""Designer board state: a working draft per shoe, the lettering palette, and layer previews.

The board edits a draft in designs/<slug>/board/. The iteration it came from is
the original for every layer reset. Saving writes a new iteration folder, so an
exported iteration is never overwritten.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import OrderedDict
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageStat

from scene import (
    _asset_file,
    _layer,
    _ppm,
    _product_id,
    lettering_mask,
    composite,
    export_scene,
    follow_right,
    scene_file,
    layer_center,
    latest_with,
    load_scene,
    print_file,
    scene_masks,
    scene_part,
    logo_art,
    logo_position,
    mirror_for_left,
    rotate_layer,
    scale_layer,
)
from template_record import (
    ITERATION,
    deepest_point,
    design_dir,
    catalog_print,
    guides_for,
    open_guide,
    print_mm,
    role_for,
    iteration_dir,
    print_masks,
    product_id_of,
    safe_masks,
)

PREVIEW_PX = 1200
SAFE_LINE = (22, 163, 74, 255)  # the green line the board draws around each safe area
MAX_COLORS = 30
WHITE = "#FFFFFF"
BLACK = "#000000"
HEX = re.compile(r"#[0-9A-Fa-f]{6}")
TEXT_FIELDS = {"text", "fill", "stroke", "size_mm", "offset_mm", "font"}
SYSTEM_FONTS = Path(r"C:\Windows\Fonts")
FONT_CHOICES = (
    ("Bold and clean", "arialbd.ttf", "Arial Bold"),
    ("Bold and clean", "ariblk.ttf", "Arial Black"),
    ("Bold and clean", "seguibl.ttf", "Segoe UI Black"),
    ("Bold and clean", "verdanab.ttf", "Verdana Bold"),
    ("Bold and clean", "trebucbd.ttf", "Trebuchet Bold"),
    ("Bold and clean", "FRAHV.TTF", "Franklin Gothic Heavy"),
    ("Bold and clean", "GILSANUB.TTF", "Gill Sans Ultra Bold"),
    ("Bold and clean", "impact.ttf", "Impact"),
    ("Display", "COOPBL.TTF", "Cooper Black"),
    ("Display", "ROCKEB.TTF", "Rockwell Extra Bold"),
    ("Display", "BRLNSB.TTF", "Berlin Sans Bold"),
    ("Display", "BAUHS93.TTF", "Bauhaus 93"),
    ("Display", "SHOWG.TTF", "Showcard Gothic"),
    ("Display", "STENCIL.TTF", "Stencil"),
    ("Display", "BROADW.TTF", "Broadway"),
    ("Script and fun", "BRUSHSCI.TTF", "Brush Script"),
    ("Script and fun", "FORTE.TTF", "Forte"),
    ("Script and fun", "JOKERMAN.TTF", "Jokerman"),
    ("Script and fun", "comicbd.ttf", "Comic Sans Bold"),
    ("Script and fun", "segoeprb.ttf", "Segoe Print Bold"),
    ("Serif", "georgiab.ttf", "Georgia Bold"),
    ("Serif", "timesbd.ttf", "Times Bold"),
)
PLACE_FIELDS = {"x", "y", "scale", "rotation", "visible", "width"}
EFFECT_FIELDS = {"opacity", "feather_mm", "glow", "gradient"}
LOGO_FIELDS = TEXT_FIELDS - {"offset_mm"}
import profiles  # noqa: E402

# The slip-on's spots, kept under their old name. Other shoes read theirs from the profile.
LOGO_SPOTS = profiles.PROFILES[574]["logo_spots"]


def _other_part(product_id: int, part: str | None) -> str | None:
    """None for the shoe's main print file, the part's name for any other."""
    return None if not part or part == profiles.main_part(product_id) else part

_lock = threading.RLock()
_previews: OrderedDict[str, tuple[bytes, list[int], list[float]]] = OrderedDict()


def _guide_layer(layer: dict) -> bool:
    return bool(layer.get("locked")) or layer["name"].startswith("guide-")


def draft_path(root: Path, slug: str, shoe: str = "R", part: str | None = None) -> Path:
    """`part` is None for the shoe's main print file."""
    return design_dir(root, slug) / "board" / f"draft_{shoe}{'-' + part if part else ''}.json"


def active_part(root: Path, slug: str) -> str:
    """The print file the board is editing. The main one unless another was chosen."""
    product_id = product_id_of(root, slug)
    path = design_dir(root, slug) / "board" / "active-part.txt"
    name = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    return name if name in profiles.part_names(product_id) else profiles.main_part(product_id)


def set_active_part(root: Path, slug: str, part: str) -> str:
    product_id = product_id_of(root, slug)
    profiles.part(product_id, part)
    path = design_dir(root, slug) / "board" / "active-part.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(part + "\n", encoding="utf-8")
    return part


def blank_scene(root: Path, slug: str, shoe: str, part: str | None = None) -> dict:
    """An empty scene for one print file: the locked guide, and the logo where the shoe carries one by default."""
    product_id = product_id_of(root, slug)
    name = part or profiles.main_part(product_id)
    print_px, dpi = catalog_print(root, slug, role_for(product_id, shoe, name))
    side = print_mm(print_px, dpi)
    scene = {
        "shoe": shoe,
        "product_id": product_id,
        "print_px": print_px,
        "dpi": dpi,
        "width_mm": side,
        "height_mm": side,
        "layers": [
            {"name": "guide-grid", "kind": "guide", "x": 0, "y": 0, "fill": "#FF00FF", "visible": True, "locked": True}
        ],
    }
    if _other_part(product_id, name):
        scene["part"] = name
    spot = profiles.profile(product_id).get("default_logo")
    if spot and profiles.profile(product_id)["logo_spots"][spot]["part"] == name:
        import intake

        logo = intake.logo_file(root, slug)
        file = None if logo is None else logo.resolve().relative_to(root.resolve()).as_posix()
        add_logo({"scene": scene}, spot, logo_zone(root, slug, shoe, spot, print_px), file)
    return scene


def start_scenes(root: Path, slug: str, iteration: str) -> list[str]:
    """Write a blank right-shoe scene for every print file that has none yet. Returns the files written."""
    from scene import export_scene, scene_file

    product_id = product_id_of(root, slug)
    folder = iteration_dir(root, slug, iteration)
    written = []
    for name in profiles.part_names(product_id):
        other = _other_part(product_id, name)
        if latest_with(root, slug, "R", other) is not None:
            continue
        export_scene(root, slug, iteration, blank_scene(root, slug, "R", name))
        written.append(scene_file(folder, slug, iteration, "R", other).name)
    return written


def _part_base(root: Path, slug: str, shoe: str, part: str, iteration: str) -> tuple[str, dict, bool]:
    """The scene to edit for a print file other than the main one: (iteration, scene, saved)."""
    found = latest_with(root, slug, "R", part)
    if shoe == "L":
        if found is None:
            left = latest_with(root, slug, "L", part)
            if left:
                return left, load_scene(iteration_dir(root, slug, left), slug, left, "L", part), True
            return iteration, mirror_for_left(blank_scene(root, slug, "R", part)), False
        return current_left(root, slug, part)
    if found is None:
        return iteration, blank_scene(root, slug, "R", part), False
    return found, load_scene(iteration_dir(root, slug, found), slug, found, "R", part), True


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def stop_record(root: Path, slug: str) -> dict | None:
    path = design_dir(root, slug) / "board" / "stop.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def left_unlocked(root: Path, slug: str) -> bool:
    """The left shoe tab unlocks after the customer confirms the right-shoe stop."""
    record = stop_record(root, slug)
    if not record:
        return False
    iteration = str(record.get("iteration") or "")
    if not ITERATION.fullmatch(iteration):
        return False
    folder = iteration_dir(root, slug, iteration)
    return (folder / f"{slug}_{iteration}_transforms.json").is_file()


def active_shoe(root: Path, slug: str) -> str:
    path = design_dir(root, slug) / "board" / "active-shoe.txt"
    if path.is_file() and path.read_text(encoding="utf-8").strip() == "L" and left_unlocked(root, slug):
        return "L"
    return "R"


def set_active_shoe(root: Path, slug: str, shoe: str) -> str:
    if shoe not in ("R", "L"):
        raise SystemExit("The shoe is R or L.")
    if shoe == "L" and not left_unlocked(root, slug):
        raise SystemExit("The left shoe unlocks after the right shoe passes the stop rule.")
    path = design_dir(root, slug) / "board" / "active-shoe.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(shoe + "\n", encoding="utf-8")
    return shoe


def left_iteration(root: Path, slug: str) -> str | None:
    path = design_dir(root, slug) / "board" / "left-iteration.txt"
    if not path.is_file():
        return None
    name = path.read_text(encoding="utf-8").strip()
    if not ITERATION.fullmatch(name):
        return None
    folder = iteration_dir(root, slug, name)
    if not (folder / f"{slug}_{name}_L_transforms.json").is_file():
        return None
    return name


def _right_before(root: Path, slug: str, iteration: str, part: str | None) -> str | None:
    """The newest right scene of this print file at or before an iteration."""
    parent = design_dir(root, slug) / "03-iterations"
    names = sorted(
        path.name
        for path in parent.iterdir()
        if path.is_dir() and ITERATION.fullmatch(path.name) and path.name <= iteration
        and scene_file(path, slug, path.name, "R", part).is_file()
    ) if parent.is_dir() else []
    return names[-1] if names else None


def _right(root: Path, slug: str, iteration: str, part: str | None) -> dict:
    return load_scene(iteration_dir(root, slug, iteration), slug, iteration, "R", part)


def current_left(root: Path, slug: str, part: str | None = None) -> tuple[str, dict, bool]:
    """The left scene as it stands now: (iteration it rests on, scene, saved).

    The left follows the right. When the right has been saved since the left was made, every
    layer the left has not changed itself takes the newer right's mirror. `saved` is False then.
    """
    newest = latest_with(root, slug, "R", part)
    if newest is None:
        raise SystemExit("Finish the right shoe first.")
    saved = latest_with(root, slug, "L", part) if part else left_iteration(root, slug) or latest_with(root, slug, "L", None)
    if saved is None:
        left = mirror_for_left(_right(root, slug, newest, part))
        left["mirrors"] = newest
        return newest, left, False
    left = load_scene(iteration_dir(root, slug, saved), slug, saved, "L", part)
    origin = left.get("mirrors") or _right_before(root, slug, saved, part)
    if origin in (None, newest):
        return saved, left, True
    left = follow_right(left, _right(root, slug, origin, part), _right(root, slug, newest, part))
    left["mirrors"] = newest
    return newest, left, False


def refresh_left(root: Path, slug: str, force: bool = False) -> list[str]:
    """Save every left print file that is behind the right shoe. Returns the files written.

    `force` follows the right shoe even before the left tab is unlocked, so a pair sent to Printful always matches.
    """
    if not force and not left_unlocked(root, slug):
        return []
    product_id = product_id_of(root, slug)
    written = []
    with _lock:
        for name in profiles.part_names(product_id):
            part = _other_part(product_id, name)
            if latest_with(root, slug, "R", part) is None:
                continue
            base, left, saved = current_left(root, slug, part)
            if saved:
                continue
            taken = print_file(iteration_dir(root, slug, base), slug, base, "L", part).exists()
            target = next_iteration(root, slug) if taken else base
            export_scene(root, slug, target, left)
            note = {"based_on": base, "edited_on": "followed the right shoe", "shoe": "L"}
            if part:
                note["part"] = part
                _write(iteration_dir(root, slug, target) / f"board_L-{part}.json", note)
            else:
                _write(iteration_dir(root, slug, target) / "board_L.json", note)
                _write_text(design_dir(root, slug) / "board" / "left-iteration.txt", target)
            written.append(print_file(iteration_dir(root, slug, target), slug, target, "L", part).name)
    return written


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")


def _left_draft(root: Path, slug: str, part: str | None, base_iteration: str, base: dict) -> dict:
    """The left working draft. One made before the right last changed is brought up to date, keeping its own edits."""
    path = draft_path(root, slug, "L", part)
    if path.is_file():
        draft = json.loads(path.read_text(encoding="utf-8"))
        scene = draft.get("scene", {})
        if scene.get("shoe") == "L" and scene.get("part") == part:
            if draft.get("based_on") == base_iteration and scene.get("mirrors") == base.get("mirrors"):
                return draft
            origin = scene.get("mirrors") or _right_before(root, slug, str(draft.get("based_on") or ""), part)
            newest = latest_with(root, slug, "R", part)
            if origin and newest:
                scene = follow_right(scene, _right(root, slug, origin, part), _right(root, slug, newest, part))
                scene["mirrors"] = newest
                draft = {"based_on": base_iteration, "scene": scene}
                _write(path, draft)
                return draft
        older = str(draft.get("based_on") or "older")
        path.replace(path.with_name(f"{path.stem}.{older}.json"))
    draft = {"based_on": base_iteration, "scene": json.loads(json.dumps(base))}
    _write(path, draft)
    return draft


def _left_base(root: Path, slug: str) -> tuple[str, dict]:
    """The left scene to edit: the saved left, brought up to date with the right shoe."""
    if not stop_record(root, slug):
        raise SystemExit("The left shoe unlocks after the right shoe passes the stop rule.")
    iteration, left, _saved = current_left(root, slug)
    return iteration, left


def load_draft(root: Path, slug: str, iteration: str, shoe: str | None = None, part: str | None = None) -> dict:
    """The working draft for this shoe and print file. A draft from an older iteration is set aside."""
    with _lock:
        shoe = shoe or "R"
        part = _other_part(product_id_of(root, slug), part)
        if part:
            if shoe == "L" and not left_unlocked(root, slug):
                raise SystemExit("The left shoe unlocks after the right shoe passes the stop rule.")
            base_iteration, base, _saved = _part_base(root, slug, shoe, part, iteration)
            path = draft_path(root, slug, shoe, part)
            if shoe == "L":
                draft = _left_draft(root, slug, part, base_iteration, base)
                draft["original"] = base
                return draft
            if path.is_file():
                draft = json.loads(path.read_text(encoding="utf-8"))
                same = draft.get("based_on") == base_iteration and draft.get("scene", {}).get("shoe") == shoe
                if same and draft.get("scene", {}).get("part") == part:
                    draft["original"] = base
                    return draft
                older = str(draft.get("based_on") or "older")
                path.replace(path.with_name(f"{path.stem}.{older}.json"))
            draft = {"based_on": base_iteration, "scene": json.loads(json.dumps(base))}
            _write(path, draft)
            draft["original"] = base
            return draft
        if shoe == "L":
            base_iteration, base = _left_base(root, slug)
            draft = _left_draft(root, slug, None, base_iteration, base)
            draft["original"] = base
            _stamp_product(root, slug, draft["scene"])
            _stamp_product(root, slug, draft["original"])
            return draft
        base = load_scene(iteration_dir(root, slug, iteration), slug, iteration, "R")
        path = draft_path(root, slug, "R")
        if path.is_file():
            draft = json.loads(path.read_text(encoding="utf-8"))
            if draft.get("based_on") == iteration:
                draft["original"] = base
                _stamp_product(root, slug, draft["scene"])
                _stamp_product(root, slug, draft["original"])
                return draft
            older = str(draft.get("based_on") or "older")
            path.replace(path.with_name(f"{path.stem}.{older}.json"))
        draft = {"based_on": iteration, "scene": base}
        _stamp_product(root, slug, draft["scene"])
        _write(path, draft)
        draft["original"] = base
        return draft


def _stamp_product(root: Path, slug: str, scene: dict) -> None:
    """Remember which slip-on this scene is clipped to. The catalog is the record."""
    scene["product_id"] = product_id_of(root, slug)


def save_draft(root: Path, slug: str, draft: dict) -> None:
    with _lock:
        record = {"based_on": draft["based_on"], "scene": draft["scene"]}
        scene = draft["scene"]
        part = _other_part(_product_id(scene), scene.get("part"))
        _write(draft_path(root, slug, scene.get("shoe", "R"), part), record)


def validate_scene_assets(scene: dict) -> None:
    """Refuse layer images that sit outside designs/."""
    for layer in scene.get("layers") or []:
        if layer.get("kind") == "image" or layer.get("file"):
            if str(layer.get("file") or "").strip():
                _asset_file(layer)


def changed_layers(draft: dict) -> list[str]:
    original = {layer["name"]: layer for layer in draft["original"]["layers"]}
    return [
        layer["name"]
        for layer in draft["scene"]["layers"]
        if original.get(layer["name"]) != layer
    ]


def _number(value, name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise SystemExit(f"{name} must be a number.") from exc


def _palette_color(value, palette: dict, role: str) -> str:
    color = str(value or "").strip().upper()
    allowed = {item["hex"].upper() for item in palette["colors"]}
    if color not in allowed:
        raise SystemExit(f"The {role} color {color or '(blank)'} is not in the text color template.")
    return color


def text_fonts(root: Path, slug: str) -> list[dict]:
    """Lettering styles: the design's own fonts first, then bold system fonts that exist here."""
    fonts = []
    folder = design_dir(root, slug) / "fonts"
    if folder.is_dir():
        for file in sorted(folder.iterdir()):
            if file.suffix.lower() in {".ttf", ".otf"}:
                label = re.sub(r"[-_]+", " ", file.stem).replace(" Regular", "")
                rel = file.resolve().relative_to(root.resolve()).as_posix()
                fonts.append({"id": rel, "label": label, "group": "This design"})
    for group, file, label in FONT_CHOICES:
        path = SYSTEM_FONTS / file
        if path.is_file():
            fonts.append({"id": str(path), "label": label, "group": group})
    return fonts


def font_file(root: Path, font_id: str, fonts: list[dict]) -> Path:
    if font_id not in {item["id"] for item in fonts}:
        raise SystemExit("That lettering style is not on the board's list.")
    path = Path(font_id)
    return path if path.is_absolute() else root / path


def logo_zone(root: Path, slug: str, shoe: str, spot: str, print_px: int) -> Image.Image:
    """Where a logo may sit: inside the dotted safe line of the piece its spot names."""
    product_id = product_id_of(root, slug)
    spots = profiles.profile(product_id)["logo_spots"]
    if spot not in spots:
        names = " or ".join(item["short"].removeprefix("the ") for item in spots.values())
        raise SystemExit(f"A logo goes on {names}.")
    spec = spots[spot]
    safe = safe_masks(shoe, print_px, product_id, spec["part"])[spec["piece"]]
    if spec.get("half"):
        # A slip-on's back panel is two halves. The guide does not say which is the outside.
        halves = template_marks(root, slug, shoe).get("halves") or []
        chosen = [half for half in halves if half.get("label") == spec["half"]]
        if not chosen:
            raise SystemExit(
                "This shoe has no approved outside half yet. Approve which end is the outside seam first."
            )
        box = Image.new("L", safe.size, 0)
        box.paste(255, tuple(chosen[0]["box"]))
        return ImageChops.multiply(safe, box)
    if spec.get("band"):
        # Only part of the piece shows on the shoe, such as the tongue below the laces.
        piece = print_masks(shoe, print_px, product_id, spec["part"])[spec["piece"]].getbbox()
        high, low, near, far = spec["band"]
        wide, tall = piece[2] - piece[0], piece[3] - piece[1]
        box = Image.new("L", safe.size, 0)
        box.paste(255, (
            round(piece[0] + wide * near), round(piece[1] + tall * high),
            round(piece[0] + wide * far), round(piece[1] + tall * low),
        ))
        return ImageChops.multiply(safe, box)
    return safe


def logo_fits(scene: dict, layer: dict, zone: Image.Image) -> bool:
    """True when every visible pixel of the logo is inside its zone."""
    ppm = _ppm(scene)
    art = logo_art(layer, ppm)
    left, top = logo_position(layer, art, ppm)
    size = zone.size[0]
    if left < 0 or top < 0 or left + art.width > size or top + art.height > size:
        return False
    ink = art.getchannel("A").point(lambda value: 255 if value > 32 else 0)
    allowed = zone.crop((left, top, left + art.width, top + art.height))
    return ImageChops.subtract(ink, allowed).getbbox() is None


LOGO_START_MM = 45


def add_logo(draft: dict, spot: str, zone: Image.Image, file: str | None = None) -> dict:
    """Insert the logo on top of the art, centered in its safe area, shrunk until it fits.

    `file` is the customer's logo, as a path under designs/. Without it the StepWeave wordmark is drawn.
    """
    scene = draft["scene"]
    spots = profiles.logo_spots(_product_id(scene), scene.get("part"))
    if spot not in spots:
        raise SystemExit("That logo spot is not on this print file.")
    name = spots[spot]["name"]
    if any(layer["name"] == name for layer in scene["layers"]):
        raise SystemExit("That spot already has a logo. Select it to move or resize it.")
    ppm = _ppm(scene)
    seed = deepest_point(zone)
    if spots[spot].get("band"):
        # A window on the piece is symmetric. Start in its middle, not at its first deep pixel.
        box = zone.getbbox()
        seed = ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
    layer = {
        "name": name,
        "kind": "logo",
        "placement": spot,
        "text": "StepWeave",
        "font": "",
        "fill": WHITE,
        "stroke": BLACK,
        "stroke_mm": 0.5,
        "size_mm": 10,
        "x": round(seed[0] / ppm, 3),
        "y": round(seed[1] / ppm, 3),
        "scale": 1,
        # Art on the toe, the vamp, or the tongue reads from the front of the shoe only when turned 180 degrees.
        "rotation": spots[spot]["turn"],
        "flip": False,
        "visible": True,
        "locked": False,
    }
    if file:
        for field in ("text", "font", "fill", "stroke", "stroke_mm", "size_mm"):
            del layer[field]
        layer["file"] = file
        with Image.open(_asset_file(layer)) as picture:
            wide, tall = picture.size
        longest = max(wide, tall)
        layer["width"] = round(LOGO_START_MM * wide / longest, 3)
        layer["height"] = round(LOGO_START_MM * tall / longest, 3)
    while not logo_fits(scene, layer, zone):
        if file:
            layer["width"] = round(layer["width"] * 0.85, 3)
            layer["height"] = round(layer["height"] * 0.85, 3)
            too_small = max(layer["width"], layer["height"]) < 6
        else:
            layer["size_mm"] = round(layer["size_mm"] * 0.85, 2)
            too_small = layer["size_mm"] < 3
        if too_small:
            raise SystemExit("The logo does not fit in that safe area.")
    guides = [index for index, item in enumerate(scene["layers"]) if _guide_layer(item)]
    scene["layers"].insert(guides[0] if guides else len(scene["layers"]), layer)
    return scene


def zone_overlay(zone: Image.Image) -> bytes:
    """The logo's allowed area as a soft green tint at board size."""
    alpha = zone.resize((PREVIEW_PX, PREVIEW_PX), Image.Resampling.NEAREST).point(lambda value: 70 if value else 0)
    image = Image.new("RGBA", alpha.size, (62, 207, 142, 255))
    image.putalpha(alpha)
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def remove_logo(draft: dict, name: str) -> dict:
    layer = _layer(draft["scene"], name)
    if layer["kind"] != "logo":
        raise SystemExit(f"{name} is not a logo.")
    draft["scene"]["layers"].remove(layer)
    return draft["scene"]


def update_layer(
    draft: dict,
    name: str,
    changes: dict,
    palette: dict,
    fonts: list[dict] | None = None,
    zone_for=None,
    notes: list | None = None,
) -> dict:
    """Apply one layer's edits from the board. Guide layers never change.

    When an edit is applied in part (a logo stopped at the edge of its safe area), a sentence saying
    so is added to `notes`, so the board can tell the person.
    """
    scene = draft["scene"]
    layer = _layer(scene, name)
    if _guide_layer(layer):
        raise SystemExit(f"{name} is locked to the template.")
    unknown = set(changes) - TEXT_FIELDS - PLACE_FIELDS - EFFECT_FIELDS
    if unknown:
        raise SystemExit("The board cannot change " + ", ".join(sorted(unknown)) + ".")
    if set(changes) & EFFECT_FIELDS:
        _apply_effects(layer, changes, palette)
    if layer["kind"] == "logo":
        if set(changes) & (TEXT_FIELDS - LOGO_FIELDS):
            raise SystemExit("The logo is not lettering on the sole curve.")
        if layer.get("file") and set(changes) & TEXT_FIELDS:
            raise SystemExit("This logo is a picture. Move it, scale it, or turn it.")
        before = json.loads(json.dumps(layer))
        _apply(scene, layer, name, changes, palette, fonts)
        zone = zone_for(layer.get("placement", "toe")) if zone_for else None
        if zone is not None and not logo_fits(scene, layer, zone):
            if "text" in changes and set(changes) <= {"text", "scale"}:
                _wrap_to_fit(scene, layer, zone)
            note = _keep_logo_inside(scene, layer, before, changes, zone)
            if note and notes is not None:
                notes.append(note)
        return scene
    if layer["kind"] != "text" and set(changes) & TEXT_FIELDS:
        raise SystemExit(f"{name} is not lettering.")
    _apply(scene, layer, name, changes, palette, fonts)
    return scene


def _largest_fit(scene: dict, layer: dict, zone: Image.Image) -> float:
    """The largest share (0 to 1) of the layer's current scale at which the logo fits its zone."""
    full = float(layer["scale"])
    low, high = 0.0, 1.0
    for _ in range(12):
        mid = (low + high) / 2
        layer["scale"] = full * mid
        if logo_fits(scene, layer, zone):
            low = mid
        else:
            high = mid
    layer["scale"] = full
    return low


def _wrap_to_fit(scene: dict, layer: dict, zone: Image.Image) -> None:
    """Wording too wide for a narrow spot goes on two lines when that lets it be set larger.

    The top of a high-top tongue is a window much taller than it is wide, so "Obsidian Grove" reads
    far larger as two lines than as one. Every place to break between words is tried, and the break
    that allows the largest logo is kept. Wording that already has a line break is left as it is.
    """
    text = str(layer.get("text") or "")
    words = text.split()
    if "\n" in text or len(words) < 2 or layer.get("file"):
        return
    best_share, best_text = _largest_fit(scene, layer, zone), text
    for cut in range(1, len(words)):
        layer["text"] = " ".join(words[:cut]) + "\n" + " ".join(words[cut:])
        share = _largest_fit(scene, layer, zone)
        if share > best_share * 1.05:  # a break must give a clearly larger logo, not just a different one
            best_share, best_text = share, layer["text"]
    layer["text"] = best_text
    if "\n" in best_text:
        # The two-line wording has room to spare, so set it as large as the spot allows (up to 3 times).
        full = float(layer["scale"])
        low, high = 1.0, 3.0
        for _ in range(12):
            mid = (low + high) / 2
            layer["scale"] = full * mid
            if logo_fits(scene, layer, zone):
                low = mid
            else:
                high = mid
        layer["scale"] = math.floor(full * low * 1000) / 1000


# A logo made smaller for longer wording stops here. Smaller than this and the wording is too long to read.
MIN_WORDING_SHRINK = 0.35


def _keep_logo_inside(scene: dict, layer: dict, before: dict, changes: dict, zone: Image.Image) -> str:
    """A move stops at the edge of the safe area and a resize at the largest size that fits.

    Returns a sentence saying what was changed. Any other edit that leaves the area is refused.
    """
    spots = profiles.profile(_product_id(scene))["logo_spots"]
    where = spots.get(layer.get("placement", "toe"), {}).get("where", "its safe area")
    target = (float(layer["x"]), float(layer["y"]))
    start = (float(before["x"]), float(before["y"]))
    if set(changes) <= {"x", "y"} and logo_fits(scene, before, zone):
        low, high = 0.0, 1.0
        for _ in range(12):
            mid = (low + high) / 2
            layer["x"] = start[0] + (target[0] - start[0]) * mid
            layer["y"] = start[1] + (target[1] - start[1]) * mid
            if logo_fits(scene, layer, zone):
                low = mid
            else:
                high = mid
        layer["x"] = round(start[0] + (target[0] - start[0]) * low, 3)
        layer["y"] = round(start[1] + (target[1] - start[1]) * low, 3)
        return f"The logo stopped at the edge of {where}. It cannot go past the part of the shoe that shows."
    if "scale" in changes and set(changes) <= {"scale", "x", "y"} and logo_fits(scene, before, zone):
        # A resize stops at the largest size that still fits, the same way a move stops at the edge.
        wanted, was = float(layer["scale"]), float(before["scale"])
        low, high = 0.0, 1.0
        for _ in range(12):
            mid = (low + high) / 2
            layer["scale"] = was + (wanted - was) * mid
            layer["x"] = start[0] + (target[0] - start[0]) * mid
            layer["y"] = start[1] + (target[1] - start[1]) * mid
            if logo_fits(scene, layer, zone):
                low = mid
            else:
                high = mid
        if low > 0:
            layer["scale"] = round(was + (wanted - was) * low, 3)
            layer["x"] = round(start[0] + (target[0] - start[0]) * low, 3)
            layer["y"] = round(start[1] + (target[1] - start[1]) * low, 3)
            return (
                f"That size does not fit in {where}. The logo was set to the largest size that fits "
                f"({round(float(layer['scale']) * 100)}%, not the {round(wanted * 100)}% you asked for)."
            )
        layer.clear()
        layer.update(before)
        raise SystemExit(f"The logo is already as large as fits in {where}. Move it inward to make room, or shorten the wording.")
    if "text" in changes and set(changes) <= {"text", "scale"}:
        # New wording that is too wide shrinks the logo until it fits, the way a resize stops at the largest size.
        full = float(layer["scale"])
        low, high = 0.0, 1.0
        for _ in range(12):
            mid = (low + high) / 2
            layer["scale"] = full * mid
            if logo_fits(scene, layer, zone):
                low = mid
            else:
                high = mid
        if low >= MIN_WORDING_SHRINK:
            layer["scale"] = math.floor(full * low * 1000) / 1000  # rounded down, so it still fits
            return (
                f"The new wording is too wide for {where} at this size, so the logo was made smaller to fit "
                f"({round(float(layer['scale']) * 100)}%, from {round(full * 100)}%)."
            )
    layer.clear()
    layer.update(before)
    if "text" in changes:
        raise SystemExit(
            f"The new wording is too long for {where}, even at a small size, so the wording was not changed. "
            "Shorten it."
        )
    raise SystemExit(f"The logo would leave {where}, so nothing was changed. Make it smaller or move it inward.")


def _apply_effects(layer: dict, changes: dict, palette: dict) -> None:
    """Opacity, soft edges, glow, and gradient. A blank value turns the effect off."""
    kind = layer["kind"]
    if kind == "logo":
        raise SystemExit("The logo stays crisp. It takes no effects.")
    if kind == "text" and ({"feather_mm", "gradient"} & set(changes)):
        raise SystemExit("Lettering takes opacity and glow only, so it stays sharp.")
    if "gradient" in changes and kind not in ("rect", "polygon"):
        raise SystemExit("Only rectangles and shapes take a gradient. Paint pictures with the image model.")
    if "opacity" in changes:
        if changes["opacity"] in (None, ""):
            layer.pop("opacity", None)
        else:
            value = _number(changes["opacity"], "Opacity")
            if not 0.05 <= value <= 1:
                raise SystemExit("Opacity must be between 5% and 100%.")
            layer["opacity"] = round(value, 3)
    if "feather_mm" in changes:
        value = _number(changes["feather_mm"] or 0, "Soft edges")
        if not 0 <= value <= 20:
            raise SystemExit("Soft edges must be between 0 and 20 mm.")
        if value:
            layer["feather_mm"] = round(value, 2)
        else:
            layer.pop("feather_mm", None)
    if "glow" in changes:
        glow = changes["glow"]
        if not glow:
            layer.pop("glow", None)
        else:
            radius = _number(glow.get("radius_mm"), "Glow size")
            strength = _number(glow.get("strength", 0.8), "Glow strength")
            if not 0.5 <= radius <= 30:
                raise SystemExit("Glow size must be between 0.5 and 30 mm.")
            if not 0.05 <= strength <= 1:
                raise SystemExit("Glow strength must be between 5% and 100%.")
            layer["glow"] = {
                "color": _palette_color(glow.get("color"), palette, "glow"),
                "radius_mm": round(radius, 2),
                "strength": round(strength, 3),
            }
    if "gradient" in changes:
        spec = changes["gradient"]
        if not spec:
            layer.pop("gradient", None)
        else:
            layer["gradient"] = {
                "to": _palette_color(spec.get("to"), palette, "gradient"),
                "angle": round(_number(spec.get("angle", 90), "Gradient angle") % 360, 1),
            }


def _apply(scene: dict, layer: dict, name: str, changes: dict, palette: dict, fonts: list[dict] | None) -> None:
    if "visible" in changes:
        layer["visible"] = bool(changes["visible"])
    if "x" in changes:
        layer["x"] = round(_number(changes["x"], "x"), 3)
    if "y" in changes:
        layer["y"] = round(_number(changes["y"], "y"), 3)
    if "width" in changes and layer["kind"] == "text":
        layer["width"] = round(max(5.0, _number(changes["width"], "width")), 3)
    if "scale" in changes:
        scale_layer(scene, name, _number(changes["scale"], "Scale"))
    if "rotation" in changes:
        rotate_layer(scene, name, _number(changes["rotation"], "Rotation"))
    if "text" in changes:
        if layer["kind"] == "logo":
            # A logo may stack its words on up to three lines; a line break in the wording is kept.
            lines = [" ".join(line.split()) for line in str(changes["text"] or "").splitlines()]
            lines = [line for line in lines if line]
            if len(lines) > 3:
                raise SystemExit("A logo can have at most three lines.")
            words = "\n".join(lines)
        else:
            words = " ".join(str(changes["text"] or "").split())
        if not words:
            raise SystemExit("Lettering needs at least one character.")
        if len(words) > 60:
            raise SystemExit("Keep lettering to 60 characters or fewer.")
        layer["text"] = words
    if "font" in changes:
        choice = str(changes["font"] or "")
        if choice not in {item["id"] for item in fonts or []}:
            raise SystemExit("That lettering style is not on the board's list.")
        layer["font"] = choice
    if "fill" in changes:
        layer["fill"] = _palette_color(changes["fill"], palette, "lettering")
    if "stroke" in changes:
        if changes["stroke"] in (None, ""):
            layer["stroke"] = ""
        else:
            layer["stroke"] = _palette_color(changes["stroke"], palette, "outline")
            if not layer.get("stroke_mm"):
                layer["stroke_mm"] = 0.6
    if "size_mm" in changes:
        size = _number(changes["size_mm"], "Letter size")
        if not 3 <= size <= 60:
            raise SystemExit("Letter size must be between 3 and 60 mm.")
        layer["size_mm"] = round(size, 2)
    if "offset_mm" in changes:
        offset = _number(changes["offset_mm"], "Height above the sole")
        if not 0 <= offset <= 120:
            raise SystemExit("Height above the sole must be between 0 and 120 mm.")
        layer["offset_mm"] = round(offset, 2)


def reset_layer(draft: dict, name: str) -> dict:
    """Put one layer back the way the base iteration had it. A logo added on the board is removed."""
    if not any(layer["name"] == name for layer in draft["original"]["layers"]):
        return remove_logo(draft, name)
    original = _layer(draft["original"], name)
    layers = draft["scene"]["layers"]
    for index, layer in enumerate(layers):
        if layer["name"] == name:
            layers[index] = json.loads(json.dumps(original))
            return draft["scene"]
    raise SystemExit(f"The draft has no layer named {name}.")


def replace_scene(draft: dict, scene: dict) -> dict:
    """Undo and redo send a whole earlier draft. Guide layers must match the template."""
    if not isinstance(scene, dict) or not isinstance(scene.get("layers"), list):
        raise SystemExit("That is not a scene.")
    current = draft["scene"]
    for key in ("shoe", "part", "print_px", "dpi", "width_mm", "height_mm"):
        if scene.get(key) != current.get(key):
            raise SystemExit("Undo cannot change the shoe or the print size.")
    logos = profiles.LOGO_NAMES
    for layer in scene["layers"]:
        if layer.get("name") in logos and layer.get("kind") != "logo":
            raise SystemExit("Undo cannot change what kind of layer the logo is.")
    names = [layer.get("name") for layer in scene["layers"] if layer.get("name") not in logos]
    if sorted(names) != sorted(layer["name"] for layer in current["layers"] if layer["name"] not in logos):
        raise SystemExit("Undo cannot add or remove layers other than the logo.")
    for layer in scene["layers"]:
        if _guide_layer(layer) and layer != _layer(draft["original"], layer["name"]):
            raise SystemExit(f"{layer['name']} is locked to the template.")
    validate_scene_assets(scene)
    if current.get("product_id") is not None:
        scene["product_id"] = current["product_id"]
    draft["scene"] = scene
    return scene


def next_iteration(root: Path, slug: str) -> str:
    parent = design_dir(root, slug) / "03-iterations"
    numbers = [
        int(path.name[2:])
        for path in parent.iterdir()
        if path.is_dir() and ITERATION.fullmatch(path.name)
    ] if parent.is_dir() else []
    return f"it{(max(numbers) + 1 if numbers else 1):03d}"


def save_iteration(root: Path, slug: str, draft: dict) -> str:
    """Export the draft. An iteration that already has a print file is never overwritten."""
    base = draft["based_on"]
    shoe = draft["scene"].get("shoe", "R")
    validate_scene_assets(draft["scene"])
    part = _other_part(product_id_of(root, slug), draft["scene"].get("part"))
    printed = print_file(iteration_dir(root, slug, base), slug, base, shoe, part)
    target = next_iteration(root, slug) if printed.exists() else base
    export_scene(root, slug, target, draft["scene"])
    note = {
        "based_on": base,
        "edited_on": "designer board",
        "shoe": shoe,
        "changed_layers": changed_layers(draft),
    }
    if part:
        # Another print file, such as the tongue, is saved beside the main one. It does not move the main iteration.
        note["part"] = part
        _write(iteration_dir(root, slug, target) / f"board_{shoe}-{part}.json", note)
        path = draft_path(root, slug, shoe, part)
        if path.is_file():
            path.unlink()
        if shoe == "R":
            refresh_left(root, slug)
        return target
    board_note = iteration_dir(root, slug, target) / ("board_L.json" if shoe == "L" else "board.json")
    _write(board_note, note)
    design = design_dir(root, slug)
    if shoe == "L":
        left_path = design / "board" / "left-iteration.txt"
        left_path.parent.mkdir(parents=True, exist_ok=True)
        left_path.write_text(target + "\n", encoding="utf-8")
    else:
        (design / "current-iteration.txt").write_text(target + "\n", encoding="utf-8")
    path = draft_path(root, slug, shoe)
    if path.is_file():
        path.unlink()
    if shoe == "R":
        # The left shoe follows the right: its print files are saved again beside this one.
        refresh_left(root, slug)
    return target


def save_all(root: Path, slug: str, iteration: str) -> tuple[str, list[str]]:
    """Save every print file that has board edits, right and left, then bring the left shoe up to date.

    Returns the right shoe's main iteration and short notes about what was saved. A file with no edits
    makes no new iteration.
    """
    notes: list[str] = []
    product_id = product_id_of(root, slug)
    names = profiles.part_names(product_id)
    with _lock:
        for shoe in ("R", "L"):
            if shoe == "L" and not left_unlocked(root, slug):
                continue
            for name in names:
                part = _other_part(product_id, name)
                if shoe == "R" and latest_with(root, slug, "R", part) is None and part:
                    continue
                draft = load_draft(root, slug, iteration, shoe, part)
                main_missing = (
                    shoe == "R" and not part
                    and not print_file(iteration_dir(root, slug, draft["based_on"]), slug, draft["based_on"], "R").is_file()
                )
                if not changed_layers(draft) and not main_missing:
                    continue
                saved = save_iteration(root, slug, draft)
                label = ("right" if shoe == "R" else "left") + (f" {part}" if part else " shoe")
                notes.append(f"{label} as {saved}")
                if shoe == "R" and not part:
                    iteration = saved
        written = refresh_left(root, slug, force=True)
        if written:
            notes.append("left shoe matched to the right")
    return iteration, notes


def _palette_rows(text: str) -> list[dict]:
    section = text.split("## Text color template", 1)
    if len(section) < 2:
        return []
    body = section[1].split("\n## ", 1)[0]
    colors = []
    for line in body.splitlines():
        cells = [cell.strip().strip("`") for cell in line.strip().strip("|").split("|")]
        if not cells or not HEX.fullmatch(cells[0]):
            continue
        label = cells[1] if len(cells) > 1 else ""
        colors.append({"hex": cells[0].upper(), "label": label})
    return colors


def concept_image(root: Path, slug: str) -> Path | None:
    folder = design_dir(root, slug) / "01-concept"
    if not folder.is_dir():
        return None
    selected = folder / "selected.md"
    if selected.is_file():
        for name in re.findall(r"`([^`]+\.(?:png|jpe?g))`", selected.read_text(encoding="utf-8")):
            candidate = folder / Path(name).name
            if candidate.is_file():
                return candidate
    pictures = sorted(
        path for path in folder.iterdir() if path.suffix.lower() in {".png", ".jpg", ".jpeg"}
    )
    return pictures[0] if pictures else None


def _sampled_colors(picture: Path, count: int) -> list[dict]:
    with Image.open(picture) as image:
        small = image.convert("RGB").resize((240, 240), Image.Resampling.LANCZOS)
    quantized = small.quantize(colors=count * 2, method=Image.Quantize.MEDIANCUT)
    palette = quantized.getpalette() or []
    total = 240 * 240
    picked: list[tuple[int, int, int]] = []
    colors = []
    for share, index in sorted(quantized.getcolors() or [], reverse=True):
        rgb = tuple(palette[index * 3 : index * 3 + 3])
        if any(sum((a - b) ** 2 for a, b in zip(rgb, seen)) < 24**2 for seen in picked):
            continue
        picked.append(rgb)
        colors.append(
            {
                "hex": "#{:02X}{:02X}{:02X}".format(*rgb),
                "label": f"Concept, {100 * share / total:.0f}%",
            }
        )
        if len(colors) == count:
            break
    return colors


def text_palette(root: Path, slug: str) -> dict:
    """Up to 30 lettering colors. White and black are always in the list."""
    path = design_dir(root, slug) / "01-concept" / "palette.md"
    colors: list[dict] = []
    source = ""
    if path.is_file():
        colors = _palette_rows(path.read_text(encoding="utf-8"))
        source = path.resolve().relative_to(root.resolve()).as_posix()
    if not colors:
        picture = concept_image(root, slug)
        if picture is not None:
            colors = _sampled_colors(picture, MAX_COLORS - 2)
            source = "sampled from " + picture.name
    unique: list[dict] = []
    for item in colors:
        if item["hex"] not in {seen["hex"] for seen in unique}:
            unique.append(item)
    must = [{"hex": WHITE, "label": "White"}, {"hex": BLACK, "label": "Black"}]
    for item in must:
        if item["hex"] not in {seen["hex"] for seen in unique}:
            unique = unique[: MAX_COLORS - 1] if len(unique) >= MAX_COLORS else unique
            unique.append(item)
    return {"colors": unique[:MAX_COLORS], "source": source or "white and black only"}


def _cache_key(scene: dict, name: str) -> str:
    return json.dumps(
        [scene.get("shoe"), scene.get("print_px"), scene.get("product_id"), _layer(scene, name)],
        sort_keys=True,
    )


def layer_preview(scene: dict, name: str) -> tuple[bytes, list[int], list[float]]:
    """One layer, cropped to its pixels, at board size. Also its box and center in print pixels."""
    from scene import render_layer

    key = _cache_key(scene, name)
    with _lock:
        if key in _previews:
            _previews.move_to_end(key)
            return _previews[key]
    layer = _layer(scene, name)
    size = int(scene["print_px"])
    full = render_layer(scene, name)
    box = full.getbbox() or (0, 0, 1, 1)
    factor = PREVIEW_PX / size
    crop = full.crop(box)
    width = max(1, round(crop.width * factor))
    height = max(1, round(crop.height * factor))
    crop = crop.resize((width, height), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    crop.save(buffer, "PNG", optimize=False, compress_level=3)
    center_mm = layer_center(layer)
    if center_mm is None:
        center = [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2]
    else:
        ppm = size / float(scene["width_mm"])
        center = [center_mm[0] * ppm, center_mm[1] * ppm]
    result = (buffer.getvalue(), list(box), center)
    with _lock:
        _previews[key] = result
        while len(_previews) > 96:
            _previews.popitem(last=False)
    return result


def text_background(scene: dict, name: str) -> str | None:
    """Average color of the art right behind the letters, for the readability check."""
    from scene import render_layer

    layer = _layer(scene, name)
    if layer["kind"] != "text":
        raise SystemExit(f"{name} is not lettering.")
    index = scene["layers"].index(layer)
    below = dict(scene, layers=[item for item in scene["layers"][:index]])
    small = 600
    art = composite(below).resize((small, small), Image.Resampling.BILINEAR)
    page = Image.new("RGBA", art.size, (255, 255, 255, 255))
    page.alpha_composite(art)
    letters = render_layer(scene, name).getchannel("A").resize((small, small), Image.Resampling.BILINEAR)
    halo = letters.point(lambda value: 255 if value > 20 else 0).filter(ImageFilter.MaxFilter(9))
    piece = lettering_mask(scene, scene_masks(scene, small))
    halo = Image.composite(halo, Image.new("L", halo.size, 0), piece)
    if halo.getbbox() is None:
        return None
    mean = ImageStat.Stat(page.convert("RGB"), halo).mean
    return "#{:02X}{:02X}{:02X}".format(*(round(value) for value in mean))


_overlays: dict[tuple, bytes] = {}


def template_overlay(shoe: str, kind: str, product_id: int, part: str | None = None) -> bytes:
    """Board overlays from the saved guide: 'outside' whites out non-printing area; 'lines' keeps the cut and safe lines."""
    key = (int(product_id), shoe, kind, part)
    if key in _overlays:
        return _overlays[key]
    guides, guide_dir = guides_for(product_id, part)
    if shoe not in guides or kind not in ("outside", "lines"):
        raise SystemExit("Unknown overlay.")
    masks = print_masks(shoe, PREVIEW_PX, product_id, part)
    if kind == "outside":
        pieces = Image.new("L", (PREVIEW_PX, PREVIEW_PX), 0)
        for mask in masks.values():
            pieces.paste(255, (0, 0), mask)
        alpha = pieces.point(lambda value: 0 if value else 255)
        image = Image.new("RGBA", alpha.size, (255, 255, 255, 255))
        image.putalpha(alpha)
    else:
        guide = open_guide(guide_dir / guides[shoe]["file"], profiles.part(product_id, part))
        rgba = guide.resize((PREVIEW_PX, PREVIEW_PX), Image.Resampling.LANCZOS)
        dark = rgba.convert("L").point(lambda value: 255 if value < 150 else 0)
        dark = Image.composite(dark, Image.new("L", dark.size, 0), rgba.getchannel("A"))
        image = Image.new("RGBA", rgba.size, (24, 28, 38, 255))
        image.putalpha(dark)
        # The guide's colored marks, such as the yellow right shoe in its placement diagram.
        colored = rgba.convert("HSV").getchannel("S").point(lambda value: 255 if value > 90 else 0)
        colored = Image.composite(colored, Image.new("L", colored.size, 0), rgba.getchannel("A"))
        tint = rgba.copy()
        tint.putalpha(colored)
        image.alpha_composite(tint)
        legend = profiles.profile(product_id).get("legend_box")
        if legend:
            # Clear the guide's placement drawing, but keep any piece outline that passes through its corner.
            side = image.size[0]
            keep = Image.new("L", image.size, 0)
            for mask in masks.values():
                keep.paste(255, (0, 0), mask)
            keep = keep.filter(ImageFilter.MaxFilter(2 * round(side * profiles.profile(product_id).get("legend_keep", 0.012)) + 1))
            box = tuple(round(share * side) for share in legend)
            alpha = image.getchannel("A")
            corner = Image.composite(alpha.crop(box), Image.new("L", (box[2] - box[0], box[3] - box[1]), 0), keep.crop(box))
            alpha.paste(corner, box[:2])
            image.putalpha(alpha)
        # The guide's own dotted safe line is hair-thin on the board. Trace each safe area in green on top of it.
        for safe in safe_masks(shoe, PREVIEW_PX, product_id, part).values():
            solid = safe.point(lambda value: 255 if value > 127 else 0)
            ring = ImageChops.subtract(solid, solid.filter(ImageFilter.MinFilter(7)))
            image.paste(SAFE_LINE, (0, 0), ring)
    buffer = BytesIO()
    image.save(buffer, "PNG")
    _overlays[key] = buffer.getvalue()
    return _overlays[key]


def template_marks(root: Path, slug: str, shoe: str, part: str | None = None) -> dict:
    """Piece boxes and the outside/inside labels, in print pixels. `lettering` is the piece lettering follows."""
    path = design_dir(root, slug) / "02-template" / "template-record.json"
    if not path.is_file():
        return {}
    record = json.loads(path.read_text(encoding="utf-8")).get("shoes", {}).get(shoe) or {}
    if not record:
        return {}
    if "parts" in record:
        product_id = product_id_of(root, slug)
        name = part or profiles.main_part(product_id)
        pieces = {key: value["box_print"] for key, value in record["parts"][name]["pieces"].items()}
        marks = dict(pieces)
        marks["halves"] = [
            {"box": pieces[half["piece"]], "label": half["outside_or_inside"]}
            for half in record.get("halves", [])
            if half["piece"] in pieces
        ]
        lettering = profiles.part(product_id, name)["lettering_piece"]
        if lettering:
            marks["lettering"] = pieces[lettering]
        return marks
    back = record["back_panel"]["box_print"]
    heel_x = record["sole_edge"]["heel_notch_print"][0]
    halves = {item["id"]: item.get("outside_or_inside", "") for item in record.get("halves", [])}
    return {
        "toe": record["toe_panel"]["box_print"],
        "back": back,
        "lettering": back,
        "halves": [
            {"box": [back[0], back[1], heel_x, back[3]], "label": halves.get("smaller-x", "")},
            {"box": [heel_x, back[1], back[2], back[3]], "label": halves.get("larger-x", "")},
        ],
    }


def saved_time(root: Path, slug: str, draft: dict) -> float | None:
    """When the print file the draft is based on was saved, or None when it has none."""
    scene = draft["scene"]
    part = _other_part(product_id_of(root, slug), scene.get("part"))
    base = str(draft.get("based_on") or "")
    path = print_file(iteration_dir(root, slug, base), slug, base, scene.get("shoe", "R"), part)
    return path.stat().st_mtime if path.is_file() else None


def photo_note(photos: dict | None, based_on: str, changed: list, saved_at: float | None = None) -> str:
    """Why the newest Printful photo no longer shows the open print file, or an empty string.

    A second print file, such as the tongue, is saved in a later folder than the photos, which stay
    with the main iteration. `saved_at` is when the open file was saved: a photo taken after that
    shows it, whatever the folders are called.
    """
    if not photos:
        return ""
    shown = str(photos.get("iteration") or "")
    if changed:
        return f"This photo is of {shown}. You have unsaved changes (edits not in an iteration yet). Send to Printful saves them as the next iteration and brings new photos."
    if saved_at is not None and saved_at <= float(photos.get("modified") or 0):
        return ""
    if ITERATION.fullmatch(based_on or "") and based_on > shown:
        return f"Your latest draft is iteration {based_on}. This photo is of {shown}, so please wait for the Printful photo update (press Send to Printful if you have not sent it)."
    return ""


def finish_offer(root: Path, slug: str, iteration: str) -> dict | None:
    """What "Finish anyway" would approve: a saved critique of this iteration that does not meet the stop rule."""
    from critique import _checks, _score, stop_rule_met

    stop = stop_record(root, slug) or {}
    if stop.get("iteration") == iteration:
        return None
    folder = iteration_dir(root, slug, iteration)
    path = folder / "critique.json"
    if not path.is_file():
        return None
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        if stop_rule_met(found):
            return None
        failed = [{"id": item["id"], "note": str(item.get("note") or "")} for item in _checks(found) if not item["pass"]]
        score = _score(found)
    except (SystemExit, ValueError):
        return None
    photos = (folder / "mockups").is_dir() and any((folder / "mockups").glob("*.jpg"))
    return {"iteration": iteration, "score": score, "failed": failed, "photos": bool(photos)}


def latest_photos(root: Path, slug: str, only: str = "") -> dict:
    """The newest iteration that has saved Printful mockups, and its photos. `only` names one iteration."""
    parent = design_dir(root, slug) / "03-iterations"
    if not parent.is_dir():
        return {}
    names = sorted(
        (path.name for path in parent.iterdir() if path.is_dir() and ITERATION.fullmatch(path.name)),
        reverse=True,
    )
    if only:
        names = [name for name in names if name == only]
    known = {
        "outside.jpg": "Outside",
        "inside.jpg": "Inside",
        "front.jpg": "Front",
        "heel.jpg": "Heel",
        "top.jpg": "Top",
    }
    for name in names:
        folder = parent / name / "mockups"
        if not folder.is_dir():
            continue
        photos = []
        for file, label in known.items():
            if (folder / file).is_file():
                photos.append({"label": label, "file": file})
        if not photos:
            continue
        stamp = max((folder / item["file"]).stat().st_mtime for item in photos)
        return {"iteration": name, "photos": photos, "modified": stamp}
    return {}


# The seven checks, in words for the person scoring from the Printful photos.
SCORE_QUESTIONS = (
    ("outside-seam", "Outside of the shoe", "Where two pieces meet on the outside, do the colors and lines match up?"),
    ("inside-seam", "Inside and heel", "Do they also match on the inside of the shoe and at the heel?"),
    ("clear-of-seams", "Clear of seams", "Are the main picture and the words clear of seams, stitching and laces?"),
    ("safe-zone", "Nothing cut off", "Are the main picture and the words fully in view, not hidden by the sole or cut off at an edge?"),
    ("sole-curve", "Words follow the sole", "Do the words run parallel to the sole? Tick it when the shoe has no words."),
    ("lettering-colors", "Word colors", "Are the words in a color from this design's palette? Tick it when the shoe has no words."),
    ("concept-style", "Looks like the concept", "Does the shoe look like the concept you chose, and can you make out its main subjects?"),
)


def _has_photos(folder: Path) -> bool:
    return (folder / "mockups").is_dir() and any((folder / "mockups").glob("*.jpg"))


def score_card(root: Path, slug: str, iteration: str) -> dict:
    """What the board shows for scoring an iteration: the questions, and the saved score when there is one."""
    from critique import _checks, _score, stop_rule_met

    folder = iteration_dir(root, slug, iteration)
    card = {
        "iteration": iteration,
        "photos": _has_photos(folder),
        "questions": [{"id": name, "title": title, "ask": ask} for name, title, ask in SCORE_QUESTIONS],
        "saved": None,
    }
    path = folder / "critique.json"
    if path.is_file():
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
            card["saved"] = {
                "score": _score(found),
                "checks": [
                    {"id": item["id"], "pass": item["pass"], "note": str(item.get("note") or "")}
                    for item in _checks(found)
                ],
                "met": stop_rule_met(found),
                "by": str(found.get("by") or ""),
            }
        except (SystemExit, ValueError):
            pass
    return card


def self_score(root: Path, slug: str, iteration: str, score, checks) -> dict:
    """The person scores the right shoe from its Printful photos. Writes the critique; marks nothing finished."""
    from critique import CHECKS, _write_review

    if (stop_record(root, slug) or {}).get("iteration") == iteration:
        raise SystemExit(f"{iteration} is already finished. Its score stays as it is.")
    folder = iteration_dir(root, slug, iteration)
    if not scene_file(folder, slug, iteration).is_file():
        raise SystemExit("Save the design as an iteration first.")
    if not _has_photos(folder):
        raise SystemExit(
            f"There is no Printful photo of {iteration} yet. Press Send to Printful, look at the photos, then score it."
        )
    try:
        value = float(score)
    except (TypeError, ValueError) as exc:
        raise SystemExit("Give a score from 1 to 10.") from exc
    if value < 1 or value > 10:
        raise SystemExit("Give a score from 1 to 10.")
    if not isinstance(checks, dict):
        raise SystemExit("Answer all seven checks.")
    rows = []
    for name in CHECKS:
        item = checks.get(name)
        if not isinstance(item, dict) or not isinstance(item.get("pass"), bool):
            raise SystemExit("Answer all seven checks.")
        rows.append({"id": name, "pass": item["pass"], "note": " ".join(str(item.get("note") or "").split())[:300]})
    critique = {
        "score": int(value) if value == int(value) else value,
        "checks": rows,
        "proposals": [],
        "notes": "Scored by the customer on the designer board, from the Printful photos.",
        "by": "customer, on the designer board",
        "scored": time.strftime("%Y-%m-%d %H:%M"),
    }
    _write_review(folder, critique, [])
    return score_card(root, slug, iteration)


def confirm_stop(root: Path, slug: str, iteration: str) -> dict:
    """The person confirms the right shoe is finished. Needs a saved score that meets the stop rule."""
    from critique import _score, stop_rule_met

    folder = iteration_dir(root, slug, iteration)
    path = folder / "critique.json"
    if not path.is_file():
        raise SystemExit(f"{iteration} has no score yet. Score it first.")
    found = json.loads(path.read_text(encoding="utf-8"))
    if not stop_rule_met(found):
        raise SystemExit(
            f"{iteration} does not pass every check with a score of 8 or more. "
            "If you like it as it is, use Finish anyway."
        )
    if not _has_photos(folder):
        raise SystemExit(f"There is no Printful photo of {iteration} yet. Press Send to Printful first.")
    record = {
        "iteration": iteration,
        "score": _score(found),
        "confirmed": time.strftime("%Y-%m-%d %H:%M"),
        "by": "customer, on the designer board",
    }
    _write(design_dir(root, slug) / "board" / "stop.json", record)
    refresh_left(root, slug)
    return record


def final_names(root: Path, slug: str) -> list[str]:
    """The files Finalize writes: one per print file, for each shoe."""
    product_id = product_id_of(root, slug)
    names = [f"{slug}_FINAL_R.png", f"{slug}_FINAL_L.png"]
    for part in profiles.part_names(product_id)[1:]:
        names += [f"{slug}_FINAL_R-{part}.png", f"{slug}_FINAL_L-{part}.png"]
    return names


def final_state(root: Path, slug: str) -> dict:
    """Whether the design can be finalized, and what is in 04-final now."""
    design = design_dir(root, slug)
    final_dir = design / "04-final"
    names = final_names(root, slug)
    state = {
        "files": names,
        "folder": f"designs/{slug}/04-final",
        "ready": False,
        "why": "",
        "iteration": None,
        "written": None,
        "stale": False,
    }
    stop = stop_record(root, slug)
    if not stop:
        state["why"] = (
            "The right shoe is not finished yet. Score it and confirm, or use Finish anyway, "
            "then check the left shoe."
        )
    else:
        iteration = str(stop.get("iteration") or "")
        state["iteration"] = iteration
        current_path = design / "current-iteration.txt"
        current = current_path.read_text(encoding="utf-8").strip() if current_path.is_file() else iteration
        if current != iteration:
            state["why"] = (
                f"The right shoe was saved again as {current} after {iteration} was finished. "
                f"Score {current} and finish it before you finalize."
            )
        else:
            state["ready"] = True
    finals = [final_dir / name for name in names]
    if all(path.is_file() for path in finals):
        oldest = min(path.stat().st_mtime for path in finals)
        source = final_dir / "source.md"
        match = re.search(r"iteration (it\d+)", source.read_text(encoding="utf-8")) if source.is_file() else None
        state["written"] = {
            "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(oldest)),
            "from": match.group(1) if match else "",
        }
        # A print file saved after the finals were written means the finals no longer show the design.
        # The blank files made for a Printful photo do not count.
        state["stale"] = any(
            "blank" not in path.name and path.stat().st_mtime > oldest + 1
            for path in (design / "03-iterations").glob("*/print/*.png")
        )
    return state


def finalize_design(root: Path, slug: str, replace: bool = False) -> dict:
    """Write the final print files from the finished iteration. `replace` writes them again."""
    from scene import finalize

    state = final_state(root, slug)
    if not state["ready"]:
        raise SystemExit(state["why"])
    if state["written"] and not replace:
        raise SystemExit("The final files are already written.")
    refresh_left(root, slug)
    finalize(root, slug, state["iteration"], replace=replace)
    return final_state(root, slug)

