"""Shoe profiles: everything that differs between one Printful shoe and another.

A profile is chosen once, by style and cut, when catalog.py records a design.
After that every script reads the product id from the design's catalog.json
and looks its profile up here. No script assumes a shoe when that is missing.

Printful ids were read from the catalog API on 2026-11-10.
"""

from __future__ import annotations

STYLES = ("slip-on", "low-top", "high-top")
CUTS = ("mens", "womens")

# Every shoe Printful lists for the three styles. A shoe is designed only once
# it also has a profile in PROFILES below.
PRODUCT_IDS = {
    ("slip-on", "mens"): 574,
    ("slip-on", "womens"): 575,
    ("low-top", "mens"): 578,
    ("low-top", "womens"): 579,
    ("high-top", "mens"): 513,
    ("high-top", "womens"): 525,
}

_SLIP_ON = {
    "style": "slip-on",
    "preview_size": "9",
    # Roles the mockup request needs, one print file each.
    "shoe_roles": ("right_quarter", "left_quarter"),
    # The pieces inside one shoe's print file, top to bottom on the guide.
    "pieces": ("toe", "back"),
    # Lettering follows the sole edge of this piece.
    "lettering_piece": "back",
    # The guide does not say which back half is the outside of the foot.
    "outside_labeled_on_guide": False,
    # How the dotted safe line is read off the guide.
    "safe_line": "dark-lines",
    # Printful's "Placement on product" drawing (two pairs of shoes) in the guide's lower left corner:
    # left, top, right, bottom as shares of the guide. The board leaves it out, so only the board's
    # own Right shoe and Left shoe buttons say which shoe is open. Found 2026-11-16 on product 575.
    "legend_box": (0.0, 0.84, 0.25, 1.0),
    # Keep only a thin band around the piece outline, so the drawing's shoe tips are not kept with it.
    "legend_keep": 0.003,
    # Where a logo may go. `turn` is how it starts, so it reads from the front of the shoe.
    "logo_spots": {
        "toe": {
            "name": "logo-front", "part": "upper", "piece": "toe", "turn": 180,
            "label": "Front of the shoe", "hint": "Toe panel, inside the safe line",
            "where": "the toe panel's safe area", "short": "the toe panel",
        },
        "outside": {
            "name": "logo-outside", "part": "upper", "piece": "back", "turn": 0, "half": "outside",
            "label": "Outside of the shoe", "hint": "Outside half of the back panel",
            "where": "the safe area of the outside half", "short": "the outside half",
        },
    },
}

# A lace-up has two print files per shoe: the quarters, and the tongue file.
_LACE_UP = {
    "preview_size": "9",
    "shoe_roles": ("right_quarter", "left_quarter", "right_tongue", "left_tongue"),
    # The quarters file is the main part: lettering and the critique loop work on it.
    "pieces": ("outside", "inside"),
    "lettering_piece": "outside",
    # The guide prints OUTSIDE and INSIDE beside the two quarter pieces.
    "outside_labeled_on_guide": True,
    # Lines are drawn across the pieces, so only the black dotted line bounds the safe area.
    "safe_line": "black-dots",
    # The tongue piece has no dotted line. This margin is StepWeave's, not Printful's.
    "safe_inset_mm": {"tongue": 8},
    # The lace-up print file is 2250 px at 150 dpi: 15 inches.
    "print_side_mm": 381.0,
    # The logo goes on the tongue unless the customer removes it.
    "default_logo": "tongue",
    # Printful's "Placement on product" drawing, in the guide's lower left corner: left, top,
    # right, bottom as shares of the print area. The board leaves it out. Its Right shoe and
    # Left shoe buttons say which shoe is open.
    "legend_box": (0.0, 0.78, 0.27, 1.0),
}

_OUTSIDE_SPOT = {
    "name": "logo-outside", "part": "quarters", "piece": "outside", "turn": 0,
    "label": "Outside of the shoe", "hint": "Outside quarter, inside the safe line",
    "where": "the outside quarter's safe area", "short": "the outside quarter",
}

_INSIDE_SPOT = {
    "name": "logo-inside", "part": "quarters", "piece": "inside", "turn": 0,
    "label": "Inside of the shoe", "hint": "Inside quarter, inside the safe line, clear of the vent eyelets",
    "where": "the inside quarter's safe area", "short": "the inside quarter",
}

