# Marmara AIS Segmentasyon İyileştirme Planı (v8 Yol Haritası)

> **Amaç:** Mevcut segmentasyon hattındaki (`02_physical_and_alpha_cleaning.py`, `03_trajectory_segmentation.py`, `04_visualize_segments.py`) 9 temel sorunu kontrollü, ölçülebilir ve fazlara bölünmüş şekilde çözmek.  
> **Ekip Kuralı (3 Kişi + AI Senkronizasyonu):** Her faz tamamlandığında ilgili kutucuk `[x]` yapılır, değişen parametreler ve metrikler bu dosyaya + `PROJE_ORTAK_DOKUMAN.md` Bölüm 9'a işlenir. Böylece Git pull yapan herkesin AI asistanı güncel durumu tek seferde görür.

---

## Faz Özeti ve Uygulama Sırası

Bağımlılık sırasına göre **5 Faz** önerilmektedir (önce veri kalitesi ve coğrafi sınır, sonra segmentasyon mantığı, sonra görselleştirme/teşhis, en son gemi tipi zenginleştirme):

| Faz | Kapsam | Etkilenen Dosyalar | Durum |
| :--- | :--- | :--- | :---: |
| **Faz 1** | Alpha-Method'u silme yerine **flag'leme** + Boğaz dışı segmentleri eleme | `02_physical_and_alpha_cleaning.py`, `03_trajectory_segmentation.py` | `[x]` |
| **Faz 2** | Gate/Port kaçırma bug'ları + **Hız başlangıcından segment başlatma** + Demirleme (anchorage) sonlanma/bölme düzeltmesi | `03_trajectory_segmentation.py` | `[x]` |
| **Faz 3** | HTML süre hesabı düzeltmesi (Toplam / Net Seyir / Demirleme) | `03_trajectory_segmentation.py`, `04_visualize_segments.py` | `[x]` |
| **Faz 4** | `PARTIAL` segmentler için ısı haritası & kök neden ayıklaması + marjinal duruş kararı | `13_partial_segments_heatmap_and_audit.py` (yeni), `partial_segmentler_isi_haritasi.html` | `[x]` |
| **Faz 5** | MMSI'dan gemi tipi/boyu zenginleştirme + gemi tipine göre durma koşulu | `14_enrich_vessel_metadata.py` (planlandı), `03_trajectory_segmentation.py` | `[ ]` |

### Faz 1–4 Uygulama Sonuç Özeti (28 Kasım 2026 — v8.2 Final)
- **Temiz AIS Noktası:** `11,177,332` (`553,382` Alpha-Method noktası artık silinmiyor, `alpha_outlier_flag=True` olarak korunuyor).
- **Liman Listesi (`43` Liman):** Büyükada (`2300m`), Heybeliada (`1500m`), Burgazada (`1300m`), Kınalıada (`1200m`), Kadıköy/Moda (`650m`), Gemlik (`3800m`), Altınova–Taşköprü (`F030+F043` çift-daire), `F053` (`1800m`) güncellendi; `F023` kaldırıldı.
- **Sanal Kapılar & Tampon:** Çanakkale `+4 km` doğuya kaydırıldı + `2 km` dış tampon; İstanbul `2 km` kuzey tamponu; İzmit kapısı **Osmangazi Köprüsü** hattına taşındı. Kapı yakınlık tamamlaması (Boğaz `<= 4 km`, İzmit `<= 2 km`) ile **`4,051`** açık uç kapılara bağlandı.
- **Sınırsız Demirleme Köprüleme:** Demirde/duruşta yerinde kalış (`<= 500 m`) için süre sınırı kaldırıldı (`95,982 / 109,566` = %87.6 kopukluk köprülendi).
- **Toplam Geçerli Segment:** `14,491` (`2,016` benzersiz MMSI) — `PORT_TO_PORT`: **4,391 (%30.3)**, `PORT_ROUNDTRIP`: **3,017 (%20.8)**, `GATE_TO_GATE`: **1,924 (%13.3)**, `PORT↔GATE`: **1,621 (%11.2)**, `PORT_DEP/ARR`: **2,020 (%13.9)**, `PARTIAL`: **741 (%5.1)**.
- **HTML & Isı Haritası:** `marmara_segment_galerisi.html` tamamen rastgele 100 örnek ve güncel 43 limanla; `partial_segmentler_isi_haritasi.html` uydu haritası üzerinde Giriş/Çıkış Gap + opsiyonel `PORT_ROUNDTRIP` katmanlarıyla güncellendi.

---

## Faz 1: Veri Bütünlüğü ve Coğrafi Sınır

### 1.1. Alpha-Method: Silme Yerine Flag'leme
- **Mevcut Sorun (`02_physical_and_alpha_cleaning.py`):** `is_alpha_outlier` maskesi `is_suspicious` birleşimine dahil edildiği için ~553 bin nokta doğrudan siliniyor. Bu durum akıntılı/yoğun bölgelerde (özellikle Boğazlar) sinyal sürekliliğini bozuyor ve yapay kopukluklara yol açıyor.
- **Yapılacak Değişiklik:**
  - `is_alpha_outlier` maskesini `is_suspicious` (silme) koşulundan çıkar.
  - Çıktı CSV'sine (`marmara_curated_alpha.csv`) `alpha_outlier_flag` (bool) ve `delta_v_signed` (float) kolonlarını ekle.
  - Attrition tablosunda Alpha-Method'u "Silinen" değil **"İşaretlenen (Flagged)"** satırı olarak raporla.
