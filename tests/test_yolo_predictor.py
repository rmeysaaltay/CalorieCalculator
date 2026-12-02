import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.class_names import load_class_names
from src.yolo_predictor import (
    ClassNamesMismatchError,
    ModelUnavailableError,
    PredictionError,
    predict_food,
    validate_image_path,
)


class FakeBoxes:
    def __init__(self, classes, confidences):
        self.cls = classes
        self.conf = confidences


class FakeResult:
    def __init__(self, classes, confidences):
        self.boxes = FakeBoxes(classes, confidences)


class FakeClassificationResult:
    def __init__(self, probabilities):
        self.probs = type("Probabilities", (), {"data": probabilities})()


class FakeModel:
    def __init__(self, names, classes=(0,), confidences=(0.9,)):
        self.names = names
        self._result = FakeResult(classes, confidences)

    def __call__(self, _image_path, verbose=False):
        return [self._result]


class FakeClassificationModel:
    def __init__(self, names, probabilities):
        self.names = names
        self._result = FakeClassificationResult(probabilities)

    def __call__(self, _image_path, verbose=False):
        return [self._result]


class YoloPredictorTests(unittest.TestCase):
    def setUp(self):
        self.class_names = load_class_names()
        self.directory = tempfile.TemporaryDirectory()
        base_path = Path(self.directory.name)
        self.model_path = base_path / "best.pt"
        self.model_path.write_bytes(b"test model placeholder")
        self.image_path = base_path / "meal.jpg"
        Image.new("RGB", (2, 2), color="white").save(self.image_path, format="JPEG")

    def tearDown(self):
        self.directory.cleanup()

    def test_returns_real_model_result_with_compatible_classes(self):
        model = FakeModel(self.class_names, classes=(0, 1), confidences=(0.60, 0.91))
        prediction = predict_food(
            self.image_path,
            model_path=self.model_path,
            class_names=self.class_names,
            yolo_factory=lambda _path: model,
        )
        self.assertEqual(prediction.food_name, "anne-koftesi")
        self.assertEqual(prediction.model_class_name, "anne-koftesi")
        self.assertEqual(prediction.confidence, 0.91)

    def test_classification_source_is_converted_to_rgb_and_remains_single_prediction(self):
        received = []

        class RecordingModel(FakeClassificationModel):
            def __call__(self, image, verbose=False):
                received.append((image.mode, image.size))
                return super().__call__(image, verbose=verbose)

        grayscale_path = Path(self.directory.name) / "grayscale.jpg"
        Image.new("L", (12, 8), color=180).save(grayscale_path, format="JPEG")
        probabilities = [0.0] * len(self.class_names)
        probabilities[self.class_names.index("baklava")] = 0.95
        model = RecordingModel(self.class_names, probabilities)
        predictions = predict_food(
            grayscale_path,
            model_path=self.model_path,
            class_names=self.class_names,
            yolo_factory=lambda _path: model,
            include_all_detections=True,
        )
        self.assertEqual(received, [("RGB", (12, 8))])
        self.assertEqual(len(predictions), 1)
        self.assertEqual(predictions[0].food_name, "baklava")
        self.assertIsNone(predictions[0].bbox)

    def test_classification_returns_at_most_five_ranked_candidates_without_weakening_threshold(self):
        probabilities = [0.01] * len(self.class_names)
        ranked = ["baklava", "pilav", "anne-koftesi", "adana-kebap", "mercimek-corbasi", "lahmacun"]
        for confidence, food in zip((0.91, 0.82, 0.73, 0.64, 0.55, 0.52), ranked):
            probabilities[self.class_names.index(food)] = confidence
        model = FakeClassificationModel(self.class_names, probabilities)
        predictions = predict_food(
            self.image_path, model_path=self.model_path, class_names=self.class_names,
            yolo_factory=lambda _path: model, include_top_candidates=True,
        )
        self.assertEqual([item.food_name for item in predictions], ranked[:5])
        self.assertEqual([item.confidence for item in predictions], [0.91, 0.82, 0.73, 0.64, 0.55])

    def test_reads_classification_probabilities_from_uploaded_checkpoint_type(self):
        probabilities = [0.0] * len(self.class_names)
        probabilities[5] = 0.93
        model = FakeClassificationModel(self.class_names, probabilities)
        prediction = predict_food(
            self.image_path,
            model_path=self.model_path,
            class_names=self.class_names,
            yolo_factory=lambda _path: model,
        )
        self.assertEqual(prediction.food_name, self.class_names[5])
        self.assertEqual(prediction.confidence, 0.93)

    def test_missing_model_never_generates_a_prediction(self):
        with self.assertRaisesRegex(ModelUnavailableError, "model dosyası bulunamadı"):
            predict_food(self.image_path, model_path=Path(self.directory.name) / "missing.pt")

    def test_rejects_unsupported_image_type(self):
        unsupported = Path(self.directory.name) / "meal.webp"
        unsupported.write_bytes(b"test")
        with self.assertRaisesRegex(PredictionError, "Desteklenmeyen görsel türü"):
            validate_image_path(unsupported)

    def test_reports_missing_image_file_clearly(self):
        with self.assertRaisesRegex(PredictionError, "Görsel dosyası bulunamadı"):
            validate_image_path(Path(self.directory.name) / "missing.jpg")

    def test_rejects_corrupt_image_with_clear_error(self):
        corrupt_image = Path(self.directory.name) / "corrupt.jpg"
        corrupt_image.write_bytes(b"not an image")
        with self.assertRaisesRegex(PredictionError, "Görsel dosyası okunamadı veya bozuk"):
            validate_image_path(corrupt_image)

    def test_rejects_low_confidence_prediction(self):
        model = FakeModel(self.class_names, confidences=(0.25,))
        with self.assertRaisesRegex(PredictionError, "güveni çok düşük"):
            predict_food(
                self.image_path,
                model_path=self.model_path,
                class_names=self.class_names,
                yolo_factory=lambda _path: model,
            )

    def test_rejects_mismatched_model_classes(self):
        model = FakeModel(["bilinmeyen yemek"], classes=(0,), confidences=(0.95,))
        with self.assertRaisesRegex(ClassNamesMismatchError, "class_names.json ile uyuşmuyor"):
            predict_food(
                self.image_path,
                model_path=self.model_path,
                class_names=self.class_names,
                yolo_factory=lambda _path: model,
            )

    def test_model_load_error_is_clear(self):
        def failing_factory(_path):
            raise RuntimeError("bozuk ağırlık")

        with self.assertRaisesRegex(ModelUnavailableError, "YOLO modeli yüklenemedi"):
            predict_food(
                self.image_path,
                model_path=self.model_path,
                yolo_factory=failing_factory,
            )

    def test_production_checkpoint_is_loaded_once_for_repeated_predictions(self):
        model = FakeModel(self.class_names)
        load_calls = []

        def factory(path):
            load_calls.append(path)
            return model

        from src import yolo_predictor

        yolo_predictor._load_yolo_model.cache_clear()
        try:
            with patch.object(yolo_predictor, "_load_yolo", return_value=factory):
                predict_food(self.image_path, model_path=self.model_path, class_names=self.class_names)
                predict_food(self.image_path, model_path=self.model_path, class_names=self.class_names)
            self.assertEqual(load_calls, [str(self.model_path.resolve())])
        finally:
            yolo_predictor._load_yolo_model.cache_clear()


if __name__ == "__main__":
    unittest.main()
