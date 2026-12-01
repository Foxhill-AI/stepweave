"""Shared scene for the right slip-on: one coordinate space, clipped to both panels.

Coordinates are millimeters on the 15.5 inch print square. A layer whose name
starts with guide- is never exported. Lettering stays as text in the SVG.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

import profiles
from template_record import (
    FONT_CANDIDATES,
    ITERATION,
    catalog_print,
    design_dir,
    iteration_dir,
    print_masks,
    product_id_of,
    role_for,
    safe_masks,
)

# The fixture scene below is a men's slip-on: 2325 px at 150 dpi. Real scenes carry their own size.
PRINT_MM = 15.5 * 25.4
GUIDE_COLOR = (255, 0, 255, 255)


def fixture_scene(text: str = "DAWN") -> dict:
    """A known scene: sky, one mountain, live lettering, and a locked guide."""
    return {
        "shoe": "R",
        "product_id": 574,
        "print_px": 2325,
        "dpi": 150,
        "width_mm": PRINT_MM,
        "height_mm": PRINT_MM,
        "layers": [
            {
                "name": "sky",
                "kind": "rect",
                "x": 0,
                "y": 0,
                "width": PRINT_MM,
                "height": PRINT_MM,
                "fill": "#7EC8E3",
                "scale": 1,
                "rotation": 0,
                "flip": False,
                "visible": True,
                "locked": False,
            },
            {
                "name": "mountain",
                "kind": "rect",
                "x": 120,
                "y": 280,
                "width": 70,
                "height": 40,
                "fill": "#1B3A6B",
                "scale": 1,
                "rotation": 0,
                "flip": False,
                "visible": True,
                "locked": False,
            },
            {
                "name": "lettering",
                "kind": "text",
                "text": text,
                "x": 0,
                "y": 0,
                "fill": "#F4E1C1",
                "size_mm": 8,
                "offset_mm": 12,
                "scale": 1,
                "rotation": 0,
                "flip": False,
                "visible": True,
                "locked": False,
            },
            {
                "name": "guide-grid",
                "kind": "guide",
                "x": 0,
                "y": 0,
                "fill": "#FF00FF",
                "visible": True,
                "locked": True,
            },
        ],
    }


def _layer(scene: dict, name: str) -> dict:
    for layer in scene["layers"]:
        if layer["name"] == name:
            return layer
    raise SystemExit(f"The scene has no layer named {name}.")


def move_layer(scene: dict, name: str, dx_mm: float = 0, dy_mm: float = 0) -> dict:
    """Move one layer. Locked layers and guide- layers stay where they are."""
    layer = _layer(scene, name)
    if layer.get("locked") or name.startswith("guide-"):
        raise SystemExit(f"{name} is locked to the template.")
    layer["x"] = round(float(layer.get("x", 0)) + dx_mm, 3)
    layer["y"] = round(float(layer.get("y", 0)) + dy_mm, 3)
    return scene


def _polygon_box(layer: dict) -> tuple[float, float, float, float]:
    points = [point for ring in _polygon_rings(layer) for point in ring]
    if not points:
        return 0.0, 0.0, 0.0, 0.0
    xs = [float(point[0]) for point in points]
    ys = [float(point[1]) for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def layer_center(layer: dict) -> tuple[float, float] | None:
    """Center of a layer in millimeters. Lettering follows the sole and has none."""
    scale = float(layer.get("scale", 1))
    x = float(layer.get("x", 0))
    y = float(layer.get("y", 0))
    if layer["kind"] in ("rect", "image"):
        return (
            x + float(layer.get("width") or 0) * scale / 2,
            y + float(layer.get("height") or 0) * scale / 2,
        )
    if layer["kind"] == "polygon":
        x0, y0, x1, y1 = _polygon_box(layer)
        return x + scale * (x0 + x1) / 2, y + scale * (y0 + y1) / 2
    if layer["kind"] == "logo":
        return x, y
    return None


def scale_layer(scene: dict, name: str, scale: float) -> dict:
    """Set a layer's scale. Pictures and shapes grow from their center."""
    layer = _layer(scene, name)
    if layer.get("locked") or name.startswith("guide-"):
        raise SystemExit(f"{name} is locked to the template.")
    if not 0.05 <= scale <= 10:
        raise SystemExit("Scale must be between 5% and 1000%.")
    center = layer_center(layer)
    layer["scale"] = round(scale, 4)
    if center is None or layer["kind"] == "logo":
        return scene
    if layer["kind"] == "polygon":
        x0, y0, x1, y1 = _polygon_box(layer)
        layer["x"] = round(center[0] - scale * (x0 + x1) / 2, 3)
        layer["y"] = round(center[1] - scale * (y0 + y1) / 2, 3)
    else:
        layer["x"] = round(center[0] - float(layer.get("width") or 0) * scale / 2, 3)
        layer["y"] = round(center[1] - float(layer.get("height") or 0) * scale / 2, 3)
    return scene


def rotate_layer(scene: dict, name: str, rotation: float) -> dict:
    """Set a layer's turn in degrees, counterclockwise, around its center."""
    layer = _layer(scene, name)
    if layer.get("locked") or name.startswith("guide-"):
        raise SystemExit(f"{name} is locked to the template.")
    if layer["kind"] == "text":
        raise SystemExit("Lettering follows the sole curve. Move it or change its height instead.")
    turn = ((float(rotation) + 180) % 360) - 180
    layer["rotation"] = round(turn, 2)
    return scene


