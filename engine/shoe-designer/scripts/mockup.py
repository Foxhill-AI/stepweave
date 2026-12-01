"""Upload public print-file URLs and request a Printful mockup."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import urllib.request
from pathlib import Path

import profiles
from printful_http import PrintfulError, repo_root, request_json
from template_record import catalog_product_id, design_dir, iteration_dir

VIEW_LABELS = (
    ("outside", ("outside",)),
    ("inside", ("inside",)),
    ("front", ("front",)),
    ("heel", ("heel", "back")),
    ("top", ("top",)),
)


def _load_json(path: Path) -> dict:
    if not path.is_file():
        raise SystemExit(f"Missing {path}.")
    return json.loads(path.read_text(encoding="utf-8"))


def require_style_ids(catalog: dict) -> list:
    """Use only the style ids catalog.py saved. Do not invent one."""
    ids = catalog.get("mockup_style_ids")
    if not isinstance(ids, list) or not ids:
        raise SystemExit("Catalog has no mockup style ids. Refusing to invent one.")
    return list(ids)


def shoe_roles(catalog: dict) -> list[str]:
    """The print files this shoe's mockup needs, from its profile."""
    placements = catalog.get("placements") or {}
    roles = list(profiles.profile(catalog_product_id(catalog))["shoe_roles"])
    missing = [role for role in roles if role not in placements]
    if missing:
        raise SystemExit(
            f"Catalog is missing a print file this shoe needs ({', '.join(missing)}). "
            "Refusing to invent a placement. Run catalog.py again."
        )
    return roles


def right_placement(catalog: dict) -> str:
    """Printful's placement key for the right shoe, as the catalog recorded it."""
    return str(catalog["placements"]["right_quarter"]["api_placement"])


def _require_https(urls: dict, roles: list[str]) -> dict[str, str]:
    needed = list(roles)
    if "branding" in urls:
        needed.append("branding")
    missing = [role for role in needed if not str(urls.get(role, "")).startswith("https://")]
    if missing:
        raise SystemExit(
            "Printful downloads each print file from a public HTTPS URL. "
            f"These roles still need URLs: {', '.join(missing)}.\n"
            "Pass --urls with a JSON object of role to https URL. "
            "Do not send a local disk path."
        )
    return {role: urls[role] for role in needed}


def view_label(text: str) -> str | None:
    """outside / inside / front / heel / top from a Printful view or display name."""
    lowered = " ".join(str(text or "").lower().split())
    for label, needles in VIEW_LABELS:
        if any(word in lowered for word in needles):
            return label
    return None


def _pages(path: str) -> list[dict]:
    items: list[dict] = []
    offset = 0
    while True:
        payload = request_json("GET", f"{path}{'&' if '?' in path else '?'}limit=100&offset={offset}")
        batch = payload.get("data") or []
        items.extend(batch)
        paging = payload.get("paging") or {}
        total = paging.get("total")
        offset += len(batch)
        if not batch or (total is not None and offset >= total) or len(batch) < 100:
            return items


def extra_style_ids(catalog: dict) -> tuple[list, dict[int, str]]:
    """Style ids for this request. Extra outside/inside ids are not written back to catalog.json."""
    saved = require_style_ids(catalog)
    labels: dict[int, str] = {}
    by_label: dict[str, object] = {}
    try:
        groups = _pages(f"/v2/catalog-products/{int(catalog['product_id'])}/mockup-styles")
    except SystemExit:
        return saved, labels
    for group in groups:
        if group.get("placement") != right_placement(catalog):
            continue
        for style in group.get("mockup_styles") or []:
            style_id = style.get("id")
            label = view_label(style.get("view_name") or style.get("view") or style.get("title") or "")
            if style_id is None or label is None or label in by_label:
                continue
            by_label[label] = style_id
            labels[int(style_id)] = label
    found = [by_label[name] for name in ("outside", "inside", "front", "heel") if name in by_label]
    if not any(name in by_label for name in ("outside", "inside")):
        return saved, labels
    merged = []
    for style_id in [*found, *saved]:
        if style_id not in merged:
            merged.append(style_id)
    return merged, labels


