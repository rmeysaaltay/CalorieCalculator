# 🍲 CalorieCalculator — Türk Mutfağı Yemek Tanıma ve Kalori Hesaplama Sistemi

<p>
  <img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/YOLOv8m--cls-00FFFF?style=for-the-badge&logo=yolo&logoColor=black" />
  <img src="https://img.shields.io/badge/Gradio-F97316?style=for-the-badge&logo=gradio&logoColor=white" />
  <img src="https://img.shields.io/badge/SQL-4479A1?style=for-the-badge&logo=postgresql&logoColor=white" />
</p>

## 📌 Proje Hakkında
Günümüzde sağlıklı yaşam bilincinin artması, bireylerin günlük besin tüketimlerini ve kalori dengelerini düzenli takip etmelerini gerektirmektedir. Ancak mevcut mobil besin takip uygulamaları; kullanıcıların tükettikleri yiyecekleri manuel olarak girmesini ve malzemeleri ayrıştırarak gramaj tahmini yapmasını beklemekte, bu durum zaman kaybına ve takip alışkanlığının kısa sürede bırakılmasına yol açmaktadır.

Öte yandan, mevcut görüntü tabanlı gıda tanıma çözümlerinin büyük çoğunluğu uluslararası mutfaklara göre eğitildiği için Türk mutfağına özgü çok bileşenli, sulu ve yerel yemeklerin sınıflandırılmasında yetersiz kalmaktadır.

**CalorieCalculator**, derin öğrenme tabanlı görüntü sınıflandırma modelini (`YOLOv8m-cls`) manuel olarak yapılandırılmış güvenilir bir yerel besin veri tabanıyla birleştirir. Kullanıcının yüklediği tek bir yemek fotoğrafı ve pratik porsiyon seçimi (*kase, yemek kaşığı, porsiyon, dilim vb.*) üzerinden otomatik olarak **kalori ve makro besin (protein, karbonhidrat, yağ)** analizi sunar.

---

## ✨ Temel Özellikler
* **Yerel Mutfak Odaklı Görüntü Tanıma:** Türk mutfağına ait sulu yemekler, hamur işleri, tatlılar, meyveler ve içecekleri kapsayan geniş sınıf desteği (*Adana kebap, kuru fasulye/bamya/bezelye yemekleri, içli köfte, mantı, yaprak sarma vb.*).
* **Pratik Porsiyon Ölçeklendirme:** Gramaj tahmini zorunluluğunu ortadan kaldıran; *porsiyon, kase, kaşık, adet* gibi günlük kullanıma uygun birimlerle dinamik hesaplama.
* **Yapılandırılmış Yerel Besin Veri Tabanı:** Sınıflandırılan yemeği doğrudan doğrulanmış kalori ve makro besin değerleriyle eşleştiren yerel veri tabanı mimarisi.
* **Etkileşimli Web Arayüzü:** Gradio tabanlı kullanıcı dostu arayüz ile fotoğraf yükleme, porsiyon seçme ve anlık besin tablosu görüntüleme.

---

## 🧠 Model Mimarisi ve Eğitim Sonuçları
Görüntü sınıflandırma aşamasında **YOLOv8m-cls** mimarisi kullanılmış ve model **60 epoch** boyunca eğitilmiştir[cite: 3, 5]. Eğitim sürecinde modelin yerel yemek sınıflarını yüksek doğrulukla ayırt ettiği gözlemlenmiştir[cite: 4, 5].

| Metrik / Parametre | Değer |
| :--- | :--- |
| **Model Mimarisi** | YOLOv8m-cls |
| **Epoch Sayısı** | 60[cite: 5] |
| **Top-1 Doğruluk (Accuracy)** | **~%88.9**[cite: 5] |
| **Top-5 Doğruluk (Accuracy)** | **~%97.9**[cite: 5] |

### Eğitim Grafikleri & Karmaşıklık Matrisi (Confusion Matrix)
*(Not: Görselleri repoya yükledikten sonra aşağıdaki dosya yollarını kendi klasör yapına göre güncelleyebilirsin.)*

<p align="center">
  <img src="assets/results.png" width="48%" alt="Eğitim ve Doğrulama Grafikleri" />
  <img src="assets/confusion_matrix_normalized.png" width="48%" alt="Normalize Edilmiş Confusion Matrix" />
</p>

---

## 📂 Proje Yapısı
```text
CalorieCalculator/
├── database/                  # Yerel yemek kalori ve makro besin veri tabanı dosyaları
├── yolov8m-turkisfood-cls/    # YOLOv8m-cls eğitim betikleri ve model ağırlıkları
├── assets/                    # Eğitim sonuç grafikleri ve arayüz ekran görüntüleri
└── README.md                  # Proje dokümantasyonu