def _product_id(scene: dict) -> int:
    """The shoe this scene is clipped to. A scene that names none is not drawn on a guessed shoe."""
    product_id = scene.get("product_id")
    if product_id is None:
        raise SystemExit(
            "The scene names no product. Open it from its design so the catalog can say which shoe it is."
        )
    return int(product_id)


def scene_part(scene: dict) -> str:
    """Which of the shoe's print files this scene is. A scene that names none is the main one."""
    return scene.get("part") or profiles.main_part(_product_id(scene))


def _part_suffix(scene: dict, sep: str = "_") -> str:
    """Empty for the main print file, so a slip-on's file names stay as they were."""
    part = scene_part(scene)
    return "" if part == profiles.main_part(_product_id(scene)) else f"{sep}{part}"


def scene_masks(scene: dict, size: int | None = None) -> dict[str, Image.Image]:
    """The piece masks of this scene's print file."""
    return print_masks(_shoe(scene), size or int(scene["print_px"]), _product_id(scene), scene_part(scene))


def lettering_mask(scene: dict, masks: dict[str, Image.Image]) -> Image.Image:
    """The piece whose sole edge the lettering follows."""
    spec = profiles.part(_product_id(scene), scene_part(scene))
    if not spec["lettering_piece"]:
        raise SystemExit(
            f"The {spec['title']} file has no sole edge for lettering to follow. Use a logo or a picture there."
        )
    if spec.get("lettering_edge") == "safe":
        # The piece's cut edge is hidden on this shoe. Follow the bottom of its safe area.
        size = masks[spec["lettering_piece"]].size[0]
        safe = safe_masks(_shoe(scene), size, _product_id(scene), scene_part(scene))[spec["lettering_piece"]]
        # Keep to the level stretch of that edge. Where it climbs toward the laces, letters would climb too.
        box = safe.getbbox()
        level = safe.crop((0, box[3] - max(2, _px(3, _ppm(scene))), size, box[3])).getbbox()
        flat = Image.new("L", safe.size, 0)
        flat.paste(safe.crop((level[0], 0, level[2], size)), (level[0], 0))
        # Square off the bottom of that stretch. Its last few millimeters round upward into the
        # climb, and a letter standing there would be turned to that slope.
        flat.paste(255, (level[0], box[3] - max(2, _px(3, _ppm(scene))), level[2], box[3]))
        # Printful photos show the safe area is cautious toward the toe. Past the level stretch, keep
        # letting the line run level for as long as the whole letter band still lies on the piece,
        # less a margin. The heel end is not extended.
        ppm = _ppm(scene)
        piece = masks[spec["lettering_piece"]].convert("L").point(lambda v: 255 if v >= 128 else 0)
        band_top = max(0, box[3] - _px(14, ppm))
        band = piece.crop((0, band_top, size, box[3] + 1))
        columns = [bool(band.crop((x, 0, x + 1, band.height)).getextrema()[0] >= 255) for x in range(size)]
        margin = _px(4, ppm)
        if box[2] - level[2] > level[0] - box[0]:
            end = level[2]
            while end < size - 1 and columns[end]:
                end += 1
            reach = end - margin
            if reach > level[2]:
                flat.paste(255, (level[2], box[3] - max(2, _px(3, ppm)), reach, box[3]))
        else:
            start = level[0]
            while start > 0 and columns[start - 1]:
                start -= 1
            reach = start + margin
            if reach < level[0]:
                flat.paste(255, (reach, box[3] - max(2, _px(3, ppm)), level[0], box[3]))
        return flat
    return masks[spec["lettering_piece"]]


def lettering_fit(scene: dict, name: str) -> dict | None:
    """Whether a lettering layer's wording fits the stretch it runs along. None when the layer has no wording.

    Letters past the end of the stretch have no edge to stand on and are not drawn.
    """
    layer = _layer(scene, name)
    text = str(layer.get("text") or "")
    if layer.get("kind") != "text" or not text:
        return None
    ppm = _ppm(scene)
    box = lettering_mask(scene, scene_masks(scene)).getbbox()
    if box is None:
        return None
    left, right = box[0], box[2]
    if layer.get("width") not in (None, ""):
        span_left = _px(float(layer.get("x", 0)), ppm)
        span_right = span_left + max(1, _px(float(layer["width"]) * float(layer.get("scale", 1)), ppm))
        left = max(left, min(span_left, span_right))
        right = min(right, max(span_left, span_right))
    font = _layer_font(layer, _px(float(layer.get("size_mm", 8)) * float(layer.get("scale", 1)), ppm))
    gap = max(0, _px(0.35, ppm))
    run = sum(max(1, round(font.getlength(char))) for char in text) + gap * max(0, len(text) - 1)
    room = max(1, right - left)
    return {"needs_mm": round(run / ppm), "room_mm": round(room / ppm), "fits": run <= room}


def _ppm(scene: dict) -> float:
    return int(scene["print_px"]) / float(scene["width_mm"])


def _px(mm: float, ppm: float) -> int:
    return round(mm * ppm)


def _hex(color: str) -> tuple[int, int, int, int]:
    text = color.strip().lstrip("#")
    if len(text) != 6:
        raise SystemExit(f"Color {color} is not a 6-digit hex value.")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16), 255)


def _font(px: int) -> ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=max(8, px))
    return ImageFont.load_default()


def _sole_y(mask: Image.Image, x: int) -> int | None:
    if x < 0 or x >= mask.size[0]:
        return None
    column = mask.crop((x, 0, x + 1, mask.size[1])).tobytes()
    bottom = None
    for y, value in enumerate(column):
        if value >= 128:
            bottom = y
    return bottom