def variant_for_request(catalog: dict, sole_hint: str = "") -> int:
    """The catalog variant for this photo. A white sole in the brief is used when Printful lists it."""
    current = int(catalog["variant_id"])
    hint = sole_hint.lower()
    if "white" not in hint:
        return current
    try:
        variants = _pages(
            f"/v2/catalog-products/{int(catalog['product_id'])}/catalog-variants?selling_region_name=worldwide"
        )
    except SystemExit:
        return current
    size = str(catalog.get("variant_size") or "9")
    for variant in variants:
        name = str(variant.get("name") or "")
        color = str(variant.get("color") or "")
        if str(variant.get("size") or "").strip() == size and "white" in f"{name} {color}".lower():
            return int(variant["id"])
    return current


def _upload(role: str, url: str) -> dict | None:
    """Create a library file. A 403 means the token cannot; the hosted URL is still sent on the task."""
    try:
        payload = request_json(
            "POST",
            "/v2/files",
            {"role": "printfile", "url": url, "filename": f"{role}.png", "visible": True},
        )
    except PrintfulError as exc:
        if exc.status == 403:
            print(f"POST /v2/files refused (403) for {role}. Passing the hosted URL to the mockup task.")
            return None
        raise
    return payload.get("data") or payload


def _placement_layers(catalog: dict, urls: dict[str, str], with_position: bool) -> list[dict]:
    placements = []
    for role, spec in catalog["placements"].items():
        if role not in urls:
            continue
        layer: dict = {"type": "file", "url": urls[role]}
        if with_position:
            width_in, height_in = spec.get("width_in"), spec.get("height_in")
            if not width_in or not height_in:
                raise SystemExit(
                    f"Printful asked for a position, and the catalog has no inch size for {role}. "
                    "Refusing to invent one."
                )
            layer["position"] = {
                "area_width": width_in,
                "area_height": height_in,
                "width": width_in,
                "height": height_in,
                "top": 0,
                "left": 0,
            }
        placements.append(
            {
                "placement": spec["api_placement"],
                "technique": spec.get("technique") or "sublimation",
                "layers": [layer],
            }
        )
    return placements


def _mockup_task(
    catalog: dict, urls: dict[str, str], style_ids: list, variant_id: int, with_position: bool = False
) -> dict:
    def post(with_position: bool) -> dict:
        body = {
            "format": "jpg",
            "mockup_width_px": 1000,
            "products": [
                {
                    "source": "catalog",
                    "mockup_style_ids": style_ids,
                    "catalog_product_id": catalog["product_id"],
                    "catalog_variant_ids": [variant_id],
                    "placements": _placement_layers(catalog, urls, with_position),
                }
            ],
        }
        payload = request_json("POST", "/v2/mockup-tasks", body)
        data = payload.get("data")
        if isinstance(data, list):
            if not data:
                raise SystemExit(f"Printful returned no mockup task: {payload}")
            return data[0]
        if isinstance(data, dict):
            return data
        if payload.get("id"):
            return payload
        raise SystemExit(f"Unexpected mockup response: {payload}")

    if with_position:
        return post(True)
    try:
        return post(False)
    except SystemExit as exc:
        if "position" in str(exc).lower():
            return post(True)
        raise


def _poll(task_id: int) -> dict:
    first = float(os.environ.get("STEPWEAVE_MOCKUP_POLL_S", "10"))
    later = min(5.0, first) if first else 0.0
    if first:
        time.sleep(first)
    for _ in range(36):
        payload = request_json("GET", f"/v2/mockup-tasks?id={task_id}")
        data = payload.get("data")
        task = data[0] if isinstance(data, list) and data else data if isinstance(data, dict) else payload
        status = (task or {}).get("status")
        print(f"Mockup task {task_id}: {status}")
        if status == "completed":
            return task
        if status in {"failed", "error"}:
            raise SystemExit(f"Mockup task failed: {json.dumps(task)}")
        if later:
            time.sleep(later)
    raise SystemExit(f"Mockup task {task_id} did not finish.")


