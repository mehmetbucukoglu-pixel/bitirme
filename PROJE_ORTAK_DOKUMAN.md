# Marmara Denizi AIS Veri Hattı, Kinematik Kürasyon ve Yörünge Segmentasyonu
## Grup Çalışması Ortak Proje Dokümanı ve Metodoloji Rehberi

> **Proje Kapsamı:** Marmara Denizi ve Boğazlar Bölgesi 1 Haftalık Ham AIS Verilerinin (~14 Milyon Kayıt) 2D Kartezyen Düzlemde İncelenmesi, Kinematik Limitler & $\alpha$-Yöntemi ile Temizlenmesi, Empirik Sinyal Kopukluğu Analizi ve Liman Tabanlı Sefer Segmentasyonu.  
> **Hazırlayanlar:** Bitirme Projesi Çalışma Grubu  
> **Son Güncelleme:** Kasım 2026

---

## 📑 İÇİNDEKİLER
1. [Projenin Amacı ve Büyük Resim](#1-projenin-amacı-ve-büyük-resim)
2. [Haversine'den 2D AEQD Kartezyen Düzleme Geçiş (Öklid Mesafesi)](#2-haversineden-2d-aeqd-kartezyen-düzleme-geçiş-öklid-mesafesi)
3. [Repodaki Betikler (Scripts) Ne Yapıyor? (Öğrenci Dostu Rehber)](#3-repodaki-betikler-scripts-ne-yapıyor-öğrenci-dostu-rehber)
4. [Kinematik Kürasyon Kuralları ve Adım Adım Attrition Tablosu](#4-kinematik-kürasyon-kuralları-ve-adım-adım-attrition-tablosu)
5. [Ampirik $\Delta t$ Dağılımı ve %98–%99 Sinyal Kopukluğu Eşiği](#5-ampirik-delta-t-dağılımı-ve-9899-sinyal-kopukluğu-eşiği)
6. [Yörünge Segmentasyonu Stratejisi (Liman Duruşu vs. Demirleme)](#6-yörünge-segmentasyonu-stratejisi-liman-duruşu-vs-demirleme)
7. [Hızlı Başlangıç ve Çalıştırma Adımları (Quickstart)](#7-hızlı-başlangıç-ve-çalıştırma-adımları-quickstart)
8. [Sıkça Sorulan Sorular (SSS)](#8-sıkça-sorulan-sorular-sss)

---

## 1. Projenin Amacı ve Büyük Resim

Denizcilikte gemilerin taşıdığı AIS (Automatic Identification System) cihazları saniyeler/dakikalar aralığında konum, hız, rota ve kimlik sinyalleri yayınlar. Ancak ham AIS verisinde:
- GPS sıçramaları (tekil hatalı konumlar),
- Aynı saniyede çelişkili sinyaller ($T_a = T_b$),
- Sensörün hız bilgisi gönderememesi (`NaN` veya AIS özel kodu `102.3 knot`),
- Fiziksel sınırların ötesinde ani hızlanma veya yanal ivmeler,
- Kıyıya yanaşmadan önceki günlerce süren demirleme beklemeleri mevcuttur.

**Projemizin Amacı:**
Ham AIS verisini fiziksel ve istatistiksel filtrelere tabi tutarak güvenilir hale getirmek, haritayı **Marmara merkezli 2D düzleme izdüşürerek Öklid geometrisiyle** modellemek, **ampirik veri dağılımına dayalı sinyal kopukluk eşiği** belirlemek ve nihai yörüngeleri **Limanlar Arası (`PORT_TO_PORT`)**, **Liman-Demirleme (`PORT_TO_ANCHOR`)** ve **Transit (`TRANSIT`)** seferlere segmentlemektir.

```mermaid
flowchart TD
    A["Ham Veri: marmara_1week.csv (~2.1 GB)"] --> B["01_extract_curated_columns.py"]
    B --> C["7 Kolon: marmara_columns_extracted.csv"]
    C --> D["02_physical_and_alpha_cleaning.py (2D AEQD + Alpha-Method)"]
    D --> E["Temiz Veri: marmara_curated_alpha.csv (10.6M Nokta)"]
    D --> F["temizlik_attrition_tablosu.md (Adım Adım Eleme)"]
    D --> G["delta_t_histogram.png (%98-%99 Kopukluk Eşiği)"]
    E --> H["03_trajectory_segmentation.py (41 Liman 500m + 2D Öklid)"]
    H --> I["marmara_segmented_trajectories.csv"]
    H --> J["marmara_segment_summary.csv (24 Bin Segment)"]
    I --> K["04_visualize_segments.py (100 Örnekli Galeri)"]
    K --> L["marmara_segment_galerisi.html"]
```

---

## 2. Haversine'den 2D AEQD Kartezyen Düzleme Geçiş (Öklid Mesafesi)

### Neden Küresel Haversine Yerine 2D Düzlem Seçtik?
1. **Bölgesel Doğruluk:** Marmara Denizi yaklaşık 250 km × 100 km boyutunda kapalı bir iç denizdir. Küresel dünya elipsoidi yerine Marmara'nın tam ağırlık merkezine ($40.75^\circ\text{ N}, 28.50^\circ\text{ E}$) teğet bir **Azimuthal Equidistant (AEQD)** düzlem tanımlandığında, merkezden 150 km yarıçapındaki distorsiyon (bozulma) ihmal edilebilir düzeydedir ($< \%0.02$).
2. **Hesaplama Hızı (Performans):** 14 milyon satırlık veride Haversine formülü yüz binlerce trigonometrik işlem (`sin, cos, arcsin, sqrt`) gerektirirken; 2D AEQD düzlemine izdüşürülen koordinatlarda mesafe doğrudan Pisagor/Öklid (`hypot(dx, dy)`) ile mikrosaniyeler içinde hesaplanır.

### Projeksiyon Tanımı (Python / PyProj)
```python
from pyproj import CRS, Transformer

# Marmara AEQD Düzlemi (Metre cinsinden 2D Kartezyen Düzlem)
marmara_duzlemi = CRS.from_proj4(
    "+proj=aeqd +lat_0=40.75 +lon_0=28.50 "
    "+datum=WGS84 +units=m +type=crs"
)
donusum = Transformer.from_crs("EPSG:4326", marmara_duzlemi, always_xy=True)

# Dereceden Metreye Dönüşüm
gemi_x, gemi_y = donusum.transform(gemi_lon, gemi_lat)
liman_x, liman_y = donusum.transform(liman_lon, liman_lat)

# 2D Öklid Mesafesi
mesafe_metre = np.hypot(gemi_x - liman_x, gemi_y - liman_y)

# Türetilen Hız (1 m/s = 1.943844 knot)
v_calc_knots = (mesafe_metre / dt_saniye) * 1.943844
```

---

## 3. Repodaki Betikler (Scripts) Ne Yapıyor? (Öğrenci Dostu Rehber)

Her bir script tek bir sorumluluğa (Single Responsibility) sahiptir ve sırayla çalıştırılır:

| Sıra | Script Adı | Girdi Dosyası | Çıktı Dosyası | Öğrenci Diliyle Ne Yapıyor? |
| :---: | :--- | :--- | :--- | :--- |
| **01** | [01_extract_curated_columns.py](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/01_extract_curated_columns.py) | `marmara_1week.csv` | `marmara_columns_extracted.csv` | **Gereksiz Kolonları Atma:** Ham 2.1 GB'lık dev CSV'den gemi adı, draft vb. statik alanları atıp sadece hareket için şart olan 7 dinamik kolonu (`mmsi`, `timestamp`, `lat`, `lon`, `speed`, `course`, `heading`) ayıklar. Hiçbir satır silmez. |
| **02** | [02_physical_and_alpha_cleaning.py](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/02_physical_and_alpha_cleaning.py) | `marmara_columns_extracted.csv` | `marmara_curated_alpha.csv`<br>`temizlik_attrition_tablosu.md`<br>`delta_t_histogram.png` | **Fiziksel Kürasyon & 2D Düzlem:** Koordinatları 2D AEQD düzlemine çevirir. $V_{\max}$, ivme sınırları, tekil GPS sıçramaları ve $\alpha$-Methodu ile gürültüyü eler. Adım adım kaç satır elendiğini raporlar ve $\Delta t$ histogramını çıkarır. |
| **03** | [03_trajectory_segmentation.py](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/03_trajectory_segmentation.py) | `marmara_curated_alpha.csv`<br>`Marmara_Final_Liman_Listesi.xlsx` | `marmara_segmented_trajectories.csv`<br>`marmara_segment_summary.csv` | **Seferlere Bölme (Segmentasyon):** 41 limanın 500m daireleri, $\ge 5$ dk duruş, $\ge 30$ dk demirleme ve ampirik $\Delta t$ kopukluğu ($12\text{ dk}$) ile gemi rotasını bağımsız sefer segmentlerine ayırır. |
| **04** | [04_visualize_segments.py](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/04_visualize_segments.py) | `marmara_segmented_trajectories.csv`<br>`marmara_segment_summary.csv` | `marmara_segment_galerisi.html`<br>`segment_gorsel_*.png` | **Görselleştirme & Sunum:** 100 örnek segmenti (30 Port-to-Port, 20 Port-to-Anchor, 20 Transit vb.) haritada gösteren butonlu etkileşimli galeri ve toplantı sunumu için PNG grafikleri üretir. |
| **Yardımcı** | [filter_marmara_ports.py](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/filter_marmara_ports.py) | `WPI2019.xls` | `marmara_denizi_limanlari.xlsx` | Dünya Port İndeksi'nden (WPI) Marmara sınırındaki liman koordinatlarını çeken ilk hazırlık aracı. |
| **Yardımcı** | [veri_kalite_ve_birim_kontrol.py](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/veri_kalite_ve_birim_kontrol.py) | `marmara_columns_extracted.csv` | Konsol Raporu | Kolonların veri tiplerini, eksik satır oranlarını ve min-max birim aralıklarını denetler. |

---

## 4. Kinematik Kürasyon Kuralları ve Adım Adım Attrition Tablosu

Kürasyon aşamasında (`02_...py`) uygulanan matematiksel filtreler:

1. **Zamansal Çakışma ($T_a = T_b$, $\Delta t = 0$):** Aynı MMSI aynı saniyede iki farklı konum bildiremez.
2. **2D Öklid ile Türetilen Hız ($v_{\text{calc}}$):**
   $$v_{\text{calc}} = \left(\frac{\sqrt{\Delta x^2 + \Delta y^2}}{\Delta t}\right) \times 1.943844 \quad (\text{knot})$$
3. **A $\rightarrow$ B $\rightarrow$ C Köprü Testi (GPS Sıçraması):** B noktası aşırı mesafedeyse ancak A'dan doğrudan C'ye bağlantı fiziksel olarak makulse, yalnızca hatalı B elenir; sağlam olan C noktası silinmekten kurtarılır.
4. **Hıza Bağlı Dinamik Açısal Hız ve Yanal İvme:**
   $$\omega_{\max}(v) = \min\left(2.0^\circ/\text{sn}, \, \frac{a_{\text{lat,max}}}{v_{\text{m/s}}} \times \frac{180}{\pi}\right), \quad a_{\text{lat,max}} = 1.0\text{ m/s}^2$$
5. **Mutlak Hız ($V_{\max} = 50.0\text{ knot}$) ve Çizgisel İvme ($a_{\text{tangential,max}} = 1.0\text{ m/s}^2$):**
   $$\left|\frac{\Delta v}{\Delta t}\right| > 1.94384\text{ knot/sn} \implies \text{Hatalı}$$
6. **Veriye Dayalı Dinamik Süzgeç: $\alpha$-Yöntemi ($\alpha = 0.05$, %95 Güven Aralığı):**
   $$\Delta v_{\text{signed}} = v_{\text{calc}} - \frac{\text{SOG}_A + \text{SOG}_B}{2}$$
   Marmara verisinde ampirik sınırlar: **$[-1.036, +1.350]\text{ knot}$**. Bu aralık dışı noktalar şüpheli işaretlenir.

### 📊 Adım Adım Veri Eleme (Attrition) Tablosu

| Adım | Kural / Filtre Adı | Elenen Satır | Kalan Satır | Adım Kaybı (%) | Kümülatif Kayıp (%) | Açıklama |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **0. Ham Girdi** | Başlangıç Veri Seti | 0 | 13,968,687 | %0.00 | %0.00 | Ham çıkarılan 7 dinamik kolon. |
| **1. Format & Geçerlilik** | 9 Haneli MMSI, UTC Zaman, [-90,90] Lat | 0 | 13,968,687 | %0.00 | %0.00 | Bozuk format veya yerküre dışı kayıt yok. |
| **2. Marmara Sınırı** | IHO Sınır Kutusu ($39.9989^\circ - 41.2329^\circ\text{ N}$) | 0 | 13,968,687 | %0.00 | %0.00 | Veri seti önceden Marmara filtrelidir. |
| **3. Tam Kopya (Duplicate)** | Birebir Aynı MMSI, Zaman, Lat, Lon, SOG | 2,212,461 | 11,756,226 | %15.84 | %15.84 | Mükerrer baz istasyonu paketleri temizlendi. |
| **4. Zamansal Çakışma** | $T_a = T_b$ (Aynı Saniyede Farklı Konum) | 22,521 | - | %0.16 | - | Çelişkili saniyeler şüpheliye alındı. |
| **5. Tekil GPS Sıçraması** | A $\rightarrow$ B $\rightarrow$ C Köprü Testi | 4,692 | - | %0.03 | - | Masum C korunup ortadaki hatalı B elendi. |
| **6. Fiziksel Hız Sınırı** | $V_{\max} > 50\text{ knot}$ veya Mesafe Aşımı | 21,433 | - | %0.15 | - | 50 knot üstü fizik dışı sıçramalar. |
| **7. Yanal İvme & Dönüş** | $a_{\text{lat}} > 1.0\text{ m/s}^2$ veya $\omega > \omega_{\max}(v)$ | 501,228 | - | %3.59 | - | Fiziksel dönüş kabiliyeti aşımı. |
| **8. Çizgisel İvme Sınırı** | $a_{\text{tangential}} > 1.0\text{ m/s}^2$ (~1.94 kn/sn) | 462 | - | %0.003 | - | Motor gücü ivmelenme sınırı. |
| **9. $\alpha$-Method Süzgeci** | $\Delta v \notin [-1.04, +1.35]\text{ knot}$ (%95 Dışı) | 553,382 | - | %3.96 | - | Konum hızı ile sensör hızı uyuşmazlığı. |
| **10. Tamamlanamayan Hız** | Hız Boş/102.3 ve Konumdan Türetilemedi | 39,276 | - | %0.28 | - | 42,721 eksik hız kurtarıldı, kalanlar elendi. |
| **ÖZET BİLANÇO** | **Tüm Filtrelerin Birleşimi (OR)** | **1,107,842** | **10,648,384** | **%7.93** | **%23.77** | Tekil şüpheli satırlar temizlendi. |
| **NİHAİ TEMİZ VERİ** | **2D AEQD Koordinatlı Güvenilir Veri** | **0** | **10,648,384** | **%0.00** | **%23.77** | **Modellemeye hazır nihai veri seti.** |

---

## 5. Ampirik $\Delta t$ Dağılımı ve %98–%99 Sinyal Kopukluğu Eşiği

Birçok çalışmada sinyal kopukluğu eşiği (Time Gap Threshold) ezbere 30 veya 60 dakika seçilir. Projemizde Marmara verisindeki **10,645,033 ardışık sinyal aralığının** ampirik kümülatif dağılımı (CDF) çıkarılmıştır:

| Kantil Seviyesi | Saniye | Dakika | Yorum |
| :---: | :---: | :---: | :--- |
| **%50 (Medyan)** | 12.0 sn | 0.20 dk | Gemilerin yarısı her 12 saniyede bir sinyal göndermektedir. |
| **%75** | 31.0 sn | 0.52 dk | Verinin 3/4'ü 30 saniye altındadır. |
| **%90** | 180.0 sn | 3.00 dk | Normal seyirdeki periyodik aralık. |
| **%95** | 358.0 sn | 5.97 dk | Kısa süreli gecikmeler. |
| **%98** | **538.0 sn** | **8.97 dk (~9 dk)** | **Verinin %98'ini kapsayan ampirik eşik.** |
| **%99** | **721.0 sn** | **12.02 dk (~12 dk)** | **Verinin %99'unu kapsayan ampirik eşik.** |
| **%99.5** | 1257.0 sn | 20.95 dk | Nadir kopmalar. |
| **%99.9** | 4975.9 sn | 82.93 dk | Ciddi sinyal kesintileri / cihaz kapanmaları. |

> **Metodolojik Çıkarım:** Verideki ardışık sinyallerin **%99'u 12 dakika içinde** gelmektedir. Dolayısıyla **12 dakikayı aşan bir sessizlik**, normal bir sinyal gecikmesi değil, kesin bir **sinyal kopukluğudur (time gap)**. Segmentasyon betiğimizde eşik ampirik olarak **12.0 dakika** olarak uygulanmıştır.

---

## 6. Yörünge Segmentasyonu Stratejisi (Liman Duruşu vs. Demirleme)

[Marmara_Final_Liman_Listesi.xlsx](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/Marmara_Final_Liman_Listesi.xlsx) dosyasında 41 adet liman merkezi koordinatı tanımlıdır.

### Segment Ayrım Mantığı
1. **Liman Uğrağı / Duruşu (`PORT_STOP`):** Gemi en yakın limanın **500 metre** dairesi içindeyse, hızı $\le 0.5\text{ knot}$ (duruş) ise ve burada **en az 5 dakika** kalmışsa bu bir "Liman Uğrağı"dır.
2. **Demirleme (`ANCHOR_STOP`):** Gemi liman dairesinin dışındaysa ($d > 500\text{ m}$), hızı $\le 0.5\text{ knot}$ ise ve **en az 30 dakika** beklemişse (Ahırkapı, Tuzla, Tekirdağ açıklarında demirde bekleme) bu bir "Demirleme Olayı"dır.
3. **Seyir Segmenti (`UNDERWAY`):** Duruş ve demirleme haricindeki hareketli noktalar, aralarında **$> 12\text{ dakika}$** kopukluk olmayan ve **$\ge 10\text{ dakika}$** süren bağımsız sefer segmentlerine dönüştürülür.

### Segment Kategorileri Dağılımı (24,371 Segment)
- **`TRANSIT_OR_PARTIAL` (%51.9):** Boğazlardan Karadeniz/Ege'ye transit geçen seferler.
- **`ANCHOR_TO_ANCHOR` (%33.5):** Demirleme sahaları arası yer değiştirme manevraları.
- **`PORT_ROUNDTRIP` (%3.8):** Aynı limandan çıkıp geri dönenler (römorkör, kılavuz, yerel tekneler).
- **`PORT_DEPARTURE` & `PORT_ARRIVAL` (%5.9):** Limandan kalkıp Boğazlara gidenler veya Boğaz'dan gelip limana yanaşanlar.
- **`PORT_TO_ANCHOR` & `ANCHOR_TO_PORT` (%4.4):** Liman ile açıkta bekleme sahası arasındaki seferler.
- **`PORT_TO_PORT` (%0.4 - 91 Segment):** Bir limandan çıkıp hiç demirlemeden doğrudan başka bir limana giden net seferler.

---

## 7. Hızlı Başlangıç ve Çalıştırma Adımları (Quickstart)

Tüm analiz hattını sıfırdan çalıştırmak için Windows PowerShell terminalinde şu adımları takip edin:

```powershell
# 1. Sanal ortam veya Python ortamında gerekli kütüphaneleri yükleyin:
pip install pandas numpy pyproj matplotlib folium openpyxl

# 2. Adım 1: Ham veriden 7 dinamik hareketi kolonunu ayıklayın
python 01_extract_curated_columns.py

# 3. Adım 2: 2D Kartezyen düzlem dönüşümü, fiziksel temizlik ve Delta t analizi
python 02_physical_and_alpha_cleaning.py

# 4. Adım 3: 2D Öklid mesafesiyle Liman ve Sefer Segmentasyonu
python 03_trajectory_segmentation.py

# 5. Adım 4: 100 Örnekli Kategori Filtreli Etkileşimli Galeriyi Üretin
python 04_visualize_segments.py
```

İşlem tamamlandığında [marmara_segment_galerisi.html](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/marmara_segment_galerisi.html) dosyasını çift tıklayarak tarayıcınızda açabilir; üstteki butonlarla **Port-to-Port**, **Port-to-Anchor** veya **Transit** seferleri arasında gezinebilirsiniz.

---

## 8. Sıkça Sorulan Sorular (SSS)

### S1: Neden Haversine yerine 2D Düzlem kullandık? Hoca sorarsa ne diyeceğiz?
> *"Marmara Denizi bölgesel bir iç deniz olduğu için küresel elipsoid hesaplamaları gereksiz hesap yükü getirmekteydi. Marmara'nın ağırlık merkezine ($40.75^\circ\text{ N}, 28.50^\circ\text{ E}$) teğet Azimuthal Equidistant (AEQD) projeksiyon düzlemi tanımlayarak koordinatları metreye çevirdik. Bu düzlemde distorsiyon ihmal edilebilir düzeydedir ($< \%0.02$) ve mesafeler doğrudan Öklid metriği ile hesaplanabilmektedir."*

### S2: Alpha-Method eşiği neden negatif çıktı? (-1.036 knot ne demek?)
> *"-1.036 knot bir hız değil, **hız sapmasıdır (hata payıdır)**. $\Delta v = v_{\text{calc}} - v_{\text{reported}}$ formülünde geminin haritadaki yer değiştirmesi, gemi kadranındaki hızdan 1.036 knot daha düşük kalmış demektir (akıntıya karşı seyir veya sensör kalibrasyonu). %95 güven aralığının $[-1.04, +1.35]\text{ knot}$ çıkması, verideki hız sensörlerinin GPS konumlarıyla $\pm 1\text{ knot}$ hassasiyetle birebir tutarlı olduğunu kanıtlar."*

### S3: Sinyal kopma eşiğini neden 12 dakika aldık?
> *"Keyfi bir 30 dakika eşiği seçmek yerine, veri setimizdeki 10.6 milyon ardışık zaman farkının ($\Delta t$) ampirik dağılımını çıkardık. Verinin tam %99'unun 12 dakika içinde geldiğini tespit ettik; bu nedenle 12 dakikayı aşan boşlukları bilimsel olarak sinyal kopukluğu kabul ettik."*


---

## 9. Güncel Kararlar ve Metodoloji Değişiklikleri (Kasım 2026)

Bu bölüm, grup çalışması sürecinde alınan yeni mimari kararları ve kod güncellemelerini özetler. Repodaki tüm geliştiriciler ve yapay zeka asistanları aktif parametreler için önce bu bölümü esas almalıdır.

### 9.1. Liman Listesi v2 (41 Liman $\rightarrow$ 27 Liman + Limana Özel Yarıçap)
- Orijinal `Marmara_Final_Liman_Listesi.xlsx` dosyasına dokunulmamış, fine-tune edilmiş güncel liste **[Marmara_Liman_Listesi_v2.csv](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/Marmara_Liman_Listesi_v2.csv)** ([06_build_port_list_v2.py](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/06_build_port_list_v2.py)) olarak oluşturulmuştur.
- Her limanın kendi **`radius_m`** değeri vardır (500 m – 4000 m arası).
- İç içe/yakın dairelerde büyük limanın küçüğü yutmaması için en yakın liman seçimi **normalize mesafe (`dist_m / radius_m`)** üzerinden yapılır.
- **Birleştirilen/Kaldırılan/Eklenen Limanlar:**
  - Çanakkale kapısı dışında kalanlar (`F001–F003`), İstanbul Boğazı kapısı üstünde kalanlar (`F020–F022`) ve kara üstündeki hatalı noktalar (`F008`, `F035`) kaldırılmıştır.
  - Yakın terminaller birleştirilmiştir: `F012+F013` (Bandırma), `F016+F017` (Ambarlı), `F024+F025+F026` (Gemlik), `F027+F029` (Pendik–Tuzla), `F031+F032+F033` (Gebze–Dilovası), `F038+F039` (Derince).
  - İki yeni liman eklenmiştir: **`MRM-F042` (Marmara Adası Kuzey — Saraylar, 1000 m)** ve **`MRM-F043` (Altınova Tersaneler Bölgesi, 2500 m)**.

### 9.2. Sanal Kapılar (Virtual Gates)
Transit geçişleri ve körfez giriş-çıkışlarını yakalamak için `03_trajectory_segmentation.py` içinde 3 sanal kapı çizgisi tanımlanmıştır:
- `GATE-CANAKKALE` (Çanakkale Boğazı)
- `GATE-ISTANBUL` (İstanbul Boğazı)
- `GATE-IZMIT` (İzmit Körfezi)
Kapı geçişleri duruş gerektirmez; gemi çizgiyi kestiği an tam zaman damgası ile segment sınırı (`VIRTUAL_GATE`) olarak işaretlenir.

### 9.3. Demirleme (Anchorage) Artık Segment Kesmiyor
- Demirde bekleme (`ANCHOR_STOP`: liman dışı `SOG <= 0.5 knot` ve $\ge 30\text{ dk}$) **segmenti bölmez**; `ANCHOR_TO_ANCHOR`, `PORT_TO_ANCHOR`, `ANCHOR_TO_PORT` kategorileri kaldırılmıştır.
- Demirleme bilgisi segmentin içine **öznitelik** olarak yazılır (rota/süre bias'ını modelleyebilmek için):
  - `anchorage_wait_min`: Segment içindeki toplam demirleme süresi (dakika).
  - `anchorage_lat`, `anchorage_lon`: Segmentteki demirleme noktalarının ortalama koordinatı (demirleme yoksa `NaN`).

### 9.4. Sinyal Kopukluğu Köprüleme (Gap Bridging)
12 dakikalık ampirik kopukluk eşiği (`max_time_gap_min = 12.0`) korunmuş, ancak `12–60 dakika` arasındaki fiziksel olarak tutarlı kopuklukların gereksiz yere sefer bölmesini önlemek için köprüleme eklenmiştir:
- `max_bridge_gap_min = 60.0` (1 saat)
- `max_bridge_speed_kn = 30.0`
- Seyir devam etmişse: $|v_{\text{ima}} - \bar{v}_{\text{SOG}}| \le \max(3.0\text{ kn},\; 0.50 \times \bar{v}_{\text{SOG}})$
- İki uç da duruyorsa ($\text{SOG} \le 0.5\text{ kn}$): yer değiştirme $d \le 500\text{ m}$

### 9.5. Güncel Segment Kategorileri
`TRANSIT_OR_PARTIAL` kategorisi kaldırılmıştır. Güncel kategoriler:
- **Tam Uçtan Uca:** `PORT_TO_PORT`, `GATE_TO_GATE`, `PORT_TO_GATE`, `GATE_TO_PORT`, `PORT_ROUNDTRIP`
- **Tek Uçlu:** `PORT_DEPARTURE`, `PORT_ARRIVAL`, `GATE_DEPARTURE`, `GATE_ARRIVAL`
- **Diğer (Uçları Bağlanmayan):** `PARTIAL` (büyük çoğunluğu listede olmayan şehir içi vapur/feribot/balıkçı iskeleleri ve veri penceresi sınırındaki seferlerdir).

### 9.6. `PORT_ROUNDTRIP` İç Ayrımı (Doğal Tur vs Sınır Titremesi)
`PORT_ROUNDTRIP` kategorisindeki seferler aynı limandan çıkıp aynı limana dönen segmentlerdir. Bu segmentlerin hepsi hata değildir; `09_roundtrip_analysis.py` ile üç alt tipe ayrılır:
- **`SINIR_TITREMESI_VEYA_KISA_CIK_GIR` (~%20):** Liman dairesi dışına $\le 500\text{ m}$ taşmış (`overshoot_m <= 500`) veya süresi $< 20\text{ dk}$ olan sınırda gir-çık hareketleri (modelleme öncesi filtrelenmelidir).
- **`DOGAL_ORTA_TUR` (~%65):** Daire dışına $> 500\text{ m}$ çıkıp `20–120 dk` süren kılavuz/römorkör/servis/ada turu seferleri.
- **`UZUN_VEYA_DEMIRLI_DONUS` (~%15):** $> 120\text{ dk}$ süren veya içinde demirleme (`anchorage_wait_min > 0`) barındıran uzun dönüşler.

### 9.7. Son Güncellemeler: Mekansal Demirleme, Min 10 dk Zorunluluğu ve Kinematik Filtreler
- **Hız + Mekansal Kalış (Swinging/Drifting Anchor):** Yalnızca `SOG <= 0.5 kn` yerine, literatürdeki salınım/sürüklenme davranışı için **`SOG <= 1.5 kn` iken liman dışında $\ge 30\text{ dk}$ boyunca `500 m` salınım yarıçapı içinde kalan bloklar** da `ANCHOR_STOP` olarak işaretlenmektedir.
- **Min 10 Dakika Kuralı (Kapılar Dahil):** Sanal kapı (`VIRTUAL_GATE`) segmentlerindeki `< 10 dk` baypası kaldırılmış, tüm segmentler için `duration_min >= 10.0` zorunlu hale getirilmiştir. İstanbul Boğazı kapısının bitişiğinde kaldığı için yapay `< 10 dk` geçiş üreten `MRM-F055` (#75) çıkarılarak liman sayısı **42** olarak sabitlenmiştir.
- **Kinematik Tutarlılık Filtresi:** `detour_ratio > 2.5` (`PORT_ROUNDTRIP` hariç) ve `|mean_speed_kn - effective_speed_kn| > 5.0 kn` olan tutarsız segmentler `03_trajectory_segmentation.py` içinde doğrudan elenmektedir.
- **Regresyon Stratejisi:** Demirli (`anchorage_wait_min > 0`) ve direkt (`anchorage_wait_min == 0`) segmentler ayrı regresyon modellerinde eğitilecektir.

<<<<<<< Updated upstream
### 9.8. Segmentasyon v1 Freeze (28 Kasım 2026 — Modelleme & İnterpolasyon İçin Sabitlenen Sürüm)
> **Kesin CSV Şeması, 4 Kategori Eğitim Filtresi ve 3 Kişilik Ekip Dosya Sahipliği için:** [`DATA_CONTRACT.md`](DATA_CONTRACT.md)

- **Alpha-Method Flag'leme (`02_physical_and_alpha_cleaning.py`):** `is_alpha_outlier` satırları artık silinmiyor; `alpha_outlier_flag` ve `delta_v_signed` kolonları olarak `marmara_curated_alpha.csv` içine yazılıyor (`11,177,332` temiz nokta).
- **Liman Listesi (`43` Liman — Daire + Döndürülmüş Elips Desteği):**
  - Elips limanlar: `MRM-F043` Altınova–Taşköprü (`5400m × 2200m, 33.1°`), `MRM-F045` Büyükada (`2500m × 1350m, 85°`).
  - Adalar & Yeni Limanlar: Heybeliada (`1150m`), Burgazada (`900m`), Kınalıada (`1200m`), Kartal İskelesi (`700m`), Kadıköy/Moda (`650m`), Gemlik (`3800m`), `F053` (`1800m`); `F023` kaldırıldı.
- **Sanal Kapılar, Tampon & Yakınlık Tamamlaması (`03_trajectory_segmentation.py`):**
  - Çanakkale kapısı `+4 km` doğuya kaydırılıp karadan karaya uzatıldı + `2 km` batı tamponu + `<= 15 km` deterministik yönelim tamamlaması.
  - İstanbul kapısına `2 km` kuzey tamponu (`< 5 km` çok yakın boğaz-liman geçişleri elendi).
  - İzmit kapısı **Osmangazi Köprüsü** hattına taşındı (`starts_on_entry=False`, bitişte normal çalışır; yakınlık tamamlamasında da `starts_on_entry=False` olduğu için `GATE-IZMIT` kapısından hiçbir segment açılmaz, doğuya/körfez içine doğru açılan `137` ham yanlış segment elenir).
  - Aynı kapıdan gir-çık (`same_gate`: `2,001`) ve kapı dışı (`12,679`) segmentler elendi.
- **Hız Başlangıcı & Köprüleme:** Liman dairesi içinde yalnızca düşük hızlı duruş noktaları `PORT_STOP` sayılıyor; segment hızın başladığı ilk noktadan başlıyor. Açık deniz ana trafik koridoru `180 dk`'ya kadar, demirde/duruşta yerinde kalış (`<= 500 m`) ise **süre sınırı olmadan** köprüleniyor (`96,398 / 109,566` = %88.0).
- **Süreler & Görselleştirme:** `pure_sailing_min`, `starts_at_anchorage`, `ends_at_anchorage`, `marginal_visit_count`, `marginal_visit_min` eklendi; [marmara_segment_galerisi.html](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/marmara_segment_galerisi.html) (rastgele 100 örnek) ve [partial_segmentler_isi_haritasi.html](file:///c:/Users/Lenovo/Desktop/BITIRME%20SON/partial_segmentler_isi_haritasi.html) (uydu üzerinde Giriş/Çıkış Gap + opsiyonel `PORT_ROUNDTRIP`) üretildi.
- **Segmentasyon v1 Freeze Bilançosu (`12,642` segment, `1,823` MMSI):**
  - **Eğitim Seti (4 Tam Uçtan Uca Kategori — `7,007` segment, %55.4):** `PORT_TO_PORT`: **5,178 (%41.0)**, `PORT_TO_GATE`: **769 (%6.1)**, `GATE_TO_PORT`: **576 (%4.6)**, `GATE_TO_GATE`: **484 (%3.8)**.
  - **Eğitim Dışı Bırakılanlar (`5,635` segment, %44.6):** `PORT_ROUNDTRIP`: **2,814 (%22.3)**, `PORT_DEPARTURE`: **882 (%7.0)**, `PORT_ARRIVAL`: **874 (%6.9)**, `PARTIAL`: **485 (%3.8)**, `GATE_ARRIVAL`: **296 (%2.3)**, `GATE_DEPARTURE`: **284 (%2.2)**.
=======
### 9.8. Segmentasyon Sonrası Lineer İnterpolasyon ve Nokta Kaynağı
- **Betik:** `12_interpolate_segments.py`, `03` çıktısını okuyarak ayrı bir
  `marmara_interpolated_trajectories.csv` dosyası ve `interpolasyon_ozeti.json` üretir.
- Her `mmsi + segment_id` grubu ayrı işlenir. Gerçek ölçümlerin tamamı korunur;
  segmentin ilk ölçümünden başlayan **60 saniyelik** ızgaranın eksik noktaları,
  ardışık ölçümler arasındaki boşluk **en fazla 3 dakika** ise hesaplanır.
  Üç dakika doğrulanmayı bekleyen, komuttan değiştirilebilir başlangıç ayarıdır;
  segmentasyondaki 12 dakika ve köprülemedeki 60 dakika sınırlarından bağımsızdır.
- Konum interpolasyonu Marmara AEQD `x_m/y_m` düzleminde yapılır. Her nokta
  `point_source=GERÇEK / İNTERPOLASYON` ve `is_interpolated=0 / 1` ile etiketlenir.
  `GERÇEK`, bu aşamaya gelen ölçüm kaydını belirtir; önceki temizlikte hız gibi
  alanların tamamlanmış olabileceği gerçeğini değiştirmez.
- Dosya, gerçek kayıtlar ile eklenen ızgara noktalarının birleşimidir.
  Yalnızca düzenli örnekleri almak için `is_regular_sample == 1` seçilir.
  Uzun boşluklar ve bilinen `point_state` değişimleri doldurulmaz;
  `interpolation_block_id` ile bu sınırlar izlenir, orijinal segment kimliği korunur.
- `03` betiği artık `point_state` alanını nokta çıktısına da yazar. Eski CSV'ler
  bu alan olmadan işlenebilir, ancak durum geçişi kontrolü için yeni çıktı gerekir.
  Demirleme noktaları, bekleme süreleri ve segment özetleri değiştirilmez.
- Bu adım çevrimdışı veri hazırlığıdır. `source_start_time_utc`,
  `source_end_time_utc`, `source_gap_sec` alanları ara noktanın kaynağını saklar.
  Canlı ETA değerlendirmesinde tahmin anından sonraki kaynak ölçümleri kullanılamaz.
  Eğitim/test ayrımı sefer düzeyinde yapılır; üretilmiş noktalar bağımsız yeni
  gözlemler veya değerlendirmede gerçek konum etiketleri sayılmaz.

### 9.9. 3 ve 12 Dakikalık İnterpolasyon Sürümlerini Karşılaştırma
- `python 12_interpolate_segments.py --compare`, aynı girdi seferlerini tek
  geçişte okuyup `interpolation_comparison/marmara_interpolated_3min.csv` ve
  `marmara_interpolated_12min.csv` üretir. İki sürümde örnekleme **60 saniye**dir;
  değişen parametre yalnızca doldurulabilecek en uzun boşluktur.
- Ortak `segment_split.csv` ve noktalardaki `dataset_split` alanı, aynı seferin
  iki sürümde de aynı eğitim/doğrulama/test kümesinde kalmasını sağlar.
  Varsayılan ayrım `seed=42` ile sefer kimliğinin sabit hash değerinden yaklaşık
  **%70 eğitim / %15 doğrulama / %15 test** olarak yapılır. Bu, zaman veya gemi
  bazında holdout değildir. `interpolation_comparison_summary.json` sayıları saklar.
- Aynı model mimarisi ve ayarları iki girdiyle ayrı eğitilir. Demirli ve direkt
  modeller ayrı tutulur. Eşik seçimi doğrulama kümesinde yapılır; test son
  değerlendirmeye ayrılır. Bu betikler bir model mimarisi seçmez veya eğitmez.
- `13_compare_eta_predictions.py`, `mmsi, segment_id, predicted_duration_min`
  kolonlarına sahip iki model çıktısını aynı doğrulama/test seferlerinde ölçer.
  Gerçek toplam segment süresi orijinal `marmara_segment_summary.csv` dosyasından
  alınır; hedef interpolasyon noktalarından üretilmez. Eksik/fazla/yinelenen
  seferler kabul edilmez; genel, direkt ve demirli MAE (dakika) ayrı raporlanır.
  Kısmi segmentlerin süresi gerçek liman ETA'sı sayılmaz; tamamlanmış sefer
  deneyinde ortak manifest iki model için aynı uygun seferlerle filtrelenmelidir.

### 9.10. MMSI Bazında Gemi Uzunluğu Tablosu

- `14_fetch_vessel_lengths.py`, ham CSV'deki MMSI'leri ve mevcut statik boy
  alanlarını ayrı `vessel_lengths` çıktılarında birleştirir. Orijinal AIS,
  liman listeleri ve segmentasyon çıktıları değiştirilmez.
- Ham `length` alanı tercih edilir; gemi için tamamen eksikse geçerli
  `to_bow + to_stern` ölçüleri kullanılır. Sıfır/eksik boylar doldurulmaz.
  Pozitif ölçüler arasında en sık boyun payı varsayılan en az %90 olmalıdır;
  uyuşmazlıklar ve birden fazla IMO bildiren MMSI'ler kontrole ayrılır.
- İsteğe bağlı `--fetch`, VesselFinder'ın ücretli resmî API'sinden MMSI ile
  AIS + Master verisi ister; API anahtarı ortam değişkenindedir. Öncelik
  Master LOA'dadır; AIS `A+B` kullanımı ayrı etiketlenir. Güncel IMO, ham IMO
  ile uyuşmazsa uzunluk aktarılmaz. Güncel kayıt, tarihsel kimlik teyidi sayılmaz.
- `--verified-csv`, kaynak URL'si ve kontrol zamanı bulunan manuel web
  kontrollerini aktarır. Bunlar API sonuçlarıyla aynı etiket altında sunulmaz.
- İlk çalıştırmada 13.968.687 satırdan **3.373 MMSI** çıkarılmış, yalnızca
  **4 geminin ham uzunluğu** bulunmuştur. VesselFinder'da ayrıca 3 örnek gemi
  kontrol edilmiştir. API anahtarı olmadığı için toplu dış kaynak taraması
  yapılmamıştır; bu liste tamamlanmış bir gemi uzunluğu veri seti değildir.

### 9.11. MMSI Listesinin VesselFinder Web Taraması

- Kullanıcının her MMSI'yi web sitesinde arama isteği için
  `15_fetch_vesselfinder_web_lengths.py` eklendi. `14` ile çıkarılan 3.373
  benzersiz MMSI, açık arama ve gemi detay sayfaları üzerinden işlenir.
- Detay sayfasındaki MMSI tam eşleşmeden uzunluk aktarılmaz. Hizmette olma
  filtresi kapatılarak eski gemiler de aranır. `LOA` ve `AIS_LENGTH_BEAM`
  alanları ayrı etiketlenir; bulunamayan numara ve eksik uzunluk ayrılır.
- Her sonuç kaynak URL'si ve kontrol zamanıyla ayrı web çıktı dosyalarına
  yazılır. Kesilen tarama tamamlanmış kayıtları yeniden sorgulamadan sürer.
  Erişim engelinde durur; engel aşma veya CAPTCHA çözme uygulanmaz.
- Bu çıktı güncel web kaydıdır. Ham AIS'de IMO/ad yoksa tarihsel gemi
  kimliğinin ayrıca teyit edilmediği dikkate alınmalıdır.
- Tarama dört iş parçacığıyla eşzamanlı çalışır; ortak istek aralığı varsayılan
  0,5 saniyedir. Erişim engeli diğer iş parçacıklarına da bildirilir ve yeni
  istek gönderilmez. Tamamlanan satırlar tek yazıcı tarafından kaydedilir.
- 28 Kasım 2026'daki ilk web taramasında 253 MMSI denenmiştir: 154 boy
  bulunmuş, 88 numara sitede bulunamamış, 5 kayıtta boy bulunmamış, 6 sorgu
  bağlantı zaman aşımına uğramıştır. 3.120 MMSI henüz sorgulanmamıştır.
  Son bağlantı denemeleri TCP bağlantı zaman aşımı verdiği için tüm listenin
  taraması tamamlanamamıştır. Bulunamayan gemi ile ağ hatası karıştırılmaz.

### 9.12. VesselFinder İndeks Kopyaları ve Son Birleştirme

- Canlı site hem HTTP istemcisinde hem normal tarayıcıda bağlantı zaman aşımı
  vermiş, aynı anda ITU sitesine erişim çalışmıştır. Bu nedenle canlı ölçülere ek
  olarak Codex web aramasıyla VesselFinder gemi sayfalarının indeks kopyaları
  sorgulanmıştır. Başka bir gemi veri sağlayıcısına ait ölçüler kullanılmamıştır.
- Her ölçü tam MMSI eşleşmesiyle çıkarılmıştır. Sorgular tekli veya küçük MMSI
  gruplarıyla yapılmış; kaynak URL'si, tarama yaşı ve erişim yöntemi saklanmıştır.
  Toplu aramanın sonuç sınırı kontrol edilerek son turda grup başına en fazla
  üç MMSI kullanılmıştır. Kaynakta sonuçsuz görünen 20 örnek tekli sorguyla da
  kontrol edilmiş, bu örneklerde ek ölçü bulunmamıştır.
- `16_merge_vesselfinder_index.py`, indeks sonuçlarını canlı web sonuçlarıyla
  birleştirir. Canlı ölçüye öncelik verilir. `DIRECT_WEB` ve `SEARCH_INDEX`
  ayrıdır; indeks kopyası güncel canlı sorgu olarak sunulmaz. İndeksten boy
  alınamaması, geminin canlı sitede bulunmadığını kanıtlamaz.
- **Nihai sorgu kapsamı: 3.373 / 3.373 MMSI.** 1.249 MMSI için pozitif boy
  alınmıştır: 154 canlı web, 1.095 indeks kopyası. Boyların 927'si `LOA`,
  322'si `AIS_LENGTH_BEAM` türündedir. 2.124 MMSI için boy doğrulanamamıştır;
  bu alanlar boş bırakılmıştır. Bütün gemilerin uzunluğu bulunmuş değildir.
- Son dosyalar `vessel_lengths/mmsi_uzunluk_sonuc.csv` (tüm liste),
  `eslesen_gemi_uzunluklari.csv` (1.249 eşleşme), `cozulemeyen_mmsi.csv`
  (2.124 doğrulanamayan boy) ve `birlesik_uzunluk_ozeti.json` dosyalarıdır.
  `index_batches` dizini kaynaklı ölçüleri ve gönderilen MMSI sorgularını saklar.
  2024 veri dönemindeki tarihsel gemi kimliği ayrıca teyit edilmiş değildir.
>>>>>>> Stashed changes
