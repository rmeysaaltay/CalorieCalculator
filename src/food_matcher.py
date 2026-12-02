from __future__ import annotations

import unicodedata

from src.class_names import load_class_names

try:
    from rapidfuzz import process
except ImportError:  # pragma: no cover
    process = None


def normalize_name(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(value).strip().casefold().replace("ı", "i"))
    ascii_name = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(ascii_name.replace("_", " ").replace("-", " ").split())


def match_food_name(predicted_name: str, class_names: list[str] | None = None) -> str:
    if not predicted_name or not str(predicted_name).strip():
        raise ValueError("Tanınan yemek adı boş olamaz.")

    candidate_list = class_names if class_names is not None else load_class_names()
    cleaned_predicted = normalize_name(predicted_name)

    for item in candidate_list:
        if normalize_name(item) == cleaned_predicted:
            return item

    if process is not None:
        choices = [normalize_name(item) for item in candidate_list]
        match = process.extractOne(cleaned_predicted, choices)
        if match is not None:
            best_score, best_index = match[1], match[2]
            if best_score >= 70:
                return candidate_list[best_index]

    raise ValueError(f"Yemek adı için güvenilir eşleşme bulunamadı: {predicted_name}")


def get_food_aliases() -> list[str]:
    return load_class_names()
