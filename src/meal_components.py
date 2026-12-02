"""Serializable meal component model for single or future multi-food predictions."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite
from typing import Any, Mapping

from src.calorie_calculator import calculate_total_calories


BoundingBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class MealComponent:
    """One editable food in a meal; confidence and box are absent when unknown."""

    food_name: str
    grams: float = 100
    confidence: float | None = None
    calories: float = 0
    bbox: BoundingBox | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.food_name, str) or not self.food_name.strip():
            raise ValueError("Yemek adı boş olamaz.")
        grams = float(self.grams)
        if not isfinite(grams) or grams <= 0:
            raise ValueError("Gramaj sıfırdan büyük olmalıdır.")
        confidence = self.confidence
        if confidence is not None:
            confidence = float(confidence)
            if not isfinite(confidence) or not 0 <= confidence <= 1:
                raise ValueError("Güven değeri 0 ile 1 arasında olmalıdır.")
        bbox = self.bbox
        if bbox is not None:
            if not isinstance(bbox, (tuple, list)) or len(bbox) != 4:
                raise ValueError("Nesne koordinatları dört sayı içermelidir.")
            bbox = tuple(float(value) for value in bbox)
            if not all(isfinite(value) for value in bbox):
                raise ValueError("Nesne koordinatları geçersiz.")
        food_name = self.food_name.strip()
        calories = calculate_total_calories(food_name, grams)
        object.__setattr__(self, "food_name", food_name)
        object.__setattr__(self, "grams", grams)
        object.__setattr__(self, "confidence", confidence)
        object.__setattr__(self, "bbox", bbox)
        object.__setattr__(self, "calories", calories)

    @classmethod
    def create(
        cls,
        food_name: str,
        grams: float,
        confidence: float | None = None,
        bbox: Any = None,
    ) -> "MealComponent":
        return cls(food_name=food_name, grams=grams, confidence=confidence, bbox=bbox)

    @classmethod
    def from_value(cls, value: "MealComponent | Mapping[str, Any]") -> "MealComponent":
        if isinstance(value, cls):
            return cls.create(value.food_name, value.grams, value.confidence, value.bbox)
        if not isinstance(value, Mapping):
            raise ValueError("Yemek bileşeni biçimi geçersiz.")
        return cls.create(
            value.get("food_name"),
            value.get("grams", 100),
            value.get("confidence"),
            value.get("bbox", value.get("coordinates")),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON/Gradio State-compatible representation."""
        return asdict(self)