def _draw_rect(layer: dict, size: int, ppm: float) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    x = _px(float(layer["x"]), ppm)
    y = _px(float(layer["y"]), ppm)
    width = max(1, _px(float(layer["width"]) * float(layer.get("scale", 1)), ppm))
    height = max(1, _px(float(layer["height"]) * float(layer.get("scale", 1)), ppm))
    if float(layer["x"]) == 0 and float(layer["y"]) == 0:
        side = size / ppm
        if abs(float(layer["width"]) - side) < 0.01 and abs(float(layer["height"]) - side) < 0.01:
            x, y, width, height = 0, 0, size, size
    angle = float(layer.get("rotation") or 0)
    if angle:
        piece = Image.new("RGBA", (width, height), _hex(layer["fill"]))
        piece = piece.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
        image.paste(
            piece,
            (round(x + width / 2 - piece.width / 2), round(y + height / 2 - piece.height / 2)),
            piece,
        )
    else:
        draw.rectangle((x, y, x + width - 1, y + height - 1), fill=_hex(layer["fill"]))
    if layer.get("flip"):
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return image


def _layer_font(layer: dict, px: int) -> ImageFont.ImageFont:
    path = str(layer.get("font") or "").strip()
    if not path:
        return _font(px)
    file = Path(path)
    if not file.is_file():
        file = Path(__file__).resolve().parents[4] / path
    if not file.is_file():
        raise SystemExit(f"Missing font {path}.")
    return ImageFont.truetype(str(file), size=max(8, px))


