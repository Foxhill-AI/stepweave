"""Map Printful placement names onto the slip-on roles. Men's and women's use the same role names."""

from __future__ import annotations

ROLES = (
    "left_quarter",
    "right_quarter",
    "left_tongue",
    "right_tongue",
    "branding",
)

SHOE_ROLES = (
    "left_quarter",
    "right_quarter",
    "left_tongue",
    "right_tongue",
)


def _words(value: str) -> str:
    return value.lower().replace("_", " ").replace("-", " ")


def _has_word(text: str, word: str) -> bool:
    return word in text.split()


def role_for(key: str, title: str = "") -> str | None:
    """Return the slip-on role for one Printful placement, or None."""
    text = _words(f"{key} {title}")
    if any(skip in text.split() for skip in ("preview", "mockup", "default")):
        return None
    has_left = _has_word(text, "left")
    has_right = _has_word(text, "right")
    has_tongue = "tongue" in text
    has_quarter = "quarter" in text or (_has_word(text, "shoe") and not has_tongue)
    has_brand = any(word in text for word in ("brand", "label", "insole", "box"))
    if has_brand:
        return "branding"
    if has_tongue and has_left:
        return "left_tongue"
    if has_tongue and has_right:
        return "right_tongue"
    if has_quarter and has_left:
        return "left_quarter"
    if has_quarter and has_right:
        return "right_quarter"
    return None


def map_placements(items: list[dict]) -> dict:
    """Map placement records onto roles.

    Each item needs `key` and may include `title`. Two keys claiming the
    same role are a conflict. Missing tongue roles are reported, not invented.
    """
    roles: dict[str, dict | None] = {role: None for role in ROLES}
    conflicts: list[dict] = []
    unmapped: list[dict] = []
    for item in items:
        key = str(item["key"])
        title = str(item.get("title") or "")
        role = role_for(key, title)
        if role is None:
            unmapped.append({"key": key, "title": title})
            continue
        if roles[role] is not None:
            conflicts.append(
                {
                    "role": role,
                    "keys": [roles[role]["key"], key],
                }
            )
            continue
        roles[role] = {"key": key, "title": title}
    missing = [role for role in SHOE_ROLES if roles[role] is None]
    return {
        "roles": roles,
        "missing": missing,
        "conflicts": conflicts,
        "unmapped": unmapped,
    }
