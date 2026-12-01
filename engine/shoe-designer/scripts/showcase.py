"""Write one HTML page that shows the designs: name, chosen concept, Printful photos, and a few numbers.

The page is a single file with its pictures inside it, so it can be opened from disk or sent to
someone. It reads the design folders and changes nothing in them.

A design is shown when it has a brief and at least one saved Printful photo. Trial and calibration
folders have no brief, so they stay out. A design's `showcase.json` can set `"name"`, `"tagline"`,
`"hide": true`, or `"brand": "<brand-slug>"` to tie the shoe to a brand starter kit in
`brands/<brand-slug>/brand.json` (optional; see the brand-starter-kit skill). A brand whose logo is made
for a dark ground (neon, white lettering) names that colour as `"logo_background"` in its brand.json.
"""

from __future__ import annotations

import argparse
import base64
import html
import io
import json
import re
import sys
import time
from pathlib import Path

from PIL import Image

import board
import intake
import profiles
from printful_http import repo_root
from template_record import ITERATION, design_dir

VIEWS = ("outside", "inside", "front", "heel", "top")


def _cutout(path: Path, longest: int) -> str:
    """A picture with a transparent background as a PNG data URI, trimmed to what is drawn."""
    with Image.open(path) as source:
        image = source.convert("RGBA")
    box = image.getchannel("A").getbbox()
    if box:
        image = image.crop(box)
    if max(image.size) > longest:
        image.thumbnail((longest, longest), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def _picture(path: Path, longest: int, quality: int = 84, ground: str = "#FFFFFF") -> str:
    """A picture as a data URI, scaled down so the page stays small. Clear parts show the ground colour."""
    with Image.open(path) as source:
        image = source.convert("RGBA")
    return _picture_of(image, longest, quality, ground)


def _picture_of(image: Image.Image, longest: int, quality: int = 84, ground: str = "#FFFFFF") -> str:
    image = image.convert("RGBA")
    if max(image.size) > longest:
        image.thumbnail((longest, longest), Image.Resampling.LANCZOS)
    flat = Image.new("RGB", image.size, ground)
    flat.paste(image, (0, 0), image)
    buffer = io.BytesIO()
    flat.save(buffer, "JPEG", quality=quality, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def _brief(folder: Path) -> tuple[str, str]:
    """The design's name and one-line summary, from its brief."""
    path = folder / "01-concept" / "brief.md"
    if not path.is_file():
        return "", ""
    text = path.read_text(encoding="utf-8")
    title = re.search(r"^#\s+(.+)$", text, re.M)
    name = title.group(1).strip() if title else ""
    name = re.sub(r"^brief\s*[:—–-]\s*", "", name, flags=re.I)
    name = re.sub(r"\s*[:—–-]\s*brief$", "", name, flags=re.I).strip()
    found = re.search(r"^\*\*Summary\*\*:\s*(.+)$", text, re.M)
    return name, (found.group(1).strip() if found else "")


def _date(text: str) -> str:
    """2026-11-13 as 13 November 2026."""
    try:
        stamp = time.strptime(text[:10], "%Y-%m-%d")
    except ValueError:
        return ""
    return f"{stamp.tm_mday} {time.strftime('%B %Y', stamp)}"


def _shoe_title(root: Path, slug: str) -> str:
    for source in (design_dir(root, slug) / "02-template" / "catalog.json", design_dir(root, slug) / "01-concept" / "intake.json"):
        if not source.is_file():
            continue
        data = json.loads(source.read_text(encoding="utf-8"))
        product = data.get("product_id") or (data.get("shoe") or {}).get("product_id")
        try:
            return str(profiles.profile(int(product))["title"])
        except (SystemExit, KeyError, TypeError, ValueError):
            continue
    return ""


def load_brand(root: Path, brand: str) -> dict | None:
    """A brand starter kit's card details, or None when the brand has no brand.json."""
    folder = root / "brands" / brand
    record = folder / "brand.json"
    if not record.is_file():
        return None
    data = json.loads(record.read_text(encoding="utf-8"))
    logo = folder / str(data.get("logo") or "")
    icon = folder / str(data.get("icon") or "")
    ground = str(data.get("logo_background") or "")
    return {
        "slug": brand,
        "name": str(data.get("name") or brand),
        "tagline": str(data.get("tagline") or ""),
        "palette": [str(c) for c in data.get("palette") or [] if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c))],
        "logo": logo if data.get("logo") and logo.is_file() else None,
        "icon": icon if data.get("icon") and icon.is_file() else None,
        "ground": ground if re.fullmatch(r"#[0-9a-fA-F]{6}", ground) else "",
        "folder": folder,
    }


# ---------------------------------------------------------------- the brand book

# A brand's folder of pictures, and the words in a brand.md heading that say a section is about that folder.
BOOK_FOLDERS = (("logo", ("logo", "icon")), ("tile", ("tile",)), ("landscape", ("landscape",)),
                ("theme", ("theme",)), ("templates", ("template",)))
BOOK_FOLDER_NAMES = {"logo": "Logo", "tile": "Print tile", "landscape": "Landscapes", "theme": "Theme", "templates": "Templates"}
BOOK_PICTURES = 8                       # per folder; the rest are counted, not shown
BOOK_LEFT_OUT = ("related pages",)      # sections that only link to other files
PICTURE_TYPES = (".png", ".jpg", ".jpeg", ".webp")
_ITEM = r"\s*(?:[-*]|\d+\.)\s+"         # the start of a list item