def _draw_text(layer: dict, size: int, ppm: float, back: Image.Image) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    text = str(layer.get("text") or "")
    if not text:
        return image
    font = _layer_font(layer, _px(float(layer.get("size_mm", 8)) * float(layer.get("scale", 1)), ppm))
    color = _hex(layer["fill"])
    stroke = str(layer.get("stroke") or "").strip()
    stroke_px = _px(float(layer.get("stroke_mm", 0)), ppm) if stroke else 0
    offset = _px(float(layer.get("offset_mm", 12)), ppm)
    box = back.getbbox()
    if box is None:
        return image
    left, right = box[0], box[2]
    if layer.get("width") not in (None, ""):
        span_left = _px(float(layer.get("x", 0)), ppm)
        span_right = span_left + max(1, _px(float(layer["width"]) * float(layer.get("scale", 1)), ppm))
        left = max(left, min(span_left, span_right))
        right = min(right, max(span_left, span_right))
    span = max(1, right - left)
    extras = {}
    if stroke and stroke_px > 0:
        extras["stroke_width"] = stroke_px
        extras["stroke_fill"] = _hex(stroke)
    gap = max(0, _px(0.35, ppm))
    advances = [max(1, round(font.getlength(char))) for char in text]
    run = sum(advances) + gap * max(0, len(text) - 1)
    cursor = left + max(0, (span - run) // 2)
    pad = stroke_px + 8
    sample = max(2, _px(3, ppm))
    for char, advance in zip(text, advances):
        center_x = cursor + advance / 2
        cursor += advance + gap
        x = int(round(center_x))
        sole = _sole_y(back, x)
        if sole is None:
            continue
        sole_left = _sole_y(back, x - sample)
        sole_right = _sole_y(back, x + sample)
        angle = 0.0
        if sole_left is not None and sole_right is not None:
            angle = math.degrees(math.atan2(-(sole_right - sole_left), sample * 2))
        glyph_w = advance + pad * 2
        glyph_h = font.size + pad * 2
        glyph = Image.new("RGBA", (glyph_w, glyph_h), (0, 0, 0, 0))
        ImageDraw.Draw(glyph).text(
            (glyph_w / 2, glyph_h - pad),
            char,
            font=font,
            fill=color,
            anchor="ms",
            **extras,
        )
        vector_y = (glyph_h - pad) - glyph_h / 2
        theta = math.radians(angle)
        rotated_x = vector_y * math.sin(theta)
        rotated_y = vector_y * math.cos(theta)
        rotated = glyph.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
        baseline_x = rotated.width / 2 + rotated_x
        baseline_y = rotated.height / 2 + rotated_y
        image.paste(
            rotated,
            (round(center_x - baseline_x), round(sole - offset - baseline_y)),
            rotated,
        )
    return image


def _polygon_rings(layer: dict) -> list:
    rings = layer.get("rings")
    if rings:
        return list(rings)
    points = layer.get("points") or []
    return [points] if points else []


def _asset_file(layer: dict) -> Path:
    """Resolve a layer image. Paths must stay under designs/."""
    path = str(layer.get("file") or "").strip()
    if not path:
        raise SystemExit(f"Layer {layer.get('name')} has no image file.")
    root = Path(__file__).resolve().parents[4]
    file = Path(path)
    if not file.is_absolute():
        file = root / path
    try:
        file = file.resolve()
    except OSError as exc:
        raise SystemExit(f"Missing image {path}.") from exc
    designs = (root / "designs").resolve()
    if designs not in file.parents:
        raise SystemExit(
            f"Layer {layer.get('name')} image must live under designs/."
        )
    if not file.is_file():
        raise SystemExit(f"Missing image {path}.")
    return file


def _draw_image(layer: dict, size: int, ppm: float) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    art = Image.open(_asset_file(layer)).convert("RGBA")
    scale = float(layer.get("scale", 1))
    width = max(1, _px(float(layer["width"]) * scale, ppm))
    height = max(1, _px(float(layer["height"]) * scale, ppm))
    art = art.resize((width, height), Image.Resampling.LANCZOS)
    if layer.get("flip"):
        art = art.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    left = _px(float(layer.get("x", 0)), ppm)
    top = _px(float(layer.get("y", 0)), ppm)
    angle = float(layer.get("rotation") or 0)
    if angle:
        center_x = left + art.width / 2
        center_y = top + art.height / 2
        art = art.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
        left = round(center_x - art.width / 2)
        top = round(center_y - art.height / 2)
    image.paste(art, (left, top), art)
    return image


def logo_art(layer: dict, ppm: float) -> Image.Image:
    """The logo by itself, turned. A logo file is drawn as a picture; otherwise the wordmark is drawn."""
    scale = float(layer.get("scale", 1))
    if layer.get("file"):
        art = Image.open(_asset_file(layer)).convert("RGBA")
        width = max(1, _px(float(layer["width"]) * scale, ppm))
        height = max(1, _px(float(layer["height"]) * scale, ppm))
        art = art.resize((width, height), Image.Resampling.LANCZOS)
    else:
        text = str(layer.get("text") or "StepWeave")
        font = _layer_font(layer, _px(float(layer.get("size_mm", 10)) * scale, ppm))
        stroke = str(layer.get("stroke") or "").strip()
        stroke_px = _px(float(layer.get("stroke_mm", 0)) * scale, ppm) if stroke else 0
        extras = {"stroke_width": stroke_px, "stroke_fill": _hex(stroke)} if stroke_px else {}
        # A line break in the wording stacks the words, centered. A narrow spot such as the top of a
        # high-top tongue is far taller than it is wide, so two short lines can be set much larger
        # than one long line.
        measure = ImageDraw.Draw(Image.new("L", (1, 1)))
        spacing = max(2, round(font.size * 0.12))
        left, top, right, bottom = measure.multiline_textbbox(
            (0, 0), text, font=font, spacing=spacing, align="center", stroke_width=stroke_px)
        box = (math.floor(left), math.floor(top), math.ceil(right), math.ceil(bottom))
        pad = 4
        art = Image.new("RGBA", (box[2] - box[0] + pad * 2, box[3] - box[1] + pad * 2), (0, 0, 0, 0))
        ImageDraw.Draw(art).multiline_text(
            (pad - box[0], pad - box[1]), text, font=font, fill=_hex(layer["fill"]),
            spacing=spacing, align="center", **extras,
        )
    angle = float(layer.get("rotation") or 0)
    if angle:
        art = art.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    return art


def logo_position(layer: dict, art: Image.Image, ppm: float) -> tuple[int, int]:
    """Top-left pixel of the turned logo. The layer's x and y are its center."""
    return (
        round(_px(float(layer.get("x", 0)), ppm) - art.width / 2),
        round(_px(float(layer.get("y", 0)), ppm) - art.height / 2),
    )


def _draw_logo(layer: dict, size: int, ppm: float) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    art = logo_art(layer, ppm)
    image.paste(art, logo_position(layer, art, ppm), art)
    return image


def _draw_polygon(layer: dict, size: int, ppm: float) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ox = float(layer.get("x", 0))
    oy = float(layer.get("y", 0))
    scale = float(layer.get("scale", 1))
    angle = math.radians(float(layer.get("rotation") or 0))
    cos, sin = math.cos(angle), math.sin(angle)
    x0, y0, x1, y1 = _polygon_box(layer)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    draw = ImageDraw.Draw(image)
    for ring in _polygon_rings(layer):
        if len(ring) < 3:
            continue
        drawn = []
        for point in ring:
            dx = float(point[0]) - cx
            dy = float(point[1]) - cy
            px = cx + dx * cos + dy * sin
            py = cy - dx * sin + dy * cos
            drawn.append((_px(ox + px * scale, ppm), _px(oy + py * scale, ppm)))
        draw.polygon(drawn, fill=_hex(layer["fill"]))
    if layer.get("flip"):
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return image


def _draw_guide(layer: dict, size: int, ppm: float) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    color = _hex(layer.get("fill") or "#FF00FF")
    step = _px(10, ppm)
    for pos in range(0, size, max(1, step)):
        draw.line((pos, 0, pos, size - 1), fill=color)
        draw.line((0, pos, size - 1, pos), fill=color)
    return image


def _shoe(scene: dict) -> str:
    shoe = scene.get("shoe")
    if shoe not in ("R", "L"):
        raise SystemExit("Finish the right shoe first.")
    return shoe


def _gradient(art: Image.Image, layer: dict) -> Image.Image:
    """Recolor a shape's ink with a linear gradient from its fill to gradient.to."""
    spec = layer.get("gradient") or {}
    box = art.getchannel("A").getbbox()
    if not spec.get("to") or box is None:
        return art
    start, end = _hex(layer["fill"]), _hex(spec["to"])
    x0, y0, x1, y1 = box
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    # angle 0 runs left to right, 90 runs top to bottom.
    ramp = Image.linear_gradient("L").resize((512, 512))
    ramp = ramp.rotate(90 - float(spec.get("angle", 90)), resample=Image.Resampling.BILINEAR)
    ramp = ImageOps.autocontrast(ramp.crop((75, 75, 437, 437))).resize((w, h), Image.Resampling.BILINEAR)
    colored = Image.composite(Image.new("RGBA", (w, h), end), Image.new("RGBA", (w, h), start), ramp)
    out = Image.new("RGBA", art.size, (0, 0, 0, 0))
    out.paste(colored, (x0, y0))
    out.putalpha(art.getchannel("A"))
    return out


def _effects(layer: dict, art: Image.Image, ppm: float) -> Image.Image:
    """Gradient, soft edges, glow, then opacity. Each is optional."""
    if layer.get("gradient") and layer["kind"] in ("rect", "polygon"):
        art = _gradient(art, layer)
    feather = float(layer.get("feather_mm") or 0)
    if feather > 0:
        art.putalpha(art.getchannel("A").filter(ImageFilter.GaussianBlur(feather * ppm / 2)))
    glow = layer.get("glow") or {}
    if glow.get("color") and float(glow.get("radius_mm") or 0) > 0:
        radius = float(glow["radius_mm"]) * ppm
        strength = max(0.0, min(1.0, float(glow.get("strength", 0.8))))
        halo = art.getchannel("A").filter(ImageFilter.GaussianBlur(radius / 2))
        halo = halo.point(lambda v: min(255, round(v * 2.2 * strength)))
        under = Image.new("RGBA", art.size, _hex(glow["color"])[:3] + (0,))
        under.putalpha(halo)
        under.alpha_composite(art)
        art = under
    opacity = 1.0 if layer.get("opacity") is None else float(layer["opacity"])
    if opacity < 1:
        art.putalpha(art.getchannel("A").point(lambda v: round(v * max(0.0, opacity))))
    return art


def render_layer(scene: dict, name: str, masks: dict[str, Image.Image] | None = None) -> Image.Image:
    """Draw one layer on a transparent square. Other layers are not consulted."""
    shoe = _shoe(scene)
    layer = _layer(scene, name)
    size = int(scene["print_px"])
    ppm = _ppm(scene)
    if masks is None and layer["kind"] == "text":
        masks = scene_masks(scene)
    if layer["kind"] == "guide" or name.startswith("guide-"):
        return _draw_guide(layer, size, ppm)
    if layer["kind"] == "rect":
        art = _draw_rect(layer, size, ppm)
    elif layer["kind"] == "polygon":
        art = _draw_polygon(layer, size, ppm)
    elif layer["kind"] == "image":
        art = _draw_image(layer, size, ppm)
    elif layer["kind"] == "text":
        art = _draw_text(layer, size, ppm, lettering_mask(scene, masks))
    elif layer["kind"] == "logo":
        art = _draw_logo(layer, size, ppm)
    else:
        raise SystemExit(f"Layer {name} has an unknown kind.")
    return _effects(layer, art, ppm)


def composite(scene: dict, include_guides: bool = False) -> Image.Image:
    """Flatten printing layers. guide- layers stay out unless a preview asks for them."""
    shoe = _shoe(scene)
    size = int(scene["print_px"])
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    masks = None
    for layer in scene["layers"]:
        name = layer["name"]
        printing = not name.startswith("guide-")
        if not layer.get("visible", True):
            continue
        if not printing and not include_guides:
            continue
        if layer["kind"] == "text" and masks is None:
            masks = scene_masks(scene)
        canvas.alpha_composite(render_layer(scene, name, masks))
    return canvas


def _clip(art: Image.Image, mask: Image.Image) -> Image.Image:
    flat = Image.new("RGBA", art.size, (255, 255, 255, 255))
    flat.alpha_composite(art)
    page = Image.new("RGB", art.size, (255, 255, 255))
    page.paste(flat.convert("RGB"), (0, 0), mask)
    return page


def _svg_effects(layer: dict) -> tuple[str, str]:
    """Defs for a layer's gradient and filter, and the fill its shapes should use."""
    name = layer["name"]
    fill = layer.get("fill") or ""
    defs = []
    spec = layer.get("gradient") or {}
    if spec.get("to") and layer["kind"] in ("rect", "polygon"):
        angle = math.radians(float(spec.get("angle", 90)))
        dx, dy = math.cos(angle) / 2, math.sin(angle) / 2
        defs.append(
            f'<linearGradient id="{name}-grad" x1="{0.5 - dx:.3f}" y1="{0.5 - dy:.3f}" '
            f'x2="{0.5 + dx:.3f}" y2="{0.5 + dy:.3f}">'
            f'<stop offset="0" stop-color="{fill}"/><stop offset="1" stop-color="{spec["to"]}"/>'
            "</linearGradient>"
        )
        fill = f"url(#{name}-grad)"
    feather = float(layer.get("feather_mm") or 0)
    glow = layer.get("glow") or {}
    if feather or glow.get("color"):
        steps = []
        source = "SourceGraphic"
        if feather:
            steps.append(
                f'<feGaussianBlur in="SourceAlpha" stdDeviation="{feather / 2:g}" result="soft"/>'
                '<feComposite in="SourceGraphic" in2="soft" operator="in" result="art"/>'
            )
            source = "art"
        if glow.get("color"):
            steps.append(
                f'<feGaussianBlur in="SourceAlpha" stdDeviation="{float(glow.get("radius_mm") or 0) / 2:g}" result="halo"/>'
                f'<feFlood flood-color="{glow["color"]}" flood-opacity="{float(glow.get("strength", 0.8)):g}"/>'
                '<feComposite in2="halo" operator="in" result="glow"/>'
                f'<feMerge><feMergeNode in="glow"/><feMergeNode in="{source}"/></feMerge>'
            )
        defs.append(
            f'<filter id="{name}-fx" x="-20%" y="-20%" width="140%" height="140%">{"".join(steps)}</filter>'
        )
    return (f"<defs>{''.join(defs)}</defs>" if defs else ""), fill


def scene_svg(scene: dict) -> str:
    """Live SVG. Lettering stays text. guide- groups are marked data-print false."""
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{scene["width_mm"]}mm" height="{scene["height_mm"]}mm" '
        f'viewBox="0 0 {scene["width_mm"]} {scene["height_mm"]}">',
    ]
    for layer in scene["layers"]:
        name = layer["name"]
        printing = "false" if name.startswith("guide-") else "true"
        transform = ""
        angle = float(layer.get("rotation") or 0)
        center = layer_center(layer) if layer["kind"] in ("rect", "image", "polygon", "logo") else None
        if angle and center is not None:
            # SVG turns clockwise; the print file turns counterclockwise.
            transform = f' transform="rotate({-angle} {center[0]:.3f} {center[1]:.3f})"'
        effects, fill = _svg_effects(layer)
        if effects:
            parts.append(effects)
        style = ""
        if layer.get("opacity") is not None and float(layer["opacity"]) < 1:
            style += f' opacity="{float(layer["opacity"]):g}"'
        if layer.get("feather_mm") or (layer.get("glow") or {}).get("color"):
            style += f' filter="url(#{name}-fx)"'
        parts.append(f'<g id="{name}" data-print="{printing}"{transform}{style}>')
        scale = float(layer.get("scale", 1))
        if layer["kind"] == "rect":
            parts.append(
                f'<rect x="{layer["x"]}" y="{layer["y"]}" width="{float(layer["width"]) * scale:g}" '
                f'height="{float(layer["height"]) * scale:g}" fill="{fill}"/>'
            )
        elif layer["kind"] == "image":
            parts.append(
                f'<image href="{layer.get("file") or ""}" x="{layer.get("x", 0)}" y="{layer.get("y", 0)}" '
                f'width="{float(layer.get("width") or 0) * scale:g}" '
                f'height="{float(layer.get("height") or 0) * scale:g}"/>'
            )
        elif layer["kind"] == "polygon":
            origin_x = float(layer.get("x", 0))
            origin_y = float(layer.get("y", 0))
            for ring in _polygon_rings(layer):
                points = " ".join(
                    f"{origin_x + float(point[0]) * scale:g},{origin_y + float(point[1]) * scale:g}"
                    for point in ring
                )
                parts.append(f'<polygon points="{points}" fill="{fill}"/>')
        elif layer["kind"] == "text":
            words = html.escape(str(layer.get("text") or ""))
            parts.append(f'<text fill="{layer["fill"]}">{words}</text>')
        elif layer["kind"] == "logo":
            x = float(layer.get("x", 0))
            y = float(layer.get("y", 0))
            if layer.get("file"):
                width = float(layer.get("width") or 0) * scale
                height = float(layer.get("height") or 0) * scale
                parts.append(
                    f'<image href="{layer["file"]}" x="{x - width / 2:g}" y="{y - height / 2:g}" '
                    f'width="{width:g}" height="{height:g}"/>'
                )
            else:
                words = html.escape(str(layer.get("text") or "StepWeave"))
                size = float(layer.get("size_mm", 10)) * scale
                parts.append(
                    f'<text x="{x:g}" y="{y:g}" font-size="{size:g}" text-anchor="middle" '
                    f'dominant-baseline="central" fill="{layer["fill"]}">{words}</text>'
                )
        else:
            parts.append(f'<g data-kind="guide"/>')
        parts.append("</g>")
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def _scene_stem(slug: str, iteration: str, shoe: str, part: str | None = None) -> str:
    """`part` is None for the shoe's main print file, and the part's name for any other."""
    stem = f"{slug}_{iteration}_L" if shoe == "L" else f"{slug}_{iteration}"
    return f"{stem}_{part}" if part else stem


