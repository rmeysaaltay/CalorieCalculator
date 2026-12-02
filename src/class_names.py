"""Yemek sınıfı adlarını JSON verisinden yükleme araçları."""

import json
from json import JSONDecodeError

from src.data_paths import CLASS_NAMES_PATH


def load_class_names() -> list[str]:
    """``class_names.json`` içindeki boş olmayan sınıf adlarını döndürür."""
    if not CLASS_NAMES_PATH.is_file():
        raise FileNotFoundError(f"Sınıf adları dosyası bulunamadı: {CLASS_NAMES_PATH}")

    try:
        with CLASS_NAMES_PATH.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except JSONDecodeError as exc:
        raise ValueError(f"Sınıf adları JSON dosyası bozuk: {CLASS_NAMES_PATH}") from exc
    except OSError as exc:
        raise OSError(f"Sınıf adları dosyası okunamadı: {CLASS_NAMES_PATH}") from exc

    if isinstance(data, dict):
        try:
            indexes = sorted(int(key) for key in data)
        except (TypeError, ValueError) as exc:
            raise ValueError("class_names.json beklenen biçimde değil; liste veya sayısal indeksli eşleme olmalıdır.") from exc
        if indexes != list(range(len(indexes))):
            raise ValueError("Sınıf eşlemesi 0'dan başlayan kesintisiz indeksler içermelidir.")
        data = [data[str(index)] for index in indexes]
    elif not isinstance(data, list):
        raise ValueError("class_names.json beklenen biçimde değil; liste veya indeks eşlemesi olmalıdır.")

    if any(not isinstance(item, str) or not item.strip() for item in data):
        raise ValueError("Sınıf adları boş olamaz ve metin olmalıdır.")
    class_names = [item.strip() for item in data]
    if not class_names:
        raise ValueError("class_names.json içinde kullanılabilir yemek sınıfı bulunamadı.")
    return class_names