def _inline(text: str) -> str:
    """One line of a brand page as HTML: bold, code, a swatch beside each colour. Source notes and links are dropped."""
    text = re.sub(r"\s*\(source: [^)]*\)", "", text)
    text = re.sub(r"\[\[(?:[^\]|]+\|)?([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)

    def code(match: re.Match) -> str:
        inner = match.group(1)
        chip = f'<i class="chip" style="background:{inner}"></i>' if re.fullmatch(r"#[0-9a-fA-F]{6}", inner) else ""
        return f"{chip}<code>{inner}</code>"

    out = re.sub(r"`([^`]+)`", code, _esc(text))
    return re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", out)


def _blocks(body: str) -> str:
    """The body of one brand.md section as HTML: paragraphs, lists and tables."""
    out, lines, at = "", body.splitlines(), 0
    while at < len(lines):
        line = lines[at].rstrip()
        if not line.strip() or line.strip() == "---":
            at += 1
        elif line.lstrip().startswith("|"):
            rows = []
            while at < len(lines) and lines[at].lstrip().startswith("|"):
                rows.append([cell.strip() for cell in lines[at].strip().strip("|").split("|")])
                at += 1
            rows = [row for row in rows if not all(re.fullmatch(r":?-+:?", cell) for cell in row)]
            head = "".join(f"<th>{_inline(cell)}</th>" for cell in rows[0]) if rows else ""
            rest = "".join("<tr>" + "".join(f"<td>{_inline(cell)}</td>" for cell in row) + "</tr>" for row in rows[1:])
            out += f"<table><thead><tr>{head}</tr></thead><tbody>{rest}</tbody></table>"
        elif re.match(_ITEM, line):
            items: list[list[str]] = []
            while at < len(lines) and lines[at].strip() and (re.match(_ITEM, lines[at]) or lines[at][:1] == " "):
                text = re.sub(_ITEM, "", lines[at], count=1).strip()
                if lines[at][:1] != " " or not items:
                    items.append([text])
                else:
                    items[-1].append(text)      # an indented line under an item stays with it
                at += 1
            out += "<ul>" + "".join(f"<li>{'<br>'.join(_inline(part) for part in item)}</li>" for item in items) + "</ul>"
        elif line.startswith("```"):
            at += 1
            block = []
            while at < len(lines) and not lines[at].startswith("```"):
                block.append(lines[at])
                at += 1
            at += 1
            out += f"<pre>{_esc(chr(10).join(block))}</pre>"
        elif line.startswith("### "):
            out += f"<h5>{_inline(line[4:])}</h5>"
            at += 1
        else:
            para = []
            while at < len(lines) and lines[at].strip() and (not para or not re.match(r"\s*(?:[-*]\s|\d+\.\s|\||### |```)", lines[at])):
                para.append(lines[at].strip())
                at += 1
            out += "<p>" + "<br>".join(_inline(part) for part in para) + "</p>"
    return out


def read_brand_page(folder: Path) -> dict | None:
    """A brand's brand.md as an opening and its sections, or None when the brand has no page."""
    page = folder / "brand.md"
    if not page.is_file():
        return None
    text = page.read_text(encoding="utf-8")
    parts = re.split(r"^## +(.+?)\s*$", text, flags=re.M)
    opening = [line for line in parts[0].splitlines() if not line.startswith("# ") and not line.startswith("**Sources**")]
    updated = re.search(r"^\*\*Last updated\*\*:\s*(.+)$", parts[0], re.M)
    opening = [line for line in opening if not line.startswith("**Last updated**")]
    sections = [(parts[i].strip(), parts[i + 1].strip()) for i in range(1, len(parts) - 1, 2)]
    return {"opening": "\n".join(opening).strip(), "updated": updated.group(1).strip() if updated else "",
            "sections": [(head, body) for head, body in sections if head.lower() not in BOOK_LEFT_OUT]}


def _book_pictures(folder: Path, ground: str = "#FFFFFF") -> str:
    """Every picture in one folder of a brand, small, each opening larger on a click."""
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in PICTURE_TYPES) if folder.is_dir() else []
    if not files:
        return ""
    figures = "".join(
        f'<figure data-zoom title="{_esc(path.name)}"><img loading="lazy" src="{_picture(path, 900, 80, ground)}" alt="{_esc(path.name)}">'
        f'<figcaption>{_esc(path.name)}</figcaption></figure>' for path in files[:BOOK_PICTURES])
    more = f'<p class="bookmore">and {len(files) - BOOK_PICTURES} more in the brand\'s {_esc(folder.name)} folder</p>' if len(files) > BOOK_PICTURES else ""
    return f'<div class="bookpics">{figures}</div>{more}'


def brand_book(brand: dict) -> str:
    """Everything the brand's own page says, with its pictures, as one fold-out panel. Empty when there is no brand.md."""
    folder = brand["folder"]
    read = read_brand_page(folder)
    if read is None:
        return ""
    ground = brand["ground"] or "#FFFFFF"
    left = [name for name, _ in BOOK_FOLDERS if (folder / name).is_dir()]
    body = _blocks(read["opening"]) + _book_pictures(folder)      # pictures kept beside brand.md, such as a kit sheet
    for head, text in read["sections"]:
        pictures = ""
        for name, words in BOOK_FOLDERS:
            if name in left and any(word in head.lower() for word in words):
                left.remove(name)
                pictures += _book_pictures(folder / name, ground if name == "logo" else "#FFFFFF")
        body += f'<section><h4>{_inline(head)}</h4>{_blocks(text)}{pictures}</section>'
    for name in left:      # a folder no section spoke of still shows its pictures
        pictures = _book_pictures(folder / name, ground if name == "logo" else "#FFFFFF")
        if pictures:
            body += f'<section><h4>{_esc(BOOK_FOLDER_NAMES[name])}</h4>{pictures}</section>'
    updated = f'<span>Last updated {_esc(read["updated"])}</span>' if read["updated"] else ""
    return (f'<details class="book" id="book-{_esc(brand["slug"])}"><summary><b>The {_esc(brand["name"])} brand book</b>'
            f'<span>The story, colours, type, logo, prints and shoe templates</span>{updated}</summary>'
            f'<div class="bookbody">{body}</div></details>')


