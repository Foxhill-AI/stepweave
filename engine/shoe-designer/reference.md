# Printful calls

Two cuts each of the slip-on, the low-top, and the high-top. Read the product id from `designs/<slug>/02-template/catalog.json`. Do not send one cut's print file to the other product.

| Cut | Product | Right guide | Left guide | Inside label |
| --- | --- | --- | --- | --- |
| Men's | `574` | template `558003`, `templates/shoe-right-template.png` | template `557948`, `templates/shoe-left-template.png` | template `558004` |
| Women's | `575` | template `558060`, `templates/womens/shoe-right-template.png` | template `558008`, `templates/womens/shoe-left-template.png` | template `558061` |

Low-top lace-ups have two print files per shoe. Guides are in `templates/low-top/mens/` and `templates/low-top/womens/`.

| Cut | Product | Right quarters | Left quarters | Right vamp and tongue | Left vamp and tongue | Inside label |
| --- | --- | --- | --- | --- | --- | --- |
| Men's | `578` | template `558164` | template `558163` | template `558166` | template `558165` | template `558062` |
| Women's | `579` | template `558264` | template `558263` | template `558266` | template `558265` | template `558172` |

Products 578 and 579 list print file `260` at 2250 × 2250 px and 150 DPI for all four shoe files, and branding print file `263` at 1050 × 600 px. Their placement keys are `shoe_quarters_left`, `shoe_quarters_right`, `shoe_tongue_left`, `shoe_tongue_right`, and `label_inside`. A low-top's `urls.json` needs `right_quarter`, `left_quarter`, `right_tongue`, and `left_tongue`.

High-top lace-ups also have two print files per shoe. Guides are in `templates/high-top/mens/` and `templates/high-top/womens/`.

| Cut | Product | Right quarters | Left quarters | Right tongue | Left tongue | Inside label |
| --- | --- | --- | --- | --- | --- | --- |
| Men's | `513` | template `201440` | template `201439` | template `201441` | template `201442` | template `201443` |
| Women's | `525` | template `201538` | template `201536` | template `201539` | template `201537` | template `201535` |

Products 513 and 525 use the same print file and placement keys as the low-top. Their quarters template is 3000 units with a 2266-unit print area, 370 in from the left and top: `GET /mockup-generator/templates/{id}` returns that as `print_area_width`, `print_area_left`, and `print_area_top`. `profiles.py` records it as `crop`, and the scripts cut the guide to it.

White variants list a second template id for the same image. Use the guides above. Do not download a second outline.

Token header: `Authorization: Bearer <PRINTFUL_API_TOKEN>`.

Account-level tokens also send `X-PF-Store-Id: <PRINTFUL_STORE_ID>`.

## Catalog

`catalog.py --slug <slug> --style slip-on --cut mens|womens` reads the chosen product. `--style` and `--cut` are both required. `scripts/profiles.py` lists the shoes that are built.

- `GET /v2/catalog-products/{id}?selling_region_name=worldwide` for placement keys and technique
- `GET /v2/catalog-products/{id}/catalog-variants?selling_region_name=worldwide` for the preview variant
- `GET /mockup-generator/printfiles/{id}` for print-file pixel width, height, and dpi
- `GET /v2/catalog-products/{id}/mockup-styles?default_mockup_styles=true` for up to four style ids

`{id}` is `574` or `575`. Both list print file `292` at 2325 × 2325 px and 150 DPI, and branding print file `263` at 1050 × 600 px and 150 DPI. The preview variant is size 9 of that cut when Printful lists it.

Placement keys are mapped from their key and title:

| Role | Match |
| --- | --- |
| `left_quarter` / `right_quarter` | left or right, and quarter or shoe, without tongue |
| `left_tongue` / `right_tongue` | left or right, and tongue, without a brand or label word |
| `branding` | brand, label, insole, or box |

`shoe_left` maps to `left_quarter`. If the left or right shoe is missing, or two keys claim one role, the script stops and prints the raw keys. Do not guess a second mapping.

`catalog.py` writes `designs/<slug>/02-template/catalog.json`, `specs.md`, and `template-record.json`. It copies the two guides and writes a marked copy of each. The guides do not label the outside half. A missing pixel size stops the script. It does not fill one in.

Branding may be absent. Tongue roles are written only when Printful lists them. Products 574 and 575 list `shoe_left`, `shoe_right`, and `label_inside`, and no tongue placements. Do not invent a tongue file or a pixel size.

## Templates

`GET /mockup-generator/templates/{id}` returns the flat upper guides for that product. Each shoe file is cut into a `FRONT` vamp and a `BACK` piece that includes both sides and the heel. Draw the shared scene inside the guides for that product. Do not send a 3D model. Do not use the men's guides for a women's design.

## Upload and mockup

`urls.json` maps each shoe role to an `https://` URL:

```json
{
  "right_quarter": "https://example.com/right-shoe.png",
  "left_quarter": "https://example.com/left-shoe.png"
}
```

Add `branding` only when the customer asked for a name or logo.

`mockup.py --slug <slug> --iteration it001 --urls <path>` reads `designs/<slug>/02-template/catalog.json`. It does not read `manifest.json`. It requires an `https://` URL for `right_quarter` and `left_quarter`. A `branding` URL is sent only when the urls file includes it. A local path stops the script.

1. `POST /v2/files` with `{ "role": "printfile", "url", "filename" }` for each URL
2. `POST /v2/mockup-tasks` with `source: catalog`, the style ids, the product id from `catalog.json` (`574` or `575`), the preview variant, and one full-bleed file layer per placement
3. Waits 10 seconds, then polls `GET /v2/mockup-tasks?id=<task id>` until `completed`
4. Downloads the mockup images into `designs/<slug>/03-iterations/<iteration>/mockups/`, because Printful's URLs expire

The layer position is omitted because the PNG is already the print-file pixel size. If Printful rejects the task for a missing position, set `position.width` and `position.height` from that placement's `width_in` and `height_in` in `catalog.json`, with `left` and `top` at 0. Position values for that retry are inches. Do not invent a pixel size.

## Session

`reset_session.py --slug <slug>` deletes `designs/<slug>/`. `.env` and `designs/` are gitignored. Earlier pictures are in `image-archive/` at the repo root.