_LOW_TOP = {
    "style": "low-top",
    "tongue_title": "vamp and tongue",
    "tongue_pieces": ("vamp", "tongue"),
    "logo_spots": {
        # Mockups on 2026-11-10 showed the laces cover the tongue piece down to about 70% of
        # its height, and the eyelet rows cover its sides. Only the middle of the ankle end
        # shows. `band` is that window: top, bottom, left, right, as shares of the piece.
        # Print "up" points at the toe.
        "tongue": {
            "name": "logo-tongue", "part": "tongue", "piece": "tongue", "turn": 180,
            "band": (0.7, 1.0, 0.25, 0.75),
            "label": "Tongue", "hint": "Ankle end of the tongue, below the laces",
            "where": "the part of the tongue that shows below the laces", "short": "the tongue",
        },
        "vamp": {
            "name": "logo-front", "part": "tongue", "piece": "vamp", "turn": 180,
            "label": "Front of the shoe", "hint": "Vamp, inside the safe line",
            "where": "the vamp's safe area", "short": "the vamp",
        },
        "outside": _OUTSIDE_SPOT,
        "inside": _INSIDE_SPOT,
    },
}

_HIGH_TOP = {
    "style": "high-top",
    "tongue_title": "tongue",
    "tongue_pieces": ("tongue",),
    # Printful describes the quarters guide as a 3000-unit template whose print area is
    # 2266 units, 370 in from the left and the top. The tongue guide is the print square.
    "quarters_crop": (370, 370, 2266),
    # Laces are drawn over the tongue on its guide. They are wider than a stitch line.
    "tongue_close_lines": 14 / 1000,
    # Laces and eyelets also nick the tongue's side edges on the guide.
    "tongue_close_notches": 24 / 1000,
    "logo_spots": {
        # Mockups on 2026-11-10 showed print "up" points at the ankle, so the tongue reads
        # from the front as it is. The laces cover it below about 12% of its height, and the
        # collar covers its sides. `band` is the window that shows above the laces.
        "tongue": {
            "name": "logo-tongue", "part": "tongue", "piece": "tongue", "turn": 0,
            "band": (0.02, 0.14, 0.40, 0.60),
            "label": "Tongue", "hint": "Top of the tongue, above the laces",
            "where": "the part of the tongue that shows above the laces", "short": "the tongue",
        },
        "outside": _OUTSIDE_SPOT,
        "inside": _INSIDE_SPOT,
    },
}


def _lace_up(style: dict, cut: str, title: str, ids: dict) -> dict:
    folder = f"templates/{style['style']}/{cut}"
    quarters = {
        "R": {"file": "quarters-right-template.png", "template_id": ids["quarters_R"], "role": "right_quarter"},
        "L": {"file": "quarters-left-template.png", "template_id": ids["quarters_L"], "role": "left_quarter"},
    }
    quarters_part = {
        "title": "quarters",
        "pieces": ("outside", "inside"),
        "lettering_piece": "outside",
        # Mockups on 2026-11-10 showed the sole covers the quarter's cut edge.
        # Lettering runs along the bottom of the safe area, which is parallel to the sole.
        "lettering_edge": "safe",
        "guides": quarters,
    }
    tongue_part = {
        "title": style["tongue_title"],
        "pieces": style["tongue_pieces"],
        "lettering_piece": None,
        "guides": {
            "R": {"file": "tongue-right-template.png", "template_id": ids["tongue_R"], "role": "right_tongue"},
            "L": {"file": "tongue-left-template.png", "template_id": ids["tongue_L"], "role": "left_tongue"},
        },
    }
    if style.get("quarters_crop"):
        quarters_part["crop"] = style["quarters_crop"]
    if style.get("tongue_close_lines"):
        tongue_part["close_lines"] = style["tongue_close_lines"]
    if style.get("tongue_close_notches"):
        tongue_part["close_notches"] = style["tongue_close_notches"]
    return {
        **_LACE_UP,
        "style": style["style"],
        "logo_spots": style["logo_spots"],
        "cut": cut,
        "title": title,
        "guides_dir": folder,
        "guides": quarters,
        "parts": {"quarters": quarters_part, "tongue": tongue_part},
    }


