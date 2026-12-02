# 🍲 CalorieCalculator — Türk Mutfağı Yemek Tanıma ve Kalori Hesaplama Sistemi

<p>
  <img src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/YOLOv8s--cls-00FFFF?style=for-the-badge&logo=yolo&logoColor=black" />
  <img src="https://img.shields.io/badge/SQL-4479A1?style=for-the-badge&logo=postgresql&logoColor=white" />
</p>

## 📌 Proje Hakkında
Günümüzde sağlıklı yaşam bilincinin artması, bireylerin günlük besin tüketimlerini ve kalori dengelerini düzenli takip etmelerini gerektirmektedir. Ancak mevcut besin takip uygulamaları; kullanıcıların tükettikleri yiyecekleri manuel olarak aramasını ve gramaj tahmini yapmasını beklemekte, bu durum zaman kaybına ve takip alışkanlığının kısa sürede bırakılmasına yol açmaktadır.

Öte yandan, mevcut görüntü tabanlı gıda tanıma çözümlerinin büyük çoğunluğu uluslararası mutfaklara göre eğitildiği için Türk mutfağına özgü sulu, çok bileşenli ve yerel yemeklerin sınıflandırılmasında yetersiz kalmaktadır.

**CalorieCalculator**, **102 farklı Türk yemeği** üzerinde eğitilmiş derin öğrenme tabanlı görüntü sınıflandırma modelini (`YOLOv8s-cls`), yerel besin veri tabanı ve kapsamlı bir beslenme takip arayüzüyle birleştirir. Kullanıcının yüklediği tek bir yemek fotoğrafı üzerinden otomatik yemek tanıma, çoklu yemek ekleme, günlük kalori/su takibi ve dönemlik beslenme istatistikleri sunar.

---

## ✨ Temel Özellikler
- **102 Sınıflı Yerel Mutfak Tanıma:** Türk mutfağına ait sulu yemekler, kebaplar, hamur işleri, tatlılar, meyveler ve içecekleri kapsayan geniş sınıf desteği (*Adana kebap, kuru fasulye, mantı, yaprak sarma, karnıyarık, baklava vb.*).
- **Esnek Porsiyon & Çoklu Yemek Ekleme:** Gramaj veya porsiyon ölçüsü (*kase, porsiyon, dilim vb.*) seçimiyle dinamik kalori hesabı; aynı öğüne birden fazla yemek ekleyebilme desteği.
- **Günlük Kalori ve Su Takibi:** Kişiselleştirilebilir günlük kalori ve su hedefleri, takvim bazlı öğün geçmişi (*Kahvaltı, Öğle, Akşam, Ara Öğün*) ve kayıt serisi (streak) takibi.
- **Detaylı İstatistik ve Raporlama:** Son 7 ve 30 günlük kalori değişimi, öğün dağılımı, en sık tüketilen yemekler, su tüketim grafiği ve haftalık rapor indirme özelliği.

---

## 🖥️ Arayüz Görünümleri

### 1. Yemek Analizi ve Porsiyon Hesaplama
<p align="center">
<img width="1600" height="1108" alt="image" src="https://github.com/user-attachments/assets/de07c68c-3c92-4c6b-999a-0434408571ce" />

</p>

### 2. Günlük Kalori ve Su Takibi
<p align="center">
<img width="1600" height="1108" alt="image" src="https://github.com/user-attachments/assets/2c55fc0a-41cd-44d8-8dba-7e46603359f7" />
</p>

### 3. Beslenme İstatistikleri ve Öğün Dağılımı
<p align="center">
<img width="1600" height="1020" alt="image" src="https://github.com/user-attachments/assets/697d7454-cc08-4ff2-bf45-bb56bbe6ea4d" />
</p>

---

## 🧠 Model Mimarisi ve Eğitim Sonuçları
Görüntü sınıflandırma aşamasında **YOLOv8s-cls** mimarisi kullanılmış; 102 sınıfa ait temizlenmiş **44.041 görsel** (%80 eğitim, %10 doğrulama, %10 test) ile **60 epoch** boyunca eğitilmiştir.

| Metrik / Parametre | Değer |
| :--- | :--- |
| **Model Mimarisi** | YOLOv8s-cls |
| **Sınıf Sayısı** | 102 Türk Mutfağı Sınıfı |
| **Veri Seti Boyutu** | 44.041 Görsel |
| **Epoch Sayısı** | 60 |
| **Top-1 Doğruluk (Accuracy)** | **%88.9** |
| **Top-5 Doğruluk (Accuracy)** | **%97.9** |
| **Çıkarım Hızı (Inference)** | **0.4 ms / görsel** |

### Eğitim Grafikleri & Karmaşıklık Matrisi (Confusion Matrix)
<p align="center">
  <img width="850" alt="Eğitim Grafikleri" src="https://github.com/user-attachments/assets/967ba1a1-7ece-4895-8202-18c015244015" />
  <br/>
  <img width="650" alt="Karmaşıklık Matrisi" src="https://github.com/user-attachments/assets/5461f8a0-03a8-4a93-8f14-5a628c26ea36" />
</p>

---

## 🚀 Kurulum ve Çalıştırma

1. **Depoyu klonlayın:**
   ```bash
   git clone [https://github.com/rmeysaaltay/CalorieCalculator.git](https://github.com/rmeysaaltay/CalorieCalculator.git)
   cd CalorieCalculator
