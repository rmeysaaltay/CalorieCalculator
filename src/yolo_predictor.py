"""YOLOv8 ile yemek tahmini ve uygulama sınıflarıyla güvenli eşleştirme."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from importlib.util import find_spec
from importlib.metadata import PackageNotFoundError, version
import logging
from pathlib import Path
from typing import Any, Callable
import platform
import sys

from PIL import Image, UnidentifiedImageError

from src.class_names import load_class_names
from src.data_paths import MODEL_PATH
from src.food_matcher import match_food_name, normalize_name


SUPPORTED_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
DEFAULT_CONFIDENCE_THRESHOLD = 0.50
LOGGER = logging.getLogger(__name__)


class PredictionError(RuntimeError):
    """Tahmin işleminin kullanıcıya açıklanabilir bir nedenle başarısız olduğunu belirtir."""


class ModelUnavailableError(PredictionError):
    """YOLO model dosyasının kullanılamadığını belirtir."""


class ClassNamesMismatchError(PredictionError):
    """Model ve uygulama sınıfları uyumlu olmadığında yükseltilir."""


@dataclass(frozen=True)
class FoodPrediction:
    food_name: str
    confidence: float
    model_class_name: str
    bbox: tuple[float, float, float, float] | None = None


def is_model_available(model_path: Path = MODEL_PATH) -> bool:
    return model_path.is_file()


def is_inference_available(model_path: Path = MODEL_PATH) -> bool:
    if (
        not is_model_available(model_path)
        or find_spec("ultralytics") is None
        or find_spec("torch") is None
        or find_spec("cv2") is None
    ):
        return False
    try:
        # Projedeki PyTorch checkpoint'i NumPy 2 ABI'siyle uyumlu olmayabilir.
        return int(version("numpy").split(".", maxsplit=1)[0]) < 2
    except (PackageNotFoundError, ValueError):
        return False


def inference_diagnostics(model_path: Path = MODEL_PATH) -> str:
    """Describe runtime blockers in logs without exposing them in the UI."""
    packages = (("torch", "torch"), ("ultralytics", "ultralytics"), ("numpy", "numpy"), ("cv2", "opencv-python"))
    details = [f"Python={sys.version.split()[0]}", f"platform={platform.system()}-{platform.machine()}"]
    if not is_model_available(model_path):
        details.append(f"missing model={model_path}")
    for module_name, distribution_name in packages:
        try:
            package_version = version(distribution_name)
        except PackageNotFoundError:
            package_version = "not installed"
        details.append(f"{distribution_name}={package_version}")
        if find_spec(module_name) is None:
            details.append(f"missing module={module_name}")
    try:
        numpy_major = int(version("numpy").split(".", maxsplit=1)[0])
        if numpy_major >= 2:
            details.append("unsupported here: this checkpoint runtime requires NumPy < 2")
    except (PackageNotFoundError, ValueError):
        details.append("NumPy version unavailable")
    return "; ".join(details)


def validate_image_path(image_path: str | Path) -> Path:
    path = Path(image_path)
    if path.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES:
        raise PredictionError("Desteklenmeyen görsel türü. Yalnızca JPG, JPEG ve PNG seçin.")
    if not path.is_file():
        raise PredictionError(f"Görsel dosyası bulunamadı: {path}")
    try:
        with Image.open(path) as image:
            LOGGER.info("Uploaded image opened: format=%s mode=%s size=%s", image.format, image.mode, image.size)
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        LOGGER.exception("Image validation failed for %s", path)
        raise PredictionError("Görsel dosyası okunamadı veya bozuk. Geçerli bir JPG, JPEG ya da PNG seçin.") from exc
    return path


def _load_yolo(yolo_factory: Callable[[str], Any] | None) -> Callable[[str], Any]:
    if yolo_factory is not None:
        return yolo_factory
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise ModelUnavailableError(
            "YOLO bağımlılığı bulunamadı. 'pip install -r requirements.txt' komutunu çalıştırın."
        ) from exc
    return YOLO


@lru_cache(maxsize=2)
def _load_yolo_model(model_path: str):
    """Load each production checkpoint once per process."""
    return _load_yolo(None)(model_path)


def _names_to_list(names: Any) -> list[str]:
    if isinstance(names, dict):
        try:
            ordered_values = [names[index] for index in range(len(names))]
        except KeyError as exc:
            raise PredictionError("Model sınıf isimleri sıralı değil veya okunamadı.") from exc
    elif isinstance(names, (list, tuple)):
        ordered_values = list(names)
    else:
        raise PredictionError("Model sınıf isimleri okunamadı.")

    result = [str(item).strip() for item in ordered_values]
    if not result or any(not item for item in result):
        raise PredictionError("Model sınıf isimleri boş veya geçersiz.")
    return result


def _validate_class_compatibility(model_names: list[str], app_names: list[str]) -> None:
    model_set = {normalize_name(name) for name in model_names}
    app_set = {normalize_name(name) for name in app_names}
    if model_set == app_set:
        return

    missing_in_model = sorted(app_set - model_set)
    unexpected_in_model = sorted(model_set - app_set)
    details: list[str] = []
    if missing_in_model:
        details.append("modelde eksik: " + ", ".join(missing_in_model))
    if unexpected_in_model:
        details.append("modelde fazladan: " + ", ".join(unexpected_in_model))
    raise ClassNamesMismatchError("Model sınıfları class_names.json ile uyuşmuyor (" + "; ".join(details) + ").")


def _as_float(value: Any) -> float:
    return float(value.item() if hasattr(value, "item") else value)


def predict_food(
    image_path: str | Path,
    *,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    model_path: Path = MODEL_PATH,
    class_names: list[str] | None = None,
    yolo_factory: Callable[[str], Any] | None = None,
    include_all_detections: bool = False,
    include_top_candidates: bool = False,
) -> FoodPrediction | list[FoodPrediction]:
    """Görselden güvenilir tahmin(ler)i döndürür; sınıflandırıcı tek sonuç verir."""
    try:
        image = validate_image_path(image_path)
        with Image.open(image) as uploaded_image:
            rgb_image = uploaded_image.convert("RGB")
            LOGGER.info("Image processing complete: converted uploaded photo to RGB (%s)", rgb_image.size)
    except PredictionError:
        raise
    except Exception as exc:
        LOGGER.exception("Image RGB conversion failed for %s", image_path)
        raise PredictionError("Görsel RGB biçimine dönüştürülemedi.") from exc
    if not is_model_available(model_path):
        LOGGER.error("YOLO model file is missing: %s", model_path)
        raise ModelUnavailableError(f"YOLO model dosyası bulunamadı: {model_path}")
    if not 0 < confidence_threshold <= 1:
        raise ValueError("Güven eşiği 0 ile 1 arasında olmalıdır.")

    try:
        LOGGER.info("Loading YOLO checkpoint: %s", model_path)
        if yolo_factory is None:
            model = _load_yolo_model(str(model_path.resolve()))
        else:
            model = _load_yolo(yolo_factory)(str(model_path))
    except PredictionError:
        LOGGER.exception("YOLO model loading failed: %s", model_path)
        raise
    except Exception as exc:
        LOGGER.exception("YOLO model loading failed: %s", model_path)
        raise ModelUnavailableError(f"YOLO modeli yüklenemedi: {exc}") from exc
    LOGGER.info(
        "YOLO model loaded: task=%s architecture=%s classes=%s",
        getattr(model, "task", "unknown"),
        type(getattr(model, "model", model)).__name__,
        len(getattr(model, "names", {}) or {}),
    )

    try:
        LOGGER.info("Starting YOLO prediction: confidence_threshold=%.2f", confidence_threshold)
        results = model(rgb_image, verbose=False)
        result = results[0]
        raw_names = getattr(model, "names", None) or getattr(result, "names", None)
        model_names = _names_to_list(raw_names)
        app_names = class_names if class_names is not None else load_class_names()
        _validate_class_compatibility(model_names, app_names)
        LOGGER.info("Model class names validated: %d classes", len(model_names))

        # Sınıflandırıcı tüm görsel için tek sonuç verir; detektör tepsideki kutuları verir.
        probabilities = getattr(result, "probs", None)
        boxes = getattr(result, "boxes", None)
        if probabilities is not None:
            confidence_values = getattr(probabilities, "data", None)
            if confidence_values is None:
                raise PredictionError("Model sınıflandırma güven değerlerini döndürmedi.")
            confidences = [_as_float(value) for value in confidence_values]
            if not confidences:
                raise PredictionError("Görselde tanınabilir bir yemek bulunamadı.")
            if len(confidences) != len(model_names):
                raise PredictionError(
                    f"Modelin olasılık çıktısı ({len(confidences)}) sınıf sayısıyla ({len(model_names)}) uyuşmuyor."
                )
            ranked_class_ids = sorted(range(len(confidences)), key=confidences.__getitem__, reverse=True)
            class_id = ranked_class_ids[0]
            confidence = confidences[class_id]
            if confidence < confidence_threshold:
                raise PredictionError(
                    f"Tahmin güveni çok düşük (%{confidence * 100:.1f}). Daha net bir görsel seçin."
                )
            selected_class_ids = ranked_class_ids[:5] if include_top_candidates else ranked_class_ids[:1]
            candidates = [(item, confidences[item], None) for item in selected_class_ids]
        elif boxes is not None and len(boxes.cls) > 0:
            confidences = [_as_float(value) for value in boxes.conf]
            classes = [_as_float(value) for value in boxes.cls]
            coordinates = getattr(boxes, "xyxy", None)
            candidates = []
            for index, confidence in enumerate(confidences):
                if confidence < confidence_threshold:
                    continue
                class_id = int(classes[index])
                bbox = tuple(_as_float(value) for value in coordinates[index]) if coordinates is not None else None
                candidates.append((class_id, confidence, bbox))
            candidates.sort(key=lambda item: item[1], reverse=True)
            if not candidates:
                best = max(confidences, default=0.0)
                raise PredictionError(f"Tahmin güveni çok düşük (%{best * 100:.1f}). Daha net bir görsel seçin.")
        else:
            raise PredictionError("Görselde tanınabilir bir yemek bulunamadı.")

        predictions = []
        for class_id, confidence, bbox in candidates:
            if class_id < 0 or class_id >= len(model_names):
                raise PredictionError("Tahmin edilen sınıf indeksi model sınıflarıyla uyuşmuyor.")
            model_class_name = model_names[class_id]
            food_name = match_food_name(model_class_name, app_names)
            predictions.append(FoodPrediction(food_name, confidence, model_class_name, bbox))
        LOGGER.info(
            "YOLO prediction complete: task=%s predictions=%s",
            getattr(model, "task", "unknown"),
            [(item.food_name, round(item.confidence, 4)) for item in predictions],
        )
        if include_top_candidates or include_all_detections:
            return predictions
        return predictions[0]
    except PredictionError:
        LOGGER.exception("YOLO prediction/result processing failed for %s", image)
        raise
    except Exception as exc:
        LOGGER.exception("YOLO prediction/result processing failed for %s", image)
        raise PredictionError(f"Görsel tahmini başarısız oldu: {exc}") from exc
