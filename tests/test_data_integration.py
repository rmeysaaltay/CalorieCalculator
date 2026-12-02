import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import calorie_calculator, class_names
from src.food_matcher import match_food_name


class CalorieCalculatorTests(unittest.TestCase):
    def test_calculates_calories_from_project_data(self):
        self.assertEqual(calorie_calculator.calculate_total_calories("baklava", 150), 645.0)

    def test_accepts_underscore_as_food_name_separator(self):
        self.assertEqual(calorie_calculator.get_kcal_value("bulgur_pilavi"), 150.0)

    def test_food_names_match_case_and_turkish_diacritic_variants(self):
        names = class_names.load_class_names()
        self.assertEqual(calorie_calculator.get_kcal_value("İÇLİ Köfte"), 250.0)
        self.assertTrue(calorie_calculator.get_food_record("İçli Köfte"))
        self.assertEqual(match_food_name("İçli Köfte", names), "icli-kofte")

    def test_uploaded_files_integrate_all_model_classes_and_food_records(self):
        names = class_names.load_class_names()
        self.assertEqual(len(names), 102)
        for name in names:
            self.assertGreater(calorie_calculator.get_kcal_value(name), 0)
            self.assertTrue(calorie_calculator.get_food_record(name))

    def test_empty_food_name_has_clear_error(self):
        with self.assertRaisesRegex(ValueError, "Yemek adı boş"):
            calorie_calculator.get_kcal_value("  ")

    def test_missing_calorie_value_has_clear_error(self):
        with self.assertRaisesRegex(KeyError, "kalori verisi bulunamadı"):
            calorie_calculator.get_kcal_value("bulunmayan yemek")

    def test_invalid_grams_have_clear_error(self):
        for grams in (0, -1, "abc", float("nan")):
            with self.assertRaisesRegex(ValueError, "Gramaj"):
                calorie_calculator.calculate_total_calories("baklava", grams)

    def test_malformed_kcal_json_has_clear_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "kcal_per_100g.json"
            path.write_text("{bozuk", encoding="utf-8")
            with patch.object(calorie_calculator, "KCAL_DATA_PATH", path):
                with self.assertRaisesRegex(ValueError, "JSON dosyası bozuk"):
                    calorie_calculator.get_kcal_value("baklava")


class ClassNamesTests(unittest.TestCase):
    def test_loads_class_names_from_project_data(self):
        names = class_names.load_class_names()
        self.assertIn("baklava", names)

    def test_malformed_class_names_json_has_clear_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "class_names.json"
            path.write_text(json.dumps({"baklava": 1}), encoding="utf-8")
            with patch.object(class_names, "CLASS_NAMES_PATH", path):
                with self.assertRaisesRegex(ValueError, "liste veya sayısal indeksli eşleme"):
                    class_names.load_class_names()


if __name__ == "__main__":
    unittest.main()