def gather(root: Path, slug: str) -> dict | None:
    """What the page shows for one design, or None when the design is not shown."""
    folder = design_dir(root, slug)
    settings_path = folder / "showcase.json"
    settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.is_file() else {}
    if settings.get("hide"):
        return None
    name, summary = _brief(folder)
    photos = {}
    # A finished design shows the iteration that was approved, not a later one tried after it.
    approved = str((board.stop_record(root, slug) or {}).get("iteration") or "")
    if approved and (folder / "04-final").is_dir() and list((folder / "04-final").glob("*_FINAL_*.png")):
        photos = board.latest_photos(root, slug, approved)
    photos = photos or board.latest_photos(root, slug)
    if not name or not photos:
        return None
    iterations = folder / "03-iterations"
    names = sorted(path.name for path in iterations.iterdir() if path.is_dir() and ITERATION.fullmatch(path.name))
    with_photos = [item for item in names if any((iterations / item / "mockups").glob("*.jpg"))]
    stop = board.stop_record(root, slug) or {}
    final = sorted((folder / "04-final").glob("*_FINAL_*.png")) if (folder / "04-final").is_dir() else []
    concept = board.concept_image(root, slug)
    inspiration = intake.inspiration_files(root, slug)
    concepts = len(list((folder / "01-concept").glob(f"{slug}_concept-*.png")))
    shots = iterations / photos["iteration"] / "mockups"
    order = {label: index for index, label in enumerate(VIEWS)}
    views = sorted(photos["photos"], key=lambda item: order.get(Path(item["file"]).stem, 99))
    started = ""
    record = folder / "01-concept" / "intake.json"
    if record.is_file():
        data = json.loads(record.read_text(encoding="utf-8"))
        dates = [str(item.get("added") or "") for key in ("inspiration", "concepts", "logos") for item in data.get(key) or []]
        started = min((item for item in dates if item), default="")
    brand = load_brand(root, str(settings["brand"])) if settings.get("brand") else None
    return {
        "slug": slug,
        "root": root,
        "brand": brand,
        "name": str(settings.get("name") or name),
        "tagline": str(settings.get("tagline") or summary),
        "prompt": summary,
        "starter_prompt": str(settings.get("starter_prompt") or ""),
        "shoe": _shoe_title(root, slug),
        "finished": bool(final),
        "approved": bool(stop),
        "finished_on": _date(str(stop.get("confirmed") or "")),
        "started_on": _date(started),
        "rounds": len(names),
        "previews": len(with_photos),
        "concepts": concepts,
        "photo_iteration": photos["iteration"],
        "views": [{"label": item["label"], "path": shots / item["file"]} for item in views],
        "concept": concept,
        "inspiration": inspiration[0] if (concept is None and inspiration) else None,
        "prints": final,
        "modified": photos["modified"],
    }


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _brand_chip(brand: dict | None) -> str:
    if not brand:
        return ""
    logo = f'<img src="{_picture(brand["logo"], 160, 84, brand["ground"] or "#FFFFFF")}" alt="">' if brand["logo"] else ""
    swatches = "".join(f'<i style="background:{_esc(c)}" title="{_esc(c)}"></i>' for c in brand["palette"])
    line = f'<span class="brand-line">{_esc(brand["tagline"])}</span>' if brand["tagline"] else ""
    return (f'<a class="brandchip" href="#brand-{_esc(brand["slug"])}">{logo}'
            f'<span><b>{_esc(brand["name"])}</b>{line}</span><span class="swatches">{swatches}</span></a>')


