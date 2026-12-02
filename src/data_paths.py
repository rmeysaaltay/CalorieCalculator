"""Proje içindeki veri dosyalarının, çalışma dizininden bağımsız yolları."""

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
KCAL_DATA_PATH = DATA_DIR / "turkishfood_kcal_per_100g.json"
CLASS_NAMES_PATH = DATA_DIR / "turkishfood_class_names.json"
FOOD_DATABASE_PATH = DATA_DIR / "yemek_kalori_veritabani.json"
MODEL_PATH = PROJECT_ROOT / "models" / "best.pt"


def get_data_path(file_name: str) -> Path:
    """Veri dizinindeki bir dosyanın mutlak yolunu döndürür."""
    return DATA_DIR / file_name
