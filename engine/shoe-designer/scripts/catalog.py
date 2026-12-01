"""Fetch one shoe's placements, pixel sizes, and a preview variant.

The shoe is named by `--style` and `--cut`. Both are required: there is no default shoe.
profiles.py lists the shoes this skill builds.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from placements import map_placements
from printful_http import repo_root, request_json
import intake
import profiles
from template_record import (
    design_dir,
    require_pixel_size,
    require_shoe_roles,
    write_design,
)


def _with_query(path: str, extra: str) -> str:
    separator = "&" if "?" in path else "?"
    return f"{path}{separator}{extra}"


def _pages(path: str) -> list[dict]:
    items: list[dict] = []
    offset = 0
    while True:
        payload = request_json("GET", _with_query(path, f"limit=100&offset={offset}"))
        batch = payload.get("data") or []
        items.extend(batch)
        paging = payload.get("paging") or {}
        total = paging.get("total")
        offset += len(batch)
        if not batch or (total is not None and offset >= total) or len(batch) < 100:
            return items


def _prefer_size(variants: list[dict], printfile_variant_ids: set[int], size: str, product_id: int) -> dict:
    shared = [variant for variant in variants if int(variant["id"]) in printfile_variant_ids]
    pool = shared or variants
    for variant in pool:
        if str(variant.get("size", "")).strip() == size:
            return variant
    if not pool:
        raise SystemExit(f"Printful returned no variants for product {product_id}.")
    return pool[0]


def build_catalog(product_id: int) -> dict:
    product = profiles.profile(product_id)
    product_id = int(product_id)
    region = "selling_region_name=worldwide"
    product_payload = request_json("GET", f"/v2/catalog-products/{product_id}?{region}")
    product_data = product_payload.get("data") or product_payload
    variants = _pages(f"/v2/catalog-products/{product_id}/catalog-variants?{region}")
    printfiles_payload = request_json("GET", f"/mockup-generator/printfiles/{product_id}")
    printfiles = printfiles_payload.get("result") or printfiles_payload.get("data") or {}
    styles = _pages(
        f"/v2/catalog-products/{product_id}/mockup-styles?default_mockup_styles=true"
    )

    available = printfiles.get("available_placements") or {}
    v2_placements = product_data.get("placements") or []
    titles = {key: title for key, title in available.items()}
    keys = []
    seen = set()
    for item in v2_placements:
        key = item.get("placement")
        if key and key not in seen:
            keys.append(key)
            seen.add(key)
    for key in available:
        if key not in seen:
            keys.append(key)
            seen.add(key)
    mapped = map_placements([{"key": key, "title": titles.get(key, "")} for key in keys])
    require_shoe_roles(mapped, keys, product["shoe_roles"])

    printfile_by_id = {item["printfile_id"]: item for item in printfiles.get("printfiles") or []}
    variant_rows = printfiles.get("variant_printfiles") or []
    printfile_variant_ids = {int(row["variant_id"]) for row in variant_rows}
    variant = _prefer_size(variants, printfile_variant_ids, product["preview_size"], product_id)
    variant_id = int(variant["id"])
    variant_row = next(
        (row for row in variant_rows if int(row["variant_id"]) == variant_id),
        variant_rows[0] if variant_rows else None,
    )
    if variant_row is None:
        raise SystemExit("Printful printfiles response did not include variant print files.")

    technique_by_key = {
        item.get("placement"): item.get("technique")
        for item in v2_placements
        if item.get("placement")
    }
    default_technique = ""
    for technique in product_data.get("techniques") or []:
        if technique.get("is_default"):
            default_technique = technique.get("key") or ""
            break
    if not default_technique and product_data.get("techniques"):
        default_technique = product_data["techniques"][0].get("key") or ""

    inches = {
        item.get("placement"): item
        for item in variant.get("placement_dimensions") or []
    }
    area_type = {}
    for style_group in styles:
        area_type.setdefault(style_group.get("placement"), style_group.get("print_area_type"))

    placements = {}
    for role, info in mapped["roles"].items():
        if info is None:
            continue
        key = info["key"]
        printfile_id = (variant_row.get("placements") or {}).get(key)
        spec = printfile_by_id.get(printfile_id)
        if spec is None and role == "branding":
            continue
        spec = require_pixel_size(spec, key)
        inch = inches.get(key) or {}
        placements[role] = {
            "api_placement": key,
            "title": info.get("title") or key,
            "technique": technique_by_key.get(key) or default_technique,
            "width_px": int(spec["width"]),
            "height_px": int(spec["height"]),
            "dpi": int(spec.get("dpi") or 150),
            "fill_mode": spec.get("fill_mode") or "fit",
            "width_in": inch.get("width"),
            "height_in": inch.get("height"),
            "print_area_type": area_type.get(key),
        }

    style_ids = []
    used_roles = set(placements)
    api_keys = {item["api_placement"] for item in placements.values()}
    for style_group in styles:
        if style_group.get("placement") not in api_keys:
            continue
        for style in style_group.get("mockup_styles") or []:
            restricted = style.get("restricted_to_variants")
            if restricted and variant_id not in restricted:
                continue
            style_id = style.get("id")
            if style_id not in style_ids:
                style_ids.append(style_id)
            if len(style_ids) >= 4:
                break
        if len(style_ids) >= 4:
            break
    if not style_ids:
        raise SystemExit("Printful returned no mockup styles for the mapped placements.")

    return {
        "product_id": product_id,
        "style": product["style"],
        "cut": product["cut"],
        "variant_id": variant_id,
        "variant_size": str(variant.get("size") or ""),
        "variant_name": variant.get("name") or "",
        "placements": placements,
        "mockup_style_ids": style_ids,
        "roles_present": sorted(used_roles),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--slug", required=True)
    parser.add_argument("--style", choices=profiles.STYLES, required=True)
    parser.add_argument("--cut", choices=profiles.CUTS, required=True)
    args = parser.parse_args(argv)
    product_id = profiles.product_for(args.style, args.cut)
    folder = design_dir(repo_root(), args.slug)
    recorded = intake.shoe_of(repo_root(), args.slug)
    if recorded and int(recorded["product_id"]) != product_id:
        raise SystemExit(
            f"The brief for this design says {recorded['cut']} {recorded['style']} "
            f"(product {recorded['product_id']}). Refusing to fetch a different shoe."
        )
    existing = folder / "02-template" / "catalog.json"
    if existing.is_file():
        old_id = json.loads(existing.read_text(encoding="utf-8")).get("product_id")
        if old_id is not None and int(old_id) != product_id:
            raise SystemExit(
                f"This design is already product {old_id}. "
                "Refusing to replace it with a different shoe."
            )
    catalog = build_catalog(product_id)
    folder = write_design(repo_root(), args.slug, catalog)
    intake.set_shoe(repo_root(), args.slug, args.style, args.cut)
    print(f"Wrote {folder / '02-template' / 'catalog.json'}")
    print(f"Wrote {folder / '02-template' / 'specs.md'}")
    print(
        f"{profiles.profile(product_id)['title'].capitalize()} (product {product_id}). "
        f"Preview variant {catalog['variant_id']} "
        f"(size {catalog['variant_size'] or 'unspecified'}). "
        "The print files are shared across sizes. This variant is only for the mockup photo."
    )
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