def scene_file(folder: Path, slug: str, iteration: str, shoe: str = "R", part: str | None = None) -> Path:
    return folder / f"{_scene_stem(slug, iteration, shoe, part)}_transforms.json"


def print_file(folder: Path, slug: str, iteration: str, shoe: str = "R", part: str | None = None) -> Path:
    return folder / "print" / f"{slug}_{iteration}_{shoe}{'-' + part if part else ''}.png"


def save_scene(folder: Path, slug: str, iteration: str, scene: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    stem = _scene_stem(slug, iteration, _shoe(scene), _part_suffix(scene, "") or None)
    (folder / f"{stem}_transforms.json").write_text(json.dumps(scene, indent=2), encoding="utf-8")
    (folder / f"{stem}_scene.svg").write_text(scene_svg(scene), encoding="utf-8")


def load_scene(folder: Path, slug: str, iteration: str, shoe: str = "R", part: str | None = None) -> dict:
    """`part` is None for the shoe's main print file, and the part's name for any other."""
    if shoe not in ("R", "L"):
        raise SystemExit("The shoe is R or L.")
    stem = _scene_stem(slug, iteration, shoe, part)
    path = folder / f"{stem}_transforms.json"
    if not path.is_file():
        raise SystemExit(f"Missing {path}.")
    scene = json.loads(path.read_text(encoding="utf-8"))
    svg_path = folder / f"{stem}_scene.svg"
    if not svg_path.is_file():
        raise SystemExit(f"Missing {svg_path}.")
    svg = svg_path.read_text(encoding="utf-8")
    for layer in scene["layers"]:
        if f'id="{layer["name"]}"' not in svg:
            raise SystemExit(f"The SVG is missing layer {layer['name']}.")
    if scene.get("shoe") != shoe:
        raise SystemExit(f"The scene in {path.name} is not the {shoe} shoe.")
    if part and scene.get("part") != part:
        raise SystemExit(f"The scene in {path.name} is not the {part} file.")
    return scene


def latest_with(root: Path, slug: str, shoe: str, part: str | None) -> str | None:
    """The newest iteration that holds this print file's scene.

    The critique loop moves the main file forward. Another file, such as the tongue,
    stays as it was last saved until someone edits it.
    """
    parent = design_dir(root, slug) / "03-iterations"
    if not parent.is_dir():
        return None
    names = sorted(
        (path.name for path in parent.iterdir() if path.is_dir() and ITERATION.fullmatch(path.name)),
        reverse=True,
    )
    for name in names:
        if scene_file(parent / name, slug, name, shoe, part).is_file():
            return name
    return None


def mirror_for_left(scene: dict) -> dict:
    """Flip the artwork for the left shoe and draw the lettering upright."""
    if scene.get("shoe") != "R":
        raise SystemExit("Finish the right shoe first.")
    left = json.loads(json.dumps(scene))
    left["shoe"] = "L"
    width = float(scene["width_mm"])
    for layer in left["layers"]:
        kind = layer["kind"]
        flipped = bool(layer.get("flip"))
        layer["flip"] = False
        if layer["name"].startswith("guide-"):
            continue
        scale = float(layer.get("scale", 1))
        if kind == "logo":
            # Mirror where the logo sits, but draw it again so it still reads.
            layer["x"] = round(width - float(layer.get("x", 0)), 3)
            layer["rotation"] = -float(layer.get("rotation") or 0)
        elif kind == "text":
            # Lettering is drawn again, upright. Only the stretch of sole it sits on is mirrored.
            if layer.get("width") not in (None, ""):
                span = float(layer["width"]) * scale
                layer["x"] = round(width - float(layer.get("x", 0)) - span, 3)
        elif kind == "image":
            # A picture is flipped in place, then moved to the mirrored spot.
            span = float(layer.get("width") or 0) * scale
            layer["x"] = round(width - float(layer.get("x", 0)) - span, 3)
            layer["rotation"] = -float(layer.get("rotation") or 0)
            layer["flip"] = not flipped
        elif kind == "polygon":
            # A shape's flip mirrors it across the whole print square.
            layer["flip"] = not flipped
        elif kind == "rect" and not flipped:
            # A flipped rectangle was already drawn across the square; unflipped is its mirror.
            span = float(layer["width"]) * scale
            layer["x"] = round(width - float(layer["x"]) - span, 3)
            layer["rotation"] = -float(layer.get("rotation") or 0)
    return left


def follow_right(left: dict, old_right: dict, new_right: dict) -> dict:
    """Bring a left scene up to date with a newer right scene.

    Every setting the left still shares with the mirror of the right it was made from takes
    the newer right's mirror. A setting changed on the left itself keeps the left's value.
    """
    was = {layer["name"]: layer for layer in mirror_for_left(old_right)["layers"]}
    now = mirror_for_left(new_right)
    mine = {layer["name"]: layer for layer in left["layers"]}
    layers = []
    for layer in now["layers"]:
        own = mine.get(layer["name"])
        before = was.get(layer["name"])
        if own is None:
            layers.append(layer)
        elif before is None:
            layers.append(own)
        else:
            merged = dict(layer)
            for key in set(own) | set(before):
                if own.get(key) != before.get(key):
                    if key in own:
                        merged[key] = own[key]
                    else:
                        merged.pop(key, None)
            layers.append(merged)
    names = {layer["name"] for layer in layers}
    for layer in left["layers"]:
        # Kept: a layer added on the left only, or one the right dropped after the left changed it.
        if layer["name"] not in names and layer != was.get(layer["name"]):
            layers.append(layer)
    now["layers"] = layers
    return now


def render_pieces(scene: dict) -> tuple[dict[str, Image.Image], Image.Image]:
    """One extract per piece, named by the shoe's profile, and the print square. Guide layers are omitted."""
    width = int(scene["print_px"])
    art = composite(scene, include_guides=False)
    masks = scene_masks(scene)
    pieces = {name: _clip(art, mask) for name, mask in masks.items()}
    square = Image.new("RGB", (width, width), (255, 255, 255))
    for name, piece in pieces.items():
        square.paste(piece, (0, 0), masks[name])
    return pieces, square


def render_panels(scene: dict) -> tuple[Image.Image, Image.Image, Image.Image]:
    """Slip-on only: toe extract, back extract, and the print square."""
    pieces, square = render_pieces(scene)
    return pieces["toe"], pieces["back"], square


def render_print(scene: dict) -> Image.Image:
    """The right-shoe print square: both panels, no guide layers."""
    return render_pieces(scene)[1]


def export_scene(root: Path, slug: str, iteration: str, art: dict) -> Path:
    """Write one shoe's region extracts and print square. Guide layers stay out."""
    shoe = _shoe(art)
    art["product_id"] = product_id_of(root, slug)
    part = _part_suffix(art, "") or None
    role = role_for(art["product_id"], shoe, scene_part(art))
    width, dpi = catalog_print(root, slug, role)
    if int(art["print_px"]) != width:
        raise SystemExit(
            "The scene size does not match the catalog. Refusing to invent a fit."
        )
    folder = iteration_dir(root, slug, iteration)
    print_path = print_file(folder, slug, iteration, shoe, part)
    if print_path.exists():
        raise SystemExit(f"{print_path.name} already exists. Start a new iteration.")
    regions = folder / "regions"
    printed = folder / "print"
    regions.mkdir(parents=True, exist_ok=True)
    printed.mkdir(parents=True, exist_ok=True)
    save_scene(folder, slug, iteration, art)
    pieces, square = render_pieces(art)
    for name, piece in pieces.items():
        piece.save(regions / f"{slug}_{iteration}_{shoe}-{name}.png", "PNG", dpi=(dpi, dpi))
    square.save(print_path, "PNG", dpi=(dpi, dpi))
    return folder


def export_right(root: Path, slug: str, iteration: str, art: dict) -> Path:
    """Write region extracts and one print square for the right shoe."""
    if art.get("shoe") != "R":
        raise SystemExit("Finish the right shoe first.")
    return export_scene(root, slug, iteration, art)


def finalize(root: Path, slug: str, iteration: str, replace: bool = False) -> Path:
    """Copy the passing right and left squares into 04-final after the stop rule.

    Final files are written once. `replace` writes them again over the old ones.
    """
    from critique import stop_rule_met

    folder = iteration_dir(root, slug, iteration)
    critique_path = folder / "critique.json"
    if not critique_path.is_file():
        raise SystemExit("The stop rule has not been recorded for this iteration.")
    critique = json.loads(critique_path.read_text(encoding="utf-8"))
    accepted = ""
    if not stop_rule_met(critique):
        # The customer may approve a shoe as it is. accept_stop.py records that beside the board.
        stop_path = design_dir(root, slug) / "board" / "stop.json"
        stop = json.loads(stop_path.read_text(encoding="utf-8")) if stop_path.is_file() else {}
        accepted = str(stop.get("exception") or "").strip() if stop.get("iteration") == iteration else ""
        if not accepted:
            raise SystemExit("The stop rule is not met. Do not write final files.")
    right_print = folder / "print" / f"{slug}_{iteration}_R.png"
    if not right_print.is_file():
        raise SystemExit(f"Missing {right_print.name}.")
    right_scene = load_scene(folder, slug, iteration)
    if right_scene.get("shoe") != "R":
        raise SystemExit("Finish the right shoe first.")
    left_print = folder / "print" / f"{slug}_{iteration}_L.png"
    if not left_print.exists():
        export_scene(root, slug, iteration, mirror_for_left(right_scene))
    # A left shoe edited on its own tab is saved in a later iteration. The final takes that one,
    # as long as the right shoe has not moved on from the iteration being finalized.
    left_from = latest_with(root, slug, "L", None)
    newer_left = print_file(iteration_dir(root, slug, left_from), slug, left_from, "L") if left_from else None
    if (
        left_from
        and left_from > iteration
        and latest_with(root, slug, "R", None) == iteration
        and newer_left.is_file()
    ):
        left_print = newer_left
    else:
        left_from = iteration
    final_dir = design_dir(root, slug) / "04-final"
    right_final = final_dir / f"{slug}_FINAL_R.png"
    left_final = final_dir / f"{slug}_FINAL_L.png"
    copies = [(right_print, right_final), (left_print, left_final)]
    product_id = product_id_of(root, slug)
    for part in profiles.part_names(product_id)[1:]:
        # Another print file, such as the tongue, comes from where it was last saved.
        title = profiles.part(product_id, part)["title"]
        found = latest_with(root, slug, "R", part)
        if found is None:
            raise SystemExit(f"This shoe also needs its {title} file. Save one before writing final files.")
        source = iteration_dir(root, slug, found)
        if not print_file(source, slug, found, "R", part).is_file():
            raise SystemExit(f"Missing {print_file(source, slug, found, 'R', part).name}.")
        left_found = latest_with(root, slug, "L", part)
        if left_found is None or left_found < found:
            left_found = found
            if not print_file(source, slug, found, "L", part).exists():
                export_scene(root, slug, found, mirror_for_left(load_scene(source, slug, found, "R", part)))
        left_source = iteration_dir(root, slug, left_found)
        copies.append((print_file(source, slug, found, "R", part), final_dir / f"{slug}_FINAL_R-{part}.png"))
        copies.append((print_file(left_source, slug, left_found, "L", part), final_dir / f"{slug}_FINAL_L-{part}.png"))
    if any(target.exists() for _, target in copies) and not replace:
        raise SystemExit("Final files already exist.")
    final_dir.mkdir(parents=True, exist_ok=True)
    for source_file, target in copies:
        shutil.copyfile(source_file, target)
    (final_dir / "source.md").write_text(
        "\n".join(
            [
                "# Source",
                "",
                f"Right and left print files came from iteration {iteration}.",
                "The left lettering was drawn upright. It was not mirrored.",
                "",
            ]
            + ([f"The left shoe's main file came from {left_from}, where it was last saved.", ""] if left_from != iteration else [])
            + ([f"The stop rule was not met. The customer approved it as it is: {accepted}", ""] if accepted else [])
        ),
        encoding="utf-8",
    )
    return final_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export the left shoe and the final squares.")
    parser.add_argument("--finalize", action="store_true")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--iteration", required=True)
    args = parser.parse_args(argv)
    if not args.finalize:
        raise SystemExit("Pass --finalize to write the final squares.")
    from printful_http import repo_root

    final_dir = finalize(repo_root(), args.slug, args.iteration)
    print(f"Final files: {final_dir}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())

