"""Offline checks for placement mapping and the slip-on template record."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import placements
import printful_http


def main() -> int:
    assert printful_http.repo_root() == Path(__file__).resolve().parents[4]

    named = placements.map_placements(
        [
            {"key": "a", "title": "Left shoe quarters"},
            {"key": "b", "title": "Right shoe quarters"},
            {"key": "c", "title": "Left shoe tongue"},
            {"key": "d", "title": "Right shoe tongue"},
            {"key": "e", "title": "Branding"},
        ]
    )
    assert named["missing"] == []
    assert named["conflicts"] == []
    assert named["roles"]["left_quarter"]["key"] == "a"
    assert named["roles"]["branding"]["key"] == "e"

    shoes_only = placements.map_placements(
        [
            {"key": "shoe_left", "title": "Left shoe"},
            {"key": "shoe_right", "title": "Right shoe"},
        ]
    )
    assert shoes_only["missing"] == ["left_tongue", "right_tongue"]
    assert shoes_only["roles"]["left_quarter"]["key"] == "shoe_left"

    conflict = placements.map_placements(
        [
            {"key": "shoe_left", "title": ""},
            {"key": "left_quarter", "title": ""},
        ]
    )
    assert conflict["conflicts"]

    import mockup
    import template_record

    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        _template_record_checks(root, template_record, mockup, placements)

    print("self-test ok")
    return 0


def _template_record_checks(root, template_record, mockup, placements) -> None:
    try:
        template_record.design_dir(root, "../session")
    except SystemExit as exc:
        assert "slug" in str(exc).lower()
    else:
        raise AssertionError("A slug with a slash was accepted.")

    missing = placements.map_placements([{"key": "shoe_left", "title": "Left shoe"}])
    try:
        template_record.require_shoe_roles(missing, ["shoe_left"])
    except SystemExit as exc:
        report = json.loads(str(exc))
        assert report["missing"] == ["right_quarter"]
        assert "width" not in str(exc)
    else:
        raise AssertionError("A missing shoe placement was accepted.")

    try:
        template_record.require_pixel_size(None, "shoe_right")
    except SystemExit as exc:
        assert "Refusing to invent" in str(exc)
    else:
        raise AssertionError("A missing pixel size was accepted.")

    sample = {
        "product_id": 574,
        "placements": {
            role: {
                "api_placement": "shoe_right" if "right" in role else "shoe_left",
                "width_px": 2325,
                "height_px": 2325,
                "dpi": 150,
            }
            for role in ("left_quarter", "right_quarter")
        },
    }
    try:
        broken = json.loads(json.dumps(sample))
        del broken["placements"]["right_quarter"]["width_px"]
        template_record.write_design(root, "sample-shoe", broken)
    except SystemExit as exc:
        assert "Refusing to invent" in str(exc)
    else:
        raise AssertionError("A catalog without a pixel size was written.")

    written = template_record.write_design(root, "sample-shoe", sample)
    record = json.loads((written / "02-template" / "template-record.json").read_text(encoding="utf-8"))
    specs = (written / "02-template" / "specs.md").read_text(encoding="utf-8")
    assert "outside seam" in specs.lower() and "inside seam" in specs.lower()
    assert record["shoes"]["R"]["seams"]["outside"]["labeled_on_guide"] is False
    assert record["shoes"]["R"]["seams"]["inside"]["labeled_on_guide"] is False
    assert len(record["shoes"]["R"]["seams"]["ends"]) == 2
    assert (written / "02-template" / "shoe-right-template.png").is_file()
    assert (written / "02-template" / "sample-shoe_template-marked-R.png").is_file()
    assert record["cut"] == "mens"
    assert record["shoes"]["R"]["template_id"] == 558003

    womens = json.loads(json.dumps(sample))
    womens["product_id"] = 575
    womens_dir = template_record.write_design(root, "sample-womens", womens)
    womens_record = json.loads(
        (womens_dir / "02-template" / "template-record.json").read_text(encoding="utf-8")
    )
    assert womens_record["cut"] == "womens"
    assert womens_record["product_id"] == 575
    assert womens_record["shoes"]["R"]["template_id"] == 558060
    assert womens_record["shoes"]["L"]["template_id"] == 558008
    mens_guide = (written / "02-template" / "shoe-right-template.png").read_bytes()
    womens_guide = (womens_dir / "02-template" / "shoe-right-template.png").read_bytes()
    assert mens_guide != womens_guide
    assert "Product 575 (women's slip-on canvas) has no tongue file." in (
        womens_dir / "02-template" / "specs.md"
    ).read_text(encoding="utf-8")
    womens_safe = template_record.safe_masks("R", 600, 575)
    assert womens_safe["toe"].size == (600, 600)
    assert womens_safe["back"].getbbox() is not None
    try:
        template_record.guides_for(999)
    except SystemExit as exc:
        assert "575" in str(exc)
    else:
        raise AssertionError("An unknown product was accepted.")

    import profiles

    assert profiles.product_for("slip-on", "mens") == 574
    assert profiles.product_for("slip-on", "womens") == 575
    try:
        profiles.product_for("boot", "womens")
    except SystemExit as exc:
        assert "There is no womens boot" in str(exc)
    else:
        raise AssertionError("A shoe with no profile was accepted.")
    try:
        template_record.product_id_of(root, "no-catalog-yet")
    except SystemExit as exc:
        assert "Missing" in str(exc)
    else:
        raise AssertionError("A design with no catalog was given a shoe.")
    try:
        template_record.print_masks("R", 600, None)
    except SystemExit as exc:
        assert "not a shoe this skill builds" in str(exc)
    else:
        raise AssertionError("Masks were drawn for an unnamed shoe.")

    import intake
    from PIL import Image

    try:
        intake.set_shoe(root, "sample-intake", "boot", "mens")
    except SystemExit as exc:
        assert "There is no mens boot" in str(exc)
    else:
        raise AssertionError("Intake recorded a shoe that is not built.")
    assert intake.set_shoe(root, "sample-intake", "slip-on", "mens")["product_id"] == 574
    card = Image.new("RGBA", (60, 40), "#FFFFFF")
    card.paste("#102030", (20, 10, 40, 30))
    cut_out = intake.add_logo(root, "sample-intake", card, "card.png")
    assert cut_out["background_cleared"] == "#FFFFFF" and max(cut_out["pixels"]) <= 26
    picture = intake.add_inspiration(root, "sample-intake", card, "mood.png")
    assert picture["file"] == "designs/sample-intake/01-concept/inspiration/sample-intake_inspiration-01.png"
    assert intake.logo_file(root, "sample-intake").name == "sample-intake_logo-01.png"
    assert intake.logo_file(root, "sample-shoe") is None

    try:
        mockup._require_https(
            {"right_quarter": r"C:\local.png", "left_quarter": "https://example.com/a.png"},
            ["right_quarter", "left_quarter"],
        )
    except SystemExit as exc:
        assert "HTTPS" in str(exc)
    else:
        raise AssertionError("A local print path was accepted.")

    measured = template_record.measure_guide(
        written / "02-template" / "shoe-right-template.png", 2325
    )
    assert len(measured["toe_panel"]["box_template"]) == 4
    assert len(measured["back_panel"]["box_template"]) == 4
    assert measured["toe_panel"]["box_template"][1] < measured["back_panel"]["box_template"][1]


if __name__ == "__main__":
    raise SystemExit(main())