def _fetch(url: str, path: Path) -> None:
    fake = os.environ.get("STEPWEAVE_FAKE_DOWNLOADS", "").strip()
    if fake:
        mapping = json.loads(Path(fake).read_text(encoding="utf-8") if fake.endswith(".json") else fake)
        source = mapping.get(url)
        if not source:
            raise SystemExit(f"No fake download for {url}.")
        shutil.copyfile(source, path)
        return
    urllib.request.urlretrieve(url, path)


def _download(task: dict, destination: Path, labels: dict[int, str] | None = None,
              right: str = "") -> list[str]:
    destination.mkdir(parents=True, exist_ok=True)
    saved = []
    used_labels: set[str] = set()
    labels = labels or {}
    spare: list[tuple[str, Path]] = []
    for variant in task.get("catalog_variant_mockups") or []:
        for index, mockup in enumerate(variant.get("mockups") or []):
            url = mockup.get("mockup_url")
            if not url:
                continue
            placement = str(mockup.get("placement") or "view")
            style_id = mockup.get("style_id", index)
            name = f"{style_id}-{placement}.jpg"
            path = destination / name
            _fetch(url, path)
            saved.append(str(path.resolve()))
            label = labels.get(int(style_id) if str(style_id).isdigit() else -1) or view_label(
                mockup.get("display_name") or mockup.get("title") or ""
            )
            if label and placement in {right, "right_quarter"} and label not in used_labels:
                copy = destination / f"{label}.jpg"
                shutil.copyfile(path, copy)
                used_labels.add(label)
                saved.append(str(copy.resolve()))
            elif label:
                spare.append((label, path))
    # Printful files some views, such as the front of a lace-up, under another placement.
    for label, path in spare:
        if label not in used_labels:
            copy = destination / f"{label}.jpg"
            shutil.copyfile(path, copy)
            used_labels.add(label)
            saved.append(str(copy.resolve()))
    if not saved:
        raise SystemExit(f"Completed task included no mockup URLs: {json.dumps(task)}")
    return saved


def request_photos(root: Path, slug: str, iteration: str, urls: dict, sole_hint: str = "") -> list[str]:
    """Host URLs in, saved JPEGs out. Does not place an order."""
    folder = iteration_dir(root, slug, iteration)
    catalog = _load_json(design_dir(root, slug) / "02-template" / "catalog.json")
    urls = _require_https(urls, shoe_roles(catalog))
    style_ids, labels = extra_style_ids(catalog)
    variant_id = variant_for_request(catalog, sole_hint)
    for role, url in urls.items():
        uploaded = _upload(role, url)
        if uploaded is None:
            # The token cannot create library files, so the others would be refused too. Each refused
            # call counts toward Printful's rate limit, which then refused the photo request (2026-12-01).
            print("Skipping the other files: the hosted URLs go on the mockup task.")
            break
        if uploaded.get("id"):
            print(f"Uploaded {role} as file {uploaded.get('id')}")
    task = _mockup_task(catalog, urls, style_ids, variant_id)
    task_id = task.get("id")
    if task.get("status") != "completed":
        try:
            task = _poll(int(task_id))
        except SystemExit as exc:
            # Printful accepts the task, then fails it when a file is still being processed
            # and no position was sent. Ask again with the full-area position.
            if "position data" not in str(exc).lower():
                raise
            print("Printful needed a position for a file it had not processed. Asking again with one.")
            task = _mockup_task(catalog, urls, style_ids, variant_id, with_position=True)
            if task.get("status") != "completed":
                task = _poll(int(task["id"]))
    saved = _download(task, folder / "mockups", labels, right_placement(catalog))
    try:
        # One sheet of the named views, so the raw files never need to be opened one by one.
        import contact_sheet

        saved.append(str(contact_sheet.photo_sheet(folder / "mockups").resolve()))
    except (SystemExit, OSError) as exc:
        print(f"No contact sheet: {exc}")
    return saved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--slug", required=True)
    parser.add_argument("--iteration", required=True)
    parser.add_argument("--urls", required=True)
    args = parser.parse_args(argv)
    saved = request_photos(repo_root(), args.slug, args.iteration, _load_json(Path(args.urls)))
    print("Mockups saved:")
    for path in saved:
        print(path)
    print("Printful mockup URLs expire. The saved files are the copies to show.")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