- **Doğrulama:** Temiz nokta sayısı ~553 bin artmalı; Boğaz bölgelerindeki yapay gap sayısı düşmeli.

### 1.2. Boğaz Kapılarının Dışında Kalan Segmentlerin Atılması
- **Mevcut Sorun (`03_trajectory_segmentation.py`):** `MARMARA_BOUNDS` dikdörtgeni İstanbul Boğazı'nın kuzeyini (Karadeniz) ve Çanakkale Boğazı'nın batısını (Ege) da kapsadığı için kapıların dış tarafında kalan segmentler özete dahil oluyor.
- **Yapılacak Değişiklik:**
  - `GATE-ISTANBUL` ve `GATE-CANAKKALE` çizgilerinin `gate_side` tanımını kullanarak Marmara içi / dışı kontrolü ekle.
  - Tamamı veya orta noktası kapıların **dış tarafında** (İstanbul kuzeyi / Çanakkale batısı) kalan segmentleri ele; elenen segment sayısını `segmentasyon_ozeti.json` içine yaz.
- **Doğrulama:** Haritada İstanbul kapısının kuzeyinde ve Çanakkale kapısının batısında tek bir segment kalmamalı.

---

## Faz 2: Segmentasyon Çekirdek Mantığı Düzeltmeleri

### 2.1. Gate ve Port Çıkışlarının Kaçırılması
- **Mevcut Sorunlar (`03_trajectory_segmentation.py`):**
  1. **Gap-bridging uyumsuzluğu (Satır 591–592):** `has_prev_same_ship` ve `has_next_same_ship` kontrolleri `<= max_gap_sec` (12 dk) kullanıyor. Oysa `12–60 dk` arası köprülenen (`is_time_gap == False`) bir port çıkışında bu kontrol `False` dönüyor ve liman çıkışı kaçırılarak `PARTIAL` oluyor.
  2. **Kapı geçişinde gap etkisi (Satır 123, 174):** `find_virtual_gate_crossings` içinde `~is_time_gap[1:]` yüzünden tam kapı üstünde kopukluk varsa geçiş yakalanmıyor; ayrıca `.drop_duplicates(subset="idx", keep=False)` çakışan olayların ikisini de siliyor.
- **Yapılacak Değişiklik:**
  - `has_prev_same_ship` ve `has_next_same_ship` kontrollerini `~is_time_gap[start_indices]` / `~is_time_gap[end_indices + 1]` ile hizala.
  - Kapı çizgilerinin boğaz genişliğini tam kestiğini doğrula; köprülenmiş geçişleri kapsayacak şekilde kapı kesişim testini güncelle.