def _low_top(cut: str, title: str, ids: dict) -> dict:
    return _lace_up(_LOW_TOP, cut, title, ids)


PROFILES = {
    574: {
        **_SLIP_ON,
        "cut": "mens",
        "title": "men's slip-on canvas",
        "guides_dir": "templates",
        "guides": {
            "R": {"file": "shoe-right-template.png", "template_id": 558003, "role": "right_quarter"},
            "L": {"file": "shoe-left-template.png", "template_id": 557948, "role": "left_quarter"},
        },
    },
    575: {
        **_SLIP_ON,
        "cut": "womens",
        "title": "women's slip-on canvas",
        "guides_dir": "templates/womens",
        "guides": {
            "R": {"file": "shoe-right-template.png", "template_id": 558060, "role": "right_quarter"},
            "L": {"file": "shoe-left-template.png", "template_id": 558008, "role": "left_quarter"},
        },
    },
    578: _low_top(
        "mens", "men's low-top lace-up canvas",
        {"quarters_R": 558164, "quarters_L": 558163, "tongue_R": 558166, "tongue_L": 558165},
    ),
    579: _low_top(
        "womens", "women's low-top lace-up canvas",
        {"quarters_R": 558264, "quarters_L": 558263, "tongue_R": 558266, "tongue_L": 558265},
    ),
    513: _lace_up(
        _HIGH_TOP, "mens", "men's high-top lace-up canvas",
        {"quarters_R": 201440, "quarters_L": 201439, "tongue_R": 201441, "tongue_L": 201442},
    ),
    525: _lace_up(
        _HIGH_TOP, "womens", "women's high-top lace-up canvas",
        {"quarters_R": 201538, "quarters_L": 201536, "tongue_R": 201539, "tongue_L": 201537},
    ),
}

# A slip-on has one print file per shoe. It is that shoe's only part.
for _profile in PROFILES.values():
    _profile.setdefault(
        "parts",
        {
            "upper": {
                "title": "upper",
                "pieces": _profile["pieces"],
                "lettering_piece": _profile["lettering_piece"],
                "guides": _profile["guides"],
            }
        },
    )


def main_part(product_id) -> str:
    """The part that carries the lettering and the critique loop: the first one."""
    return next(iter(profile(product_id)["parts"]))


def part(product_id, name: str | None = None) -> dict:
    """One print file of a shoe: its pieces and its guides. No name means the main part."""
    parts = profile(product_id)["parts"]
    name = name or next(iter(parts))
    if name not in parts:
        raise SystemExit(
            f"Product {product_id} has no {name} print file. It has: {', '.join(parts)}."
        )
    return parts[name]


LOGO_NAMES = frozenset({"logo-front", "logo-outside", "logo-inside", "logo-tongue"})


def logo_spots(product_id, part_name: str | None = None) -> dict:
    """The logo spots on one print file of a shoe. No name means the main file."""
    name = part_name or main_part(product_id)
    return {
        key: spot
        for key, spot in profile(product_id)["logo_spots"].items()
        if spot["part"] == name
    }


def part_names(product_id) -> list[str]:
    return list(profile(product_id)["parts"])


def built() -> str:
    """The shoes that can be designed today, for error messages."""
    names = [
        f"{style} {cut} ({product_id})"
        for (style, cut), product_id in PRODUCT_IDS.items()
        if product_id in PROFILES
    ]
    return ", ".join(names)


def profile(product_id) -> dict:
    """The profile for one Printful product. Stops when this skill does not build it."""
    try:
        return PROFILES[int(product_id)]
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit(
            f"Product {product_id} is not a shoe this skill builds. It builds: {built()}."
        ) from exc


def product_for(style: str, cut: str) -> int:
    """The Printful product for a style and cut. Stops when that shoe is not built yet."""
    product_id = PRODUCT_IDS.get((style, cut))
    if product_id is None:
        raise SystemExit(
            f"There is no {cut} {style} shoe. Styles: {', '.join(STYLES)}. Cuts: {', '.join(CUTS)}."
        )
    if product_id not in PROFILES:
        raise SystemExit(
            f"The {cut} {style} shoe (Printful product {product_id}) is not built yet. "
            f"This skill builds: {built()}."
        )
    return product_id