def _brands_section(designs: list[dict]) -> str:
    groups: dict[str, list[dict]] = {}
    for item in designs:
        if item["brand"]:
            groups.setdefault(item["brand"]["slug"], []).append(item)
    if not groups:
        return ""
    cards = ""
    for slug, items in groups.items():
        brand = items[0]["brand"]
        # Every card opens with the same band: the logo on a pale tint of the brand's first colour.
        # A logo made for a dark ground gets that ground instead.
        if brand["ground"] and brand["logo"]:
            tint = f' style="background:{_esc(brand["ground"])}"'
        else:
            tint = f' style="--tint:{_esc(brand["palette"][0])}"' if brand["palette"] else ""
        if brand["logo"]:
            src, tile = _logo(brand["logo"])
            mark = f'<img{" class=tile" if tile else ""} src="{src}" alt="{_esc(brand["name"])} logo">'
        else:
            mark = f'<span class="monogram" aria-hidden="true">{_esc(_initials(brand["name"]))}</span>'
        strip = "".join(f'<i style="background:{_esc(c)}" title="{_esc(c)}"></i>' for c in brand["palette"])
        shown = items[:BRAND_SHOES]
        shoes = "".join(
            f'<a href="#{_esc(i["slug"])}" title="{_esc(i["name"])}" aria-label="{_esc(i["name"])}">'
            f'<img src="{_picture(i["views"][0]["path"], 112, 80)}" alt=""></a>'
            for i in shown
        )
        if len(items) > len(shown):
            shoes += f'<span class="more">+{len(items) - len(shown)} more</span>'
        count = f'{len(items)} design{"" if len(items) == 1 else "s"}'
        line = f'<p>{_esc(brand["tagline"])}</p>' if brand["tagline"] else ""
        cards += (f'<div class="brandcard" id="brand-{_esc(slug)}"><div class="stage"{tint}>{mark}</div>'
                  f'<div class="strip">{strip}</div><div class="about"><h3>{_esc(brand["name"])}</h3>{line}'
                  f'{_tile_picker(items[0]["root"], slug, items)}'
                  + (f'<a class="booklink" href="#book-{_esc(slug)}">Read the brand book</a>'
                     if (brand["folder"] / "brand.md").is_file() else "") +
                  f'<div class="brandshoes"><b>{count}</b><div>{shoes}</div></div></div></div>')
    # Split the cards into even rows, so a row never ends with one card by itself at the left.
    rows = -(-len(groups) // 4)
    across = -(-len(groups) // rows)
    return ('<section class="brands"><h2>Brands</h2>'
            '<p class="lede">Some shoes belong to a brand with its own logo and colours. The shoes below are grouped by brand. Pick a shoe to jump to it.</p>'
            f'<div class="brandgrid" style="--across:{across}">{cards}</div></section>')


BRAND_SHOES = 8


def _tile_picker(root: Path, brand: str, items: list[dict]) -> str:
    """A brand card's link to its tile picker: every print tile the brand has, numbered, laid flat on one of
    the brand's own shoes. Nothing for a brand with fewer than two tiles. The picture is drawn here, into the page."""
    import pattern_shoe  # here, not at the top: pattern_shoe pulls in the whole build

    try:
        tiles = pattern_shoe.brand_tiles(root, brand)[:pattern_shoe.MAX_PICKER_TILES]
    except SystemExit:
        return ""
    if len(tiles) < 2:
        return ""
    for item in items:
        try:
            sheet, _, listed = pattern_shoe.picker_sheet(root, item["slug"], tiles, scale_in=pattern_shoe.PICKER_SCALE_IN)
        except (SystemExit, OSError, KeyError, ValueError):
            continue          # this shoe has no saved template to lay the tiles on; try the brand's next one
        on = f' on the {item["shoe"]}' if item["shoe"] else ""
        return (f'<button class="tilepick" type="button" data-zoom title="Flat views of the printed side piece, not photos">'
                f'<img hidden src="{_picture_of(sheet, 1900, 82)}" alt="{_esc(item["brand"]["name"])} tile picker">'
                f'Tile picker</button><span class="tilenote">{len(listed)} tiles, laid flat{_esc(on)}</span>')
    return ""


def _logo(path: Path) -> tuple[str, bool]:
    """A brand logo for its card, and whether it is a solid picture that needs a frame of its own."""
    with Image.open(path) as source:
        solid = source.convert("RGBA").getchannel("A").getextrema()[0] == 255
    return (_picture(path, 320, 88), True) if solid else (_cutout(path, 480), False)


def _initials(name: str) -> str:
    return "".join(word[0] for word in name.split()[:2]).upper()


def _card(design: dict, number: int) -> str:
    views = design["views"]
    hero = _picture(views[0]["path"], 1400)
    thumbs = "".join(
        f'<button class="thumb{" on" if index == 0 else ""}" data-full="{_picture(item["path"], 1400)}" '
        f'data-label="{_esc(item["label"])}" aria-label="{_esc(item["label"])} view">'
        f'<img src="{_picture(item["path"], 220, 78)}" alt=""><span>{_esc(item["label"])}</span></button>'
        for index, item in enumerate(views)
    )
    source = design["concept"] or design["inspiration"]
    source_label = "Chosen concept" if design["concept"] else "Inspiration"
    source_note = (
        "The picture the design was aiming for." if design["concept"] else "The picture the customer brought. No concept shoe was drawn."
    )
    before = (
        f'<figure class="concept"><div class="frame" data-zoom><img src="{_picture(source, 1100)}" alt="{_esc(source_label)} for {_esc(design["name"])}"></div>'
        f"<figcaption><b>{source_label}</b>{source_note}</figcaption></figure>"
        if source
        else '<figure class="concept empty"><div class="frame"></div><figcaption><b>Concept</b>Designed from a written brief.</figcaption></figure>'
    )
    status = "Finished" if design["finished"] else "Approved · left shoe in progress" if design["approved"] else "In progress"
    facts = [
        (str(design["rounds"]), "design round" + ("" if design["rounds"] == 1 else "s")),
        (str(design["previews"]), "Printful preview" + ("" if design["previews"] == 1 else "s")),
    ]
    if design["concepts"]:
        facts.append((str(design["concepts"]), "concept" + ("" if design["concepts"] == 1 else "s") + " explored"))
    if design["prints"]:
        facts.append((str(len(design["prints"])), "print files ready"))
    numbers = "".join(f"<div><dt>{_esc(value)}</dt><dd>{_esc(label)}</dd></div>" for value, label in facts)
    dates = " · ".join(
        part
        for part in (
            f"Started {design['started_on']}" if design["started_on"] else "",
            f"Approved {design['finished_on']}" if design["finished_on"] else "",
        )
        if part
    )
    prints = ""
    if design["prints"]:
        tiles = "".join(
            f'<figure data-zoom><img src="{_picture(path, 520, 80)}" alt="{_esc(path.name)}"><figcaption>'
            f'{_esc(_print_label(path.name))}</figcaption></figure>'
            for path in design["prints"]
        )
        prints = f'<details class="prints"><summary>The print files</summary><p>The flat artwork Printful prints and sews into the shoe.</p><div class="print-row">{tiles}</div></details>'
    return f"""
<article class="design" id="{_esc(design["slug"])}">
  <header>
    <span class="index">{number:02d}</span>
    <div>
      <h2>{_esc(design["name"])}</h2>
      <p class="meta"><span class="status {"done" if design["finished"] else "open"}">{status}</span>{_esc(design["shoe"].capitalize()) if design["shoe"] else ""}</p>
    </div>
  </header>
  {_brand_chip(design["brand"])}
  {f'<p class="tagline">{_esc(design["tagline"])}</p>' if design["tagline"] != design["prompt"] else ""}
  {f'<div class="prompt"><b>The basic prompt</b><p>{_esc(design["prompt"])}</p></div>' if design["prompt"] else ""}
  {f'<details class="starter"><summary>If you started from scratch</summary><p class="why">A prompt that would give the same shoe in one go: the shoe and who it is for, the look, each picture and where it goes, the exact words, and what to leave out.</p><blockquote>{_esc(design["starter_prompt"])}</blockquote></details>' if design["starter_prompt"] else ""}
  <div class="pair">
    {before}
    <figure class="shoe">
      <div class="frame" data-zoom><img class="hero" src="{hero}" alt="{_esc(design["name"])}, {_esc(views[0]["label"].lower())} view"></div>
      <figcaption><b>The shoe</b>Printful's photo of the design on the real shoe. <span class="view-name">{_esc(views[0]["label"])}</span> view.</figcaption>
      <div class="thumbs">{thumbs}</div>
    </figure>
  </div>
  <dl class="facts">{numbers}</dl>
  {f'<p class="dates">{_esc(dates)}</p>' if dates else ""}
  {prints}
</article>"""


def _print_label(name: str) -> str:
    side = "Left" if "_FINAL_L" in name else "Right"
    part = re.search(r"_FINAL_[LR]-([a-z-]+)\.png$", name)
    return f"{side} shoe · {part.group(1) if part else 'sides'}"


STYLE = """
:root { --paper:#f6f3ee; --card:#fffdfa; --ink:#1d1b18; --soft:#6b665e; --line:#e4dfd6; --accent:#b4552d; --good:#2f6b4f; }
@media (prefers-color-scheme: dark) { :root { --paper:#151412; --card:#1d1b18; --ink:#f1ede6; --soft:#a8a196; --line:#34312c; --accent:#e08a5f; --good:#7fc7a2; } }
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body { margin:0; background:var(--paper); color:var(--ink); font:16px/1.55 "Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif; -webkit-font-smoothing:antialiased; }
.wrap { max-width:1120px; margin:0 auto; padding:0 24px; }
.top { padding:72px 0 40px; border-bottom:1px solid var(--line); }
.brand { letter-spacing:.22em; text-transform:uppercase; font-size:12px; color:var(--accent); font-weight:600; }
h1 { font:400 clamp(38px,6vw,68px)/1.04 "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif; margin:14px 0 16px; letter-spacing:-.01em; text-wrap:balance; }
.lede { max-width:60ch; color:var(--soft); font-size:18px; margin:0; }
.totals { display:flex; gap:36px; flex-wrap:wrap; margin:32px 0 0; padding:0; }
.totals div { min-width:90px; }
.totals dt { font:400 34px/1 "Iowan Old Style", Palatino, Georgia, serif; font-variant-numeric:tabular-nums; }
.totals dd { margin:6px 0 0; color:var(--soft); font-size:13px; }
nav { padding:20px 0 8px; }
.navgroup { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin:0 0 12px; }
nav a.navhead { border:0; background:none; padding:7px 4px 7px 0; min-width:132px; font-size:11px; font-weight:600; letter-spacing:.14em; text-transform:uppercase; color:var(--soft); }
.grouphead { display:flex; align-items:baseline; gap:14px; flex-wrap:wrap; margin:52px 0 0; padding:0 0 12px; border-bottom:1px solid var(--line); scroll-margin-top:16px; }
.grouphead span, .grouphead a { font-size:13px; color:var(--soft); }
.grouphead a { color:var(--accent); text-decoration:none; margin-left:auto; }
.grouphead a:hover { text-decoration:underline; }
nav a { color:var(--ink); text-decoration:none; font-size:14px; padding:7px 14px; border:1px solid var(--line); border-radius:999px; background:var(--card); }
nav a:hover { border-color:var(--accent); color:var(--accent); }
.design { background:var(--card); border:1px solid var(--line); border-radius:20px; padding:36px; margin:28px 0; box-shadow:0 1px 2px rgba(0,0,0,.03), 0 12px 32px -18px rgba(0,0,0,.18); scroll-margin-top:16px; }
.design header { display:flex; gap:18px; align-items:baseline; }
.index { font:400 15px/1 "Iowan Old Style", Palatino, Georgia, serif; color:var(--accent); font-variant-numeric:tabular-nums; }
h2 { font:400 clamp(28px,3.6vw,40px)/1.1 "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif; margin:0; letter-spacing:-.005em; text-wrap:balance; }
.meta { margin:8px 0 0; color:var(--soft); font-size:14px; display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
.status { font-size:12px; font-weight:600; letter-spacing:.04em; padding:3px 10px; border-radius:999px; border:1px solid currentColor; }
.status.done { color:var(--good); } .status.open { color:var(--accent); }
.brandchip { display:inline-flex; align-items:center; gap:12px; margin:14px 0 0; padding:8px 14px; border:1px solid var(--line); border-radius:999px; text-decoration:none; color:var(--ink); font-size:14px; }
.brandchip img { height:28px; width:auto; border-radius:4px; }
.brandchip b { display:block; line-height:1.2; }
.brand-line { display:block; color:var(--soft); font-size:12px; }
.swatches { display:inline-flex; gap:4px; }
.swatches i { width:14px; height:14px; border-radius:50%; border:1px solid var(--line); display:inline-block; }
.brands { padding:28px 0 12px; }
.brands .lede { font-size:16px; margin:8px 0 22px; }
.brandgrid { --cols:var(--across,4); --gap:18px; display:flex; flex-wrap:wrap; justify-content:center; gap:var(--gap); }
.brandcard { flex:0 0 calc((100% - (var(--cols) - 1) * var(--gap)) / var(--cols)); min-width:0; display:flex; flex-direction:column; background:var(--card); border:1px solid var(--line); border-radius:16px; overflow:hidden; box-shadow:0 1px 2px rgba(0,0,0,.03), 0 10px 26px -18px rgba(0,0,0,.2); scroll-margin-top:16px; }
.stage { height:148px; padding:18px 22px; display:grid; place-items:center; background:color-mix(in srgb, var(--tint,#8a8174) 11%, #fff); }
.stage img { max-width:100%; max-height:112px; width:auto; height:auto; display:block; }
.stage img.tile { border-radius:12px; box-shadow:0 4px 14px -6px rgba(0,0,0,.35); }
.monogram { font:400 54px/1 "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif; letter-spacing:.04em; color:#6b665e; }
.strip { display:flex; height:6px; background:var(--line); }
.strip i { flex:1; }
.about { flex:1; display:flex; flex-direction:column; padding:18px 20px 20px; }
.brandcard h3 { margin:0; font:400 22px/1.2 "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif; }
.brandcard p { margin:4px 0 0; color:var(--soft); font-size:14px; font-style:italic; text-wrap:balance; }
.tilepick { align-self:flex-start; margin:14px 0 0; padding:7px 14px; border:1px solid var(--line); border-radius:999px; background:var(--paper); color:var(--accent); font:600 13px/1.2 inherit; font-family:inherit; cursor:zoom-in; }
.tilepick:hover, .tilepick:focus-visible { border-color:var(--accent); outline:none; }
.tilenote { display:block; margin-top:6px; color:var(--soft); font-size:12px; }
.booklink { align-self:flex-start; margin:14px 0 0; color:var(--accent); font-size:13px; font-weight:600; text-decoration:none; }
.booklink:hover { text-decoration:underline; }
.book { margin:18px 0 0; background:var(--card); border:1px solid var(--line); border-radius:16px; scroll-margin-top:16px; }
.book summary { cursor:pointer; padding:16px 22px; display:flex; gap:6px 16px; align-items:baseline; flex-wrap:wrap; }
.book summary b { font:400 20px/1.2 "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif; }
.book summary span { color:var(--soft); font-size:13px; }
.book summary span:last-child { margin-left:auto; }
.bookbody { padding:4px 22px 24px; border-top:1px solid var(--line); max-width:86ch; }
.bookbody h4 { margin:26px 0 8px; font-size:12px; font-weight:600; letter-spacing:.14em; text-transform:uppercase; color:var(--accent); }
.bookbody h5 { margin:16px 0 6px; font-size:14px; }
.bookbody p, .bookbody li { font-size:15px; overflow-wrap:anywhere; }
.bookbody p { margin:10px 0; }
.bookbody ul { margin:8px 0; padding-left:20px; }
.bookbody li { margin:5px 0; }
.bookbody code { font:13px/1.4 Consolas, "SF Mono", Menlo, monospace; background:var(--paper); border:1px solid var(--line); border-radius:5px; padding:1px 5px; }
.bookbody pre { overflow-x:auto; font-size:13px; background:var(--paper); border:1px solid var(--line); border-radius:8px; padding:12px; }
.bookbody table { border-collapse:collapse; margin:10px 0; font-size:14px; display:block; overflow-x:auto; }
.bookbody th, .bookbody td { text-align:left; padding:6px 16px 6px 0; border-bottom:1px solid var(--line); }
.bookbody th { font-size:11px; letter-spacing:.12em; text-transform:uppercase; color:var(--soft); font-weight:600; }
.chip { display:inline-block; width:14px; height:14px; border-radius:4px; border:1px solid var(--line); vertical-align:-2px; margin-right:6px; }
.bookpics { display:grid; grid-template-columns:repeat(auto-fill, minmax(150px,1fr)); gap:12px; margin:12px 0 4px; }
.bookpics figure { margin:0; cursor:zoom-in; }
.bookpics img { width:100%; aspect-ratio:1/1; object-fit:contain; background:#fff; border:1px solid var(--line); border-radius:10px; display:block; }
.bookpics figcaption, .bookmore { color:var(--soft); font-size:12px; margin-top:4px; overflow-wrap:anywhere; }
.brandshoes { margin-top:auto; padding-top:16px; }
.brandshoes b { display:block; font-size:11px; font-weight:600; letter-spacing:.14em; text-transform:uppercase; color:var(--soft); margin-bottom:8px; }
.brandshoes div { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
.brandshoes a { width:46px; height:46px; border:1px solid var(--line); border-radius:10px; background:#fff; overflow:hidden; transition:border-color .15s, transform .15s; }
.brandshoes a:hover, .brandshoes a:focus-visible { border-color:var(--accent); transform:translateY(-2px); outline:none; }
.brandshoes img { width:100%; height:100%; object-fit:contain; display:block; }
.brandshoes .more { font-size:13px; color:var(--soft); }
@media (max-width: 900px) { .brandgrid { --cols:2; } }
@media (max-width: 560px) { .brandgrid { --cols:1; } }
.tagline { max-width:70ch; margin:18px 0 26px; color:var(--soft); font-size:17px; }
.prompt { max-width:70ch; margin:18px 0 26px; padding:14px 18px; border-left:3px solid var(--accent); background:var(--paper); border-radius:0 10px 10px 0; }
.prompt b { display:block; font-size:12px; letter-spacing:.1em; text-transform:uppercase; color:var(--accent); margin-bottom:4px; }
.prompt p { margin:0; font-size:17px; }
.starter { max-width:70ch; margin:0 0 26px; }
.starter summary { cursor:pointer; color:var(--accent); font-weight:600; font-size:14px; }
.starter .why { color:var(--soft); font-size:14px; margin:8px 0; }
.starter blockquote { margin:0; padding:14px 18px; border:1px solid var(--line); border-radius:10px; background:var(--paper); font-size:15px; }
.pair { display:grid; grid-template-columns:minmax(0,5fr) minmax(0,7fr); gap:28px; align-items:start; }
figure { margin:0; }
.frame { background:#fff; border:1px solid var(--line); border-radius:14px; overflow:hidden; aspect-ratio:1/1; display:grid; place-items:center; cursor:zoom-in; }
.concept .frame { aspect-ratio:4/3; }
.concept.empty .frame { cursor:default; background:repeating-linear-gradient(135deg, transparent 0 10px, var(--line) 10px 11px); }
.frame img { width:100%; height:100%; object-fit:contain; display:block; }
figcaption { margin-top:10px; font-size:13px; color:var(--soft); }
figcaption b { display:block; color:var(--ink); font-size:12px; letter-spacing:.14em; text-transform:uppercase; margin-bottom:2px; }
.thumbs { display:flex; gap:10px; margin-top:14px; flex-wrap:wrap; }
.thumb { width:84px; padding:0; border:1px solid var(--line); border-radius:10px; background:#fff; cursor:pointer; overflow:hidden; font:inherit; color:#555; }
.thumb img { width:100%; aspect-ratio:1/1; object-fit:contain; display:block; }
.thumb span { display:block; font-size:11px; padding:3px 0 5px; }
.thumb.on { border-color:var(--accent); box-shadow:0 0 0 2px color-mix(in srgb, var(--accent) 30%, transparent); color:#111; }
.thumb:focus-visible, nav a:focus-visible, summary:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.facts { display:flex; gap:40px; flex-wrap:wrap; margin:30px 0 0; padding:22px 0 0; border-top:1px solid var(--line); }
.facts dt { font:400 30px/1 "Iowan Old Style", Palatino, Georgia, serif; font-variant-numeric:tabular-nums; }
.facts dd { margin:6px 0 0; color:var(--soft); font-size:13px; }
.dates { margin:16px 0 0; color:var(--soft); font-size:13px; }
.prints { margin-top:22px; border-top:1px solid var(--line); padding-top:16px; }
.prints summary { cursor:pointer; font-size:14px; font-weight:600; }
.prints p { color:var(--soft); font-size:13px; margin:8px 0 14px; }
.print-row { display:grid; grid-template-columns:repeat(auto-fill, minmax(150px,1fr)); gap:14px; }
.print-row figure { cursor:zoom-in; }
.print-row img { width:100%; aspect-ratio:1/1; object-fit:contain; background:#fff; border:1px solid var(--line); border-radius:10px; display:block; }
footer { color:var(--soft); font-size:13px; padding:28px 0 64px; }
#zoom { position:fixed; inset:0; background:rgba(15,14,12,.88); display:none; place-items:center; padding:24px; cursor:zoom-out; z-index:10; }
#zoom.on { display:grid; }
#zoom img { max-width:100%; max-height:100%; border-radius:12px; background:#fff; }
@media (max-width: 760px) { .pair { grid-template-columns:1fr; } .design { padding:22px; border-radius:16px; } .top { padding:44px 0 28px; } .facts, .totals { gap:26px; } }
@media print { body { background:#fff; } nav, #zoom { display:none !important; } .design { box-shadow:none; break-inside:avoid; } .prints[open] { break-inside:avoid; } }
"""

SCRIPT = """
document.querySelectorAll('.design').forEach((card) => {
  const hero = card.querySelector('.hero');
  const name = card.querySelector('.view-name');
  card.querySelectorAll('.thumb').forEach((button) => button.addEventListener('click', () => {
    card.querySelectorAll('.thumb').forEach((other) => other.classList.toggle('on', other === button));
    hero.src = button.dataset.full;
    name.textContent = button.dataset.label;
  }));
});
const zoom = document.getElementById('zoom');
document.querySelectorAll('[data-zoom]').forEach((frame) => frame.addEventListener('click', () => {
  const image = frame.querySelector('img');
  if (!image) return;
  zoom.querySelector('img').src = image.src;
  zoom.classList.add('on');
}));
zoom.addEventListener('click', () => zoom.classList.remove('on'));
function openBook() {
  const target = location.hash ? document.getElementById(location.hash.slice(1)) : null;
  if (target && target.tagName === 'DETAILS') { target.open = true; target.scrollIntoView(); }
}
window.addEventListener('hashchange', openBook);
openBook();
document.addEventListener('keydown', (event) => { if (event.key === 'Escape') zoom.classList.remove('on'); });
"""


NO_BRAND = "no-brand"
NO_BRAND_NAME = "One of a kind"


def _groups(designs: list[dict]) -> list[tuple[str, str, list[dict]]]:
    """The designs grouped by brand, in the order given: (brand slug, heading, designs). Shoes with no brand come last."""
    groups: dict[str, list[dict]] = {}
    for item in designs:
        groups.setdefault(item["brand"]["slug"] if item["brand"] else "", []).append(item)
    loose = groups.pop("", [])
    found = [(slug, items[0]["brand"]["name"], items) for slug, items in groups.items()]
    return found + ([("", NO_BRAND_NAME, loose)] if loose else [])


def page(designs: list[dict], title: str) -> str:
    finished = sum(1 for item in designs if item["finished"])
    rounds = sum(item["rounds"] for item in designs)
    previews = sum(item["previews"] for item in designs)
    totals = [
        (len(designs), "design" + ("" if len(designs) == 1 else "s")),
        (finished, "finished"),
        (rounds, "design rounds"),
        (previews, "Printful previews"),
    ]
    # The shoes are grouped by brand: each brand's shoes together under its name, then the shoes with no brand.
    links, cards, number = "", "", 0
    for slug, name, items in _groups(designs):
        count = f'{len(items)} design{"" if len(items) == 1 else "s"}'
        about = f'<a href="#brand-{_esc(slug)}">About the brand</a>' if slug else ""
        links += (f'<div class="navgroup"><a class="navhead" href="#shoes-{_esc(slug or NO_BRAND)}">{_esc(name)}</a>'
                  + "".join(f'<a href="#{_esc(item["slug"])}">{_esc(item["name"])}</a>' for item in items) + "</div>")
        cards += (f'<div class="grouphead" id="shoes-{_esc(slug or NO_BRAND)}"><h2>{_esc(name)}</h2>'
                  f'<span>{count}</span>{about}</div>')
        if slug:
            cards += brand_book(items[0]["brand"])
        for item in items:
            number += 1
            cards += _card(item, number)
    made = time.strftime("%d %B %Y").lstrip("0")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(title)}</title>
<style>{STYLE}</style>
</head>
<body>
<div class="wrap">
  <section class="top">
    <div class="brand">StepWeave</div>
    <h1>{_esc(title)}</h1>
    <p class="lede">One-of-a-kind canvas shoes, each designed from a customer's own idea. Every design below shows the picture it started from beside Printful's photo of the finished shoe.</p>
    <dl class="totals">{"".join(f"<div><dt>{value}</dt><dd>{_esc(label)}</dd></div>" for value, label in totals)}</dl>
  </section>
  <nav aria-label="Designs">{links}</nav>
  {_brands_section(designs)}
  {cards}
  <footer>Made on {made}. Shoe photos are Printful mockups of the print files, not photographs of a sewn sample.</footer>
</div>
<div id="zoom" role="dialog" aria-label="Larger picture"><img alt=""></div>
<script>{SCRIPT}</script>
</body>
</html>
"""


def build(root: Path, slugs: list[str] | None, finished_only: bool, title: str, out: Path) -> tuple[Path, list[dict], list[str]]:
    parent = root / "designs"
    found = sorted(path.name for path in parent.iterdir() if path.is_dir()) if parent.is_dir() else []
    if slugs:
        missing = [slug for slug in slugs if slug not in found]
        if missing:
            raise SystemExit(f"No design named {', '.join(missing)}.")
        found = slugs
    designs, skipped = [], []
    for slug in found:
        design = gather(root, slug)
        if design is None or (finished_only and not design["finished"]):
            skipped.append(slug)
            continue
        designs.append(design)
    if not designs:
        raise SystemExit("No design has a brief and a saved Printful photo yet, so there is nothing to show.")
    # Grouped by brand, the brands by name and the shoes with no brand last. Inside a group: finished designs
    # first, then the newest photo first.
    designs.sort(key=lambda item: (item["brand"] is None, (item["brand"] or {}).get("name", "").lower(),
                                   not item["finished"], -item["modified"]))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page(designs, title), encoding="utf-8")
    return out, designs, skipped


COLLECTION_FIELDS = ("name", "tagline", "starter_prompt")


def entry_gaps(root: Path, slug: str) -> list[str]:
    """What the design's showcase.json still needs before it can be finished: nothing for a hidden design."""
    path = root / "designs" / slug / "showcase.json"
    settings = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if settings.get("hide"):
        return []
    return [field for field in COLLECTION_FIELDS if not str(settings.get(field) or "").strip()]


def update(root: Path, slug: str) -> dict:
    """Rebuild the whole collection page, and say whether this design is on it. Every finish calls this."""
    path, designs, _ = build(root, None, False, "The design collection", root / "showcase" / "stepweave-designs.html")
    mine = next((item for item in designs if item["slug"] == slug), None)
    return {"file": str(path), "shown": mine is not None,
            "missing_starter_prompt": bool(mine and not mine["starter_prompt"])}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--slug", action="append", help="Show only this design. Repeatable.")
    parser.add_argument("--finished-only", action="store_true", help="Leave out designs with no final print files.")
    parser.add_argument("--title", default="The design collection")
    parser.add_argument("--out", default="", help="Where to write the page. Default: showcase/stepweave-designs.html at the repo root.")
    args = parser.parse_args(argv)
    root = repo_root()
    out = Path(args.out) if args.out else root / "showcase" / "stepweave-designs.html"
    path, designs, skipped = build(root, args.slug, args.finished_only, args.title, out)
    missing = [item["slug"] for item in designs if not item["starter_prompt"]]
    print(json.dumps({
        "file": str(path),
        "megabytes": round(path.stat().st_size / 1e6, 1),
        "shown": [item["slug"] for item in designs],
        "left_out": skipped,
        "missing_starter_prompt": missing,
    }, indent=2))
    if missing:
        print(f"WARNING: no 'If you started from scratch' prompt for {', '.join(missing)}. "
              "Write one into each design's showcase.json as \"starter_prompt\" and run again.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
