from __future__ import annotations

import json
import math
from json import JSONDecodeError
from pathlib import Path

from src.data_paths import FOOD_DATABASE_PATH, KCAL_DATA_PATH, PROJECT_ROOT
from src.food_matcher import normalize_name



def get_project_root() -> Path:
    return PROJECT_ROOT


def _load_kcal_data() -> dict[str, float | int | dict]:
    if not KCAL_DATA_PATH.is_file():
        raise FileNotFoundError(f"Kalori veri dosyası bulunamadı: {KCAL_DATA_PATH}")

    try:
        with KCAL_DATA_PATH.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except JSONDecodeError as exc:
        raise ValueError(f"Kalori JSON dosyası bozuk: {KCAL_DATA_PATH}") from exc
    except OSError as exc:
        raise OSError(f"Kalori veri dosyası okunamadı: {KCAL_DATA_PATH}") from exc

    if not isinstance(data, dict):
        raise ValueError("kcal_per_100g.json beklenen biçimde değil; bir sözlük olmalıdır.")
    return data


def get_kcal_value(food_name: str) -> float:
    if not food_name or not str(food_name).strip():
        raise ValueError("Yemek adı boş olamaz.")

    data = _load_kcal_data()
    normalized_name = normalize_name(food_name)
    value = next(
        (item for key, item in data.items()
         if normalize_name(key) == normalized_name),
        None,
    )
    if value is None:
        raise KeyError(f"'{food_name}' için kalori verisi bulunamadı.")

    if isinstance(value, dict):
        value = value.get("kcal_per_100g")
        if value is None:
            raise ValueError(f"'{food_name}' için 100 g kalori alanı bulunamadı.")

    try:
        kcal_value = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"'{food_name}' için geçersiz kalori değeri: {value!r}") from exc
    if not math.isfinite(kcal_value) or kcal_value < 0:
        raise ValueError(f"'{food_name}' için geçersiz kalori değeri: {value!r}")
    return kcal_value


def get_food_record(food_name: str) -> dict:
    """Yüklenen ayrıntılı veri tabanındaki porsiyon ve besin kaydını döndürür."""
    if not FOOD_DATABASE_PATH.is_file():
        return {}
    try:
        with FOOD_DATABASE_PATH.open("r", encoding="utf-8") as file:
            database = json.load(file)
    except (JSONDecodeError, OSError) as exc:
        raise ValueError(f"Yemek veri tabanı okunamadı: {FOOD_DATABASE_PATH}") from exc
    normalized_name = normalize_name(food_name)
    record = next(
        (value for key, value in database.items() if normalize_name(key) == normalized_name), {}
    ) if isinstance(database, dict) else {}
    return record if isinstance(record, dict) else {}


def calculate_total_calories(food_name: str, grams: float) -> float:
    try:
        grams = float(grams)
    except (TypeError, ValueError) as exc:
        raise ValueError("Gramaj sayısal bir değer olmalıdır.") from exc

    if not math.isfinite(grams) or grams <= 0:
        raise ValueError("Gramaj pozitif bir sayı olmalıdır.")

    kcal_per_100g = get_kcal_value(food_name)
    return (grams / 100.0) * kcal_per_100g


def format_calories(value: float) -> str:
    return f"{value:.1f} kcal"
