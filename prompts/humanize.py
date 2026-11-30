"""Replace OFF / JSON jargon in model copy with shopper-facing words."""

from __future__ import annotations

import re

_NUTRIENT_PHRASES = (
    ("saturated-fat_100g", "saturated fat per 100g"),
    ("saturated_fat_100g", "saturated fat per 100g"),
    ("carbohydrates_100g", "carbohydrates per 100g"),
    ("proteins_100g", "protein per 100g"),
    ("fiber_100g", "fibre per 100g"),
    ("sugars_100g", "sugars per 100g"),
    ("salt_100g", "salt per 100g"),
    ("sodium_100g", "sodium per 100g"),
    ("energy-kcal_100g", "calories per 100g"),
    ("energy_100g", "energy per 100g"),
    ("fat_100g", "fat per 100g"),
)

_PHRASE_REPLACEMENTS = (
    (re.compile(r"\bproduct nutriments show\b", re.I), "Nutrition facts show"),
    (re.compile(r"\bingredients_text\b", re.I), "ingredients list"),
    (re.compile(r"\ballergens_tags\b", re.I), "allergen tags"),
    (re.compile(r"\blabels_tags\b", re.I), "product labels"),
    (re.compile(r"\bnutriments\b", re.I), "nutrition facts"),
)


def humanize_shopper_text(text: str) -> str:
    if not text or not isinstance(text, str):
        return text
    out = text
    for pattern, replacement in _PHRASE_REPLACEMENTS:
        out = pattern.sub(replacement, out)

    def _en_tag(m: re.Match) -> str:
        slug = m.group(1).replace("-", " ")
        return slug

    out = re.sub(r"\ben:([a-z0-9-]+)\b", _en_tag, out, flags=re.I)

    for key, label in _NUTRIENT_PHRASES:
        out = re.sub(rf"\b{re.escape(key)}\b", label, out, flags=re.I)

    # "sugars per 100g: 0" -> "0g sugars per 100g"
    out = re.sub(
        r"\b(sugars|fibre|fiber|protein|fat|sodium|salt|carbohydrates) per 100g:\s*([\d.]+)",
        lambda m: f"{m.group(2)}g {m.group(1)} per 100g",
        out,
        flags=re.I,
    )
    out = re.sub(r"\bfiber\b", "fibre", out, flags=re.I)
    return out