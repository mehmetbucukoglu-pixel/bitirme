# Marmara AIS Veri Sözleşmesi (Data Contract) & Ekip Senkronizasyon Rehberi (v1 Freeze)

> **Amaç:** 3 kişilik ekipte **Segmentasyon**, **İnterpolasyon + MMSI Zenginleştirme** ve **Model Eğitimi (ETA)** modüllerinin birbirini ezmeden (clash etmeden), tek bir sabit şema üzerinden paralel çalışmasını sağlamak.  
> **Durum:** Segmentasyon **v1 Freeze** (28 Kasım 2026)

---

## 1. 3 Kişilik Ekip Dosya Sahipliği (Git Clash Önleme Kuralı)

Her geliştirici yalnızca kendi sorumluluk alanındaki betikleri değiştirir; ortak CSV'ler sadece tanımlı şemayla okunur:

| Rol | Sorumlu Olduğu Dosyalar | Ürettiği Çıktı (Read-Only Kontrat) |
| :--- | :--- | :--- |
| **Kişi 1 (Segmentasyon — v1 Freeze)** | `01_*.py`, `02_*.py`, `03_*.py`, `04_*.py`, `13_*.py`, `Marmara_Liman_Listesi_v2.csv` | `marmara_segment_summary.csv`, `marmara_segmented_trajectories.csv`, `marmara_curated_alpha.csv` |
| **Kişi 2 (İnterpolasyon & MMSI Metadata)** | `14_*.py` / `interpolation_*.py` (ayrı dosya adı!) | `vessel_metadata_mmsi.csv` (anahtar: `mmsi`), `marmara_interpolated_trajectories.csv` (anahtar: `segment_id`) |
| **Kişi 3 (Feature Pipeline & ETA Modeli)** | `20_*.py` / `model_*.py` / `train_*.py` (ayrı dosya adı!) | Eğitim/test setleri, model çıktıları, değerlendirme metrikleri |

> **Altın Kural:** Kişi 2 ve Kişi 3, `02_physical_and_alpha_cleaning.py` ve `03_trajectory_segmentation.py` dosyalarını doğrudan değiştirmemelidir. Yeni özellikler `segment_id` veya `mmsi` üzerinden `merge` edilerek bağlanır.

---

## 2. Kesin Eğitim Verisi Filtresi (v1 Standardı)

Model eğitimi ve interpolasyon aşamasında kullanılacak **geçerli segment kategorileri** (sadece 4 tam uçtan uca kategori):

```python
VALID_TRAIN_CATEGORIES = {
    "PORT_TO_PORT",
    "GATE_TO_GATE",
    "PORT_TO_GATE",
    "GATE_TO_PORT",
}
```

**Eğitimden Çıkarılan Kategoriler:**
- `PORT_ROUNDTRIP` (aynı limana dönüş)
- `PARTIAL` (iki ucu da açık)
- `PORT_DEPARTURE`, `PORT_ARRIVAL` (tek ucu açık)
- `GATE_DEPARTURE`, `GATE_ARRIVAL` (tek ucu açık)

**İki Ayrı Model (Demirli vs Demirsiz):**
- **Direkt Seyir Modeli:** `anchorage_wait_min == 0` → Hedef: `pure_sailing_min` (veya `duration_min`)
- **Demirli Seyir Modeli:** `anchorage_wait_min > 0` → Hedef: `duration_min` / `anchorage_wait_min`

**Bilgi / Deney Kolonları (v1'de zorunlu eleme filtresi DEĞİL):**
- `alpha_outlier_flag` (nokta verisinde): İnterpolasyonda opsiyonel ağırlık/filtre olarak kullanılabilir.
- `marginal_visit_count`, `marginal_visit_min` (özet verisinde): Şimdilik yalnızca bilgi/feature kolonu; kesin eleme filtresi değildir.

---

## 3. Sabit Girdi / Çıktı CSV Şemaları

### A) `marmara_segment_summary.csv` (Segment Başına 1 Satır)
- **Birincil Anahtar (PK):** `global_segment_id` (`int32`) — nokta dosyasındaki `segment_id` ile birebir eşleşir.
- **Gemi Anahtarı (FK):** `mmsi` (`int64`) — MMSI metadata tablosuyla `merge` anahtarı.
- **Temel Kolonlar:**
  - Kimlik & Kategori: `global_segment_id`, `segment_label`, `mmsi`, `mmsi_seg_no`, `segment_category`
  - Kalkış / Varış: `origin_type`, `origin_port_code`, `origin_port_name`, `dest_type`, `dest_port_code`, `dest_port_name`
  - Zaman & Süreler: `start_time_utc`, `end_time_utc`, `duration_min` (toplam süre), `pure_sailing_min` (net seyir = `duration_min - anchorage_wait_min`), `point_count`
  - Hız & Demirleme: `mean_speed_kn`, `max_speed_kn`, `anchorage_wait_min`, `anchorage_lat`, `anchorage_lon`, `starts_at_anchorage`, `ends_at_anchorage`
  - Ek Bilgi: `marginal_visit_count`, `marginal_visit_min`, `port_voyage_id`, `long_duration_flag`, `duration_check_status`

### B) `marmara_segmented_trajectories.csv` (Nokta Başına 1 Satır)
- **Join Anahtarları:** `segment_id` (`== summary.global_segment_id`), `mmsi` (`int64`), `timestamp` (UTC ISO-8601).
- **Kolonlar:** `mmsi`, `timestamp`, `latitude`, `longitude`, `x_m`, `y_m`, `speed`, `course`, `heading`, `segment_id`, `mmsi_seg_no`, `segment_category`, `origin_port`, `dest_port`, `nearest_port_code`, `nearest_port_dist_m`, `port_voyage_id`, `long_duration_flag`, `duration_check_status`.
- **Koordinat Sistemi:** `x_m`, `y_m` Marmara 2D AEQD düzlemindedir (`+proj=aeqd +lat_0=40.75 +lon_0=28.50 +datum=WGS84 +units=m`). İnterpolasyon `x_m, y_m` üzerinden yapılırsa Öklid mesafesi doğrudan metredir.

### C) Kişi 2'nin Beklenen Çıktı Kontratı (`vessel_metadata_mmsi.csv`)
- **Birincil Anahtar:** `mmsi` (`int64`, benzersiz)
- **Beklenen Kolonlar:** `mmsi`, `length_m` (veya `length`), `ship_type` / `vessel_class` (ve varsa `width_m`, `draught_m`).

---

## 4. Git Çalışma Akışı (Clash Önleme)
1. Büyük CSV/HTML çıktıları (`.gitignore` içinde tutulanlar) Git'e commit edilmez; sadece `.py`, `.md`, `.csv` (küçük referans listeleri: `Marmara_Liman_Listesi_v2.csv`, `vessel_metadata_mmsi.csv`) commit edilir.
2. Herkes kendi modülünü yeni numaralı betiklerle (`14_...`, `20_...`) ekler.
3. Her major değişiklikte `PROJE_ORTAK_DOKUMAN.md` Bölüm 9 ve bu `DATA_CONTRACT.md` güncellenir.
