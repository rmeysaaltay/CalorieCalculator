"""Approximate gram suggestions based on an existing catalog portion."""
import re

from src.calorie_calculator import get_food_record


SIZES = {"small": ("Küçük", .75), "medium": ("Orta", 1), "large": ("Büyük", 1.5)}


def portion_suggestions(food):
    record = get_food_record(food) if food else {}
    match = re.search(r"\((\d+(?:[.,]\d+)?)\s*g\)", str(record.get("porsiyon", "")), re.IGNORECASE)
    reference = float(match[1].replace(",", ".")) if match else 0
    if not 1 <= reference <= 3000:
        return dict(zip(SIZES, (100, 150, 200)))
    return {size: max(1, round(reference * factor)) for size, (_, factor) in SIZES.items()}


def size_choices(food=None):
    suggestions = portion_suggestions(food)
    return [(f"{label} · yaklaşık {suggestions[size]} g", size) for size, (label, _) in SIZES.items()]