### 2.2. Port Çıkışlarında Hızın Başladığı Noktayı Başlangıç Alma
- **Mevcut Sorun (`03_trajectory_segmentation.py`):** `is_port_dwell`, gemi liman dairesi içinde olduğu sürece tüm bloğu `PORT_STOP` sayıyor. Bu yüzden gemi rıhtımdan kalkıp hızlansa bile liman dairesinden çıkana kadar segment başlamıyor (veya büyük yarıçaplı limanlarda 2–4 km'lik gerçek kalkış süresi kayboluyor).
- **Yapılacak Değişiklik:**
  - Liman dairesi içindeki gerçek duruş bloğunu (`SOG <= stop_speed_knots`) hareketli kısımdan ayır.
  - **Kalkış anı:** Duruş bloğu bittikten sonra geminin hızlanmaya başladığı ilk nokta (`SOG > stop_speed_knots`).
  - **Varış anı:** Varış liman dairesi içinde geminin durduğu ilk nokta (`SOG <= stop_speed_knots`).
  - `origin_type = PORT` etiketi yine önceki duruş bloğundan veya daire içinden gelsin, ama `start_time_utc` ve ilk koordinat hareketin başladığı nokta olsun.

### 2.3. Demirleme (Anchorage) Bölünme ve Sonlanma Tutarsızlığı
- **Mevcut Sorun (`03_trajectory_segmentation.py`):** Demirleme (`ANCHOR_STOP`) doğrudan segment kesmiyor, ancak demirde beklerken `> 60 dk` AIS sessizliği olursa `is_time_gap = True` oluyor ve segment **demirleme alanında sona eriyor** (veya başlıyor).
- **Yapılacak Değişiklik:**
  - Demirde bekleme sırasında konum yer değiştirmesi `<= 500 m` ise gap bridging üst sınırını demirleme için genişlet (örn. 6–12 saat) veya `starts_at_anchorage` / `ends_at_anchorage` bayraklarını `marmara_segment_summary.csv` içine ekleyerek şeffafça ayrıştır.

---

## Faz 3: HTML Galeri ve Süre Hesabı Düzeltmesi

- **Mevcut Sorunlar (`03_trajectory_segmentation.py` & `04_visualize_segments.py`):**
  - `anchor_dt_sec` hesabı, bir `ANCHOR_STOP` bloğunun ilk noktasındaki `dt_sec`'i (önceki `UNDERWAY` noktadan gelen farkı) yanlışlıkla demirleme süresine katabiliyor.
  - HTML galeride (`04_visualize_segments.py`) `duration_min` değeri **"Seyir Süresi"** etiketiyle gösteriliyor; oysa bu değer **Toplam Süre (Seyir + Demir)**! Net seyir süresi hiç gösterilmiyor.
- **Yapılacak Değişiklik:**
  - `03_trajectory_segmentation.py`: `anchorage_wait_min` hesabını yalnızca aynı `anchor_run` içindeki ardışık noktalar arası `dt` toplamı olacak şekilde düzelt (`anchorage_wait_min <= duration_min` garantisi).
  - `marmara_segment_summary.csv` içine **`pure_sailing_min = duration_min - anchorage_wait_min`** kolonunu ekle.
  - `04_visualize_segments.py`: Kartta 3 satır ayrı ve net gösterilsin: **Toplam Süre**, **Net Seyir Süresi**, **Demirde Bekleme**.

---

## Faz 4: `PARTIAL` Segmentler Isı Haritası ve Marjinal Duruş Kararı

- **Amaç:** `PARTIAL` (ve tek uçlu `DEPARTURE`/`ARRIVAL`) segmentlerin neden oluştuğunu görsel ve sayısal olarak ayıklamak.
- **Yapılacaklar (`13_partial_segments_heatmap_and_audit.py`):**
  1. `PARTIAL` segmentlerin **başlangıç** ve **bitiş** noktaları için ayrı katmanlı Folium **Isı Haritası (HeatMap)** üret (`partial_segmentler_isi_haritasi.html`).
  2. Her `PARTIAL` segmenti kök nedenine göre sınıflandır:
     - Veri penceresi başı/sonu kesilmesi (1 haftalık verinin ilk/son dilimi)
     - Bilinen liman dışı marjinal duruş kümesi (küçük iskele, balıkçı barınağı, marina)
     - Açık denizde sinyal kopukluğu (kör nokta / `> 60 dk` gap)
     - Demirleme sahasında sonlanma
  3. **Karar:** Yoğun ve anlamlı iskele/terminaller `Marmara_Liman_Listesi_v2.csv` içine eklenir; küçük/marjinal balıkçı/tekne duruşları ayrı etiketlenerek ETA modellemesinden dışlanır.

---

## Faz 5: MMSI Gemi Tipi/Boyu Zenginleştirme ve Dinamik Durma Koşulu (TA Önerisi)

- **Gerekçe:** Şehir hatları / hızlı feribotlar (2–3 dk iskele duruşu) ile büyük yük/tanker gemilerinin durma hızı ve süresi çok farklıdır. Mevcut sabit `min_port_stop_min = 5.0 dk` ve `stop_speed_knots = 0.5 kn` kuralı hızlı feribotları/vapurları kaçırabilir.
- **Yapılacaklar:**
  1. **Adım 5.1 (Ön Kontrol):** Ham `marmara_1week.csv` dosyasında `ship_type`, `length`, `vessel_name` vb. statik kolonların olup olmadığını kontrol et.
  2. **Adım 5.2 (Metadata Toplama — `14_enrich_vessel_metadata.py`):** Eksik MMSI'lar için önbellekli (`vessel_metadata_mmsi.csv`) bir zenginleştirme betiği ile gemi tipi ve boyunu çek; her MMSI'yı 5 ana sınıfa eşle:
     - `CARGO_TANKER` (Yük / Tanker)
     - `PASSENGER_FERRY` (Vapur / Şehir Hatları)
     - `HSC_FAST_FERRY` (Hızlı Feribot / Deniz Otobüsü)
     - `TUG_PILOT_SERVICE` (Römorkör / Kılavuz)
     - `FISHING_PLEASURE_OTHER` (Balıkçı / Yat / Diğer)
  3. **Adım 5.3 (Sınıfa Özel Durma Koşulları):** `03_trajectory_segmentation.py` içinde gemi sınıfına göre parametrik `stop_speed_knots` ve `min_port_stop_min` uygula (örn. Feribot/HSC: `1.5–2.0 dk`, `1.0 kn`; Yük/Tanker: `5.0 dk`, `0.5 kn`). Ayrıca modelleme için gemi tipine göre filtreleme kolonu (`vessel_class`, `length_m`) ekle.

---

## Ekip & AI Senkronizasyon Kontrol Listesi

Her faz bitiminde (commit öncesi):
1. Bu dosyadaki ilgili fazın durumunu `[x]` yap ve tarih + kısa sonuç metriği ekle.
2. `PROJE_ORTAK_DOKUMAN.md` Bölüm 9'u ve `AGENTS.md` özet kurallarını güncelle.
3. Kod değiştiyse `/graphify . --update` ile bilgi grafını güncel tut.
