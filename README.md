# 🚢 Marmara Denizi AIS Veri Hattı, Kinematik Kürasyon ve Yörünge Segmentasyonu

Bu depo, Marmara Denizi ve Türk Boğazları bölgesindeki 1 haftalık ham AIS (Otomatik Tanımlama Sistemi) verilerini işleyen, fiziksel & kinematik filtrelerden geçiren, 2D Kartezyen düzlemde modelleyen ve liman/sefer segmentasyonu yapan uçtan uca veri hattını (pipeline) içerir.

> 📖 **Grup Çalışması Kapsamlı Dokümanı:** Tüm matematiksel formüller, metodolojik açıklamalar ve sunum savunma notları için [PROJE_ORTAK_DOKUMAN.md](PROJE_ORTAK_DOKUMAN.md) dosyasını inceleyin.

---

## 🛠️ Hızlı Kurulum

Gerekli Python paketlerini yükleyin:
```bash
pip install pandas numpy pyproj matplotlib folium openpyxl
```

---

## 🚀 Çalıştırma Sırası (Pipeline)

Temel veri hattını ve segmentasyon sonrası ML hazırlığını terminalden çalıştırın:

```bash
# Adım 1: Ham AIS dosyasından 7 temel dinamik hareketi kolonunu ayıkla
python 01_extract_curated_columns.py

# Adım 2: 2D AEQD Kartezyen düzlem dönüşümü, kinematik kürasyon, attrition tablosu ve Delta t analizi
python 02_physical_and_alpha_cleaning.py

# Adım 3: 2D Öklid mesafesiyle 42 liman tabanlı sefer segmentasyonu
python 03_trajectory_segmentation.py

# Adım 4: 100 örnekli kategori filtreli etkileşimli harita galerisini oluştur
python 04_visualize_segments.py

# ML hazırlığı (03 çıktısı üzerinde): karşılaştırılacak 3 ve 12 dk sürümlerini hazırla
python 12_interpolate_segments.py --compare
```

---

## 📁 Betikler ve Dosya Yapısı

| Dosya | Açıklama |
| :--- | :--- |
| `01_extract_curated_columns.py` | Ham 2.1 GB CSV'den 7 dinamik kolonu (`mmsi`, `timestamp`, `lat`, `lon`, `speed`, `course`, `heading`) süzer. |
| `02_physical_and_alpha_cleaning.py` | WGS84 $\rightarrow$ 2D AEQD Kartezyen dönüşümü, $V_{\max}=50\text{ kn}$, yanal/çizgisel ivme, tekil GPS sıçraması, $\alpha$-Methodu ile temizlik yapar; `temizlik_attrition_tablosu.md` ve `delta_t_histogram.png` üretir. |
| `03_trajectory_segmentation.py` | 42 limanın özel yarıçapları, liman duruşları, sanal kapılar ve köprülenemeyen sinyal boşluklarıyla seferleri ayırır; demirlemeyi sefer özniteliği olarak saklar. |
| `04_visualize_segments.py` | 100 seçkin segment örneği (Port-to-Port, Port-to-Anchor, Transit vb.) için butonlu ve filtreli etkileşimli HTML haritası (`marmara_segment_galerisi.html`) üretir. |
| `12_interpolate_segments.py` | Segmentlere bir dakikalık ara konumlar ekler; gerçek ve hesaplanan noktaları etiketler, uzun boşlukları korur. |
| `13_compare_eta_predictions.py` | İki girdi sürümüyle eğitilen modellerin aynı seferlere ait süre tahminlerini orijinal sürelerle karşılaştırır; dakika cinsinden MAE üretir. |
| `PROJE_ORTAK_DOKUMAN.md` | Projenin grup arkadaşları için hazırlanmış kapsamlı, öğrenci dostu metodoloji ve formül dokümanı. |
| `Marmara_Final_Liman_Listesi.xlsx`| Marmara Denizi ve Boğazlar'daki 41 resmi liman ve iskele koordinatı. |
| `marmara_segment_galerisi.html` | Tarayıcıda açılabilen, harita katmanları çalışan, hız grafikli görsel galeri. |
| `temizlik_attrition_tablosu.md` | Her temizleme adımında kaç satır elendiğini gösteren bilimsel eleme tablosu. |
| `delta_t_histogram.png` | Ardışık sinyaller arası sürenin histogramı ve %98-%99 eşik grafiği. |

## Segmentasyon Sonrası İnterpolasyon

`12_interpolate_segments.py`, `marmara_segmented_trajectories.csv` dosyasını okuyup
`marmara_interpolated_trajectories.csv` ve `interpolasyon_ozeti.json` üretir.
Varsayılan örnekleme aralığı **60 saniye**, doldurulabilecek en uzun ölçüm aralığı
**3 dakika**dır. Üç dakika başlangıç ayarıdır; doğrulama verisiyle değerlendirilmelidir.

- Gerçek noktaların tamamı korunur: `point_source=GERÇEK`, `is_interpolated=0`.
- Eklenen noktalar: `point_source=İNTERPOLASYON`, `is_interpolated=1`.
- `is_regular_sample=1`, segmentin ilk ölçümünden başlayan 60 saniyelik ızgaradaki
  noktaları seçer. Dosyanın bütünü, ızgara dışındaki gerçek kayıtları da içerir.
- Konumlar `x_m/y_m` üzerinde hesaplanıp enlem/boylama geri dönüştürülür.
  SOG kısa aralıklarda doğrusal, yön açıları en kısa açı farkıyla hesaplanır.
  Geçersiz/eksik hız ve yönlerden yeni değer üretilmez; yeni noktanın en yakın
  liman bilgisi hesaplanmadığı için boş kalır.
- Uzun boşluklara nokta eklenmez. `interpolation_block_id`, aynı segment içindeki
  kesintisiz kullanılabilecek blokları ayırır. Dakikalık satırlarda eksik zamanlar
  bulunabilir; farklı blokları kesintisiz bir model penceresinde birleştirmeyin.
- Demirleme silinmez; sefer özeti ve demirli/demirsiz model ayrımı korunur.
  Güncel `03` çıktısındaki `point_state` sayesinde durum değişimleri arasında da
  nokta eklenmez. Eski CSV'de bu alan yoksa durum geçişleri kontrol edilemez;
  bu kontrol için `03` betiğini yeniden çalıştırın.
- `source_start_time_utc`, `source_end_time_utc` ve `source_gap_sec`, hesaplanan
  noktanın dayandığı iki ölçümü belirtir. Canlı ETA girdilerinde hem `timestamp`
  hem `source_end_time_utc` tahmin anına kadar olmalıdır. Seferleri eğitim/test
  kümelerine ayırın; aynı seferin gerçek ve üretilmiş noktalarını farklı kümelere dağıtmayın.

Parametreleri değiştirmek için:

```bash
python 12_interpolate_segments.py --interval-sec 60 --max-interpolation-gap-min 5
```

### 3 ve 12 Dakikalık Girdileri Birlikte Hazırlama

```bash
python 12_interpolate_segments.py --compare
```

Bu komut girdiyi tek geçişte okuyup `interpolation_comparison` klasöründe şunları üretir:

- `marmara_interpolated_3min.csv`: en fazla 3 dakikalık boşluklar doldurulur.
- `marmara_interpolated_12min.csv`: en fazla 12 dakikalık boşluklar doldurulur.
- `segment_split.csv`: her iki sürümün ortak sefer düzeyindeki eğitim/doğrulama/test ayrımı.
- `interpolation_comparison_summary.json`: parametreler ve nokta/sefer sayıları.

Her iki sürümde örnekleme aralığı **60 saniye**, gerçek kayıtlar ve seferler aynıdır.
`point_source`, `is_interpolated` ve diğer kaynak alanları korunur. `dataset_split`
kolonu `train`, `validation` veya `test` değerini alır; aynı seferin bütün noktaları
aynı kümede kalır. Ayrım `--seed 42` ile sabittir ve hash üzerinden yaklaşık
**%70/%15/%15** oranlarını kullanır; zaman sıralı veya gemi bazında ayrım değildir.
Yeni gemilere/genişleyen zaman penceresine genelleme deneyleri için ayrıca uygun
ayrım tasarlanmalıdır. Demirli ve direkt seferlerin ayrı model stratejisi devam eder.

İki sürümle aynı model ayarlarını kullanarak modelleri ayrı ayrı eğitin.
İnterpolasyon sınırını **validation** hatasıyla seçin; **test** kümesini son
değerlendirmeye saklayın. Model pencerelerine yalnızca tahmin anına kadar ulaşmış
kaynak ölçümleri alın; `interpolation_block_id` sınırlarını koruyun.

### Model Tahminlerini MAE ile Karşılaştırma

Depoda henüz bir ETA eğitim modeli yoktur. `13_compare_eta_predictions.py`
mevcut modellerden alınan **sefer başına tek toplam süre tahminini** karşılaştırır;
kayan pencereler için kalan süre metriği hesaplamaz. Her modelin tahmin dosyası
şu kolonları içermelidir:

```text
mmsi,segment_id,predicted_duration_min
271000001,17,42.5
```

Her iki dosya da ortak `segment_split.csv` içindeki **validation seferlerinin
tamamını ve yalnızca onları** kapsamalıdır. Eksik, fazla veya yinelenen seferler
reddedilir. Gerçek süreler `marmara_segment_summary.csv` dosyasından alınır.
Özetteki süre, kısmi segmentlerde gözlenen parçanın süresidir; limana gerçek
varış ETA'sını ölçmek için modelin uygun tamamlanmış seferleri seçmesi gerekir.
Örneğin yalnızca tam seferleri değerlendirecekseniz ortak manifesti iki model
için de aynı şekilde filtreleyip `--splits` ile verin.

```bash
python 13_compare_eta_predictions.py --predictions-3min predictions_3min.csv --predictions-12min predictions_12min.csv
```

Çıktı `interpolation_comparison/eta_mae_comparison.csv` dosyasıdır. Genel, direkt
ve demirli seferlerin MAE değerleri ayrı satırlarda raporlanır; düşük MAE daha
iyidir. Son test değerlendirmesinde iki dosyaya test seferlerinin tahminlerini
yazıp `--split test` ve farklı bir `--output` yolu kullanın.

İnterpolasyon kontrolleri:

```bash
python -m unittest discover -s tests -v
```

### MMSI ile Gemi Uzunluğu Eşleştirme

`14_fetch_vessel_lengths.py`, ham AIS CSV'sini parçalar halinde okuyarak her
benzersiz MMSI için tek satır üretir. Girdi dosyasını değiştirmez. Gereksinim
mevcut veri hattındaki gibi `pandas` kütüphanesidir.

```powershell
python 14_fetch_vessel_lengths.py --input "C:\Users\alpha\Downloads\marmara_1week.csv" --verified-csv "vessel_lengths/vesselfinder_web_kontrolleri.csv"
```

`length` kolonundaki pozitif, sonlu ölçüler kullanılır; bu kolon gemi için
tamamen eksikse pozitif `to_bow + to_stern` değerlerine bakılır. 0, boş ve
doygun AIS boyutları kullanılmaz. Birden fazla uzunluk varsa en sık değerin
pozitif ölçüler içindeki payı en az %90 olmalıdır (`--min-mode-share` ile
değiştirilebilir). Daha düşük uzlaşma ve bir MMSI'de birden fazla IMO, manuel
kontrole ayrılır. Seçilen değerin gözlem sayısı ve tüm alternatifleri saklanır;
tek bir ölçüm bu nedenle çoklu ölçümle eşit güvenilir sayılmamalıdır.

`vessel_lengths` klasöründeki çıktılar:

- `bulunan_uzunluklar.csv`: uzunluğu bulunan gemilerin kısa MMSI/boy tablosu.
- `mmsi_gemi_uzunluklari.csv`: tüm MMSI'ler, kaynak, eşleşme durumu ve kontrol bilgileri.
- `uzunlugu_eksik_gemiler.csv`: eksik veya kimlik/uzunluk kontrolü gereken gemiler.
- `uzunluk_eslestirme_ozeti.json`: satır sayıları ve kapsama oranı.

`vesselfinder_web_kontrolleri.csv`, 28 Kasım 2026'da web sayfalarında tek tek
kontrol edilmiş üç geminin **Length Overall (m)** değerini ve kaynak URL'sini
içerir. Bunlar toplu API sorgusunun sonucu değildir. Güncel web kaydının 2024
AIS verisindeki tarihsel kimlikle aynı olduğu, ham kayıtta IMO yoksa teyit
edilemez. Ham kayıttaki uzunluklar ile güncel LOA bilgisi kaynak kolonunda ayrılır.

Eksikleri otomatik tamamlamak için VesselFinder'ın
[resmî Vessels API'si](https://api.vesselfinder.com/docs/vessels.html) desteklenir.
[Kullanım koşulları](https://www.vesselfinder.com/terms), otomatik erişimi yetkili
API'lerle sınırlar. API ücretlidir; anahtar ortamda `VESSELFINDER_API_KEY` adı ile
tanımlanmalıdır. Anahtar kodda, çıktılarda veya loglarda tutulmaz.

```powershell
python 14_fetch_vessel_lengths.py --input "C:\Users\alpha\Downloads\marmara_1week.csv" --verified-csv "vessel_lengths/vesselfinder_web_kontrolleri.csv" --fetch --limit 10
```

`--fetch` sadece eksikleri sorgular; `--verify-all` mevcut uzunlukları da
karşılaştırır. Her ikisi de kredi tüketir. Tekrar çalıştırma yeni sorgu ve kredi
tüketimi oluşturabilir. API anahtarı olmadan canlı sorgu yapılmaz. Kimlikler kesin
MMSI ile eşleştirilir; ham IMO ile güncel IMO uyuşmazsa boy aktarılmaz. `Master`
paketindeki LOA tercih edilir; eksikse AIS `A+B` kullanılır ve kaynak belirtilir.
Ham uzunluk varsa güncel boyla üstüne yazılmaz; fark ayrı kolonda tutulur.

```powershell
python -m unittest discover -s tests -p test_vessel_lengths.py -v
```

### VesselFinder Web Sayfalarında Tüm MMSI'leri Arama

`15_fetch_vesselfinder_web_lengths.py`, çıkarılmış MMSI listesindeki her gemiyi
VesselFinder'ın açık gemi arama sayfasında sorgular. Arama sonuçlarından gemi
sayfasına geçer ve detay tablosundaki MMSI'yi girdideki numarayla karşılaştırır.
"In Service" filtresi kapalıdır; hizmetten çıkmış kayıtlar da aranır.

```powershell
python 15_fetch_vesselfinder_web_lengths.py --workers 4 --delay 0.5
```

Python tarafında standart kütüphane kullanılır; HTTP erişiminde Windows ile gelen
`curl.exe` tercih edilir (yoksa `urllib`). Bağlantı kurma süresi en fazla 5,
isteğin toplam süresi varsayılan 20 saniyedir (`--timeout`). Varsayılan girdi
`vessel_lengths/mmsi_gemi_uzunluklari.csv` dosyasıdır; ham 2 GB dosya tekrar
okunmaz. API anahtarı kullanılmaz. Deneme için `--mmsi 271046484 215421000`
veya `--limit 10` verilebilir.

Çıktılar `vessel_lengths` klasöründedir:

- `vesselfinder_mmsi_uzunluklari.csv`: siteden bulunan MMSI, ad, uzunluk, uzunluk türü ve kaynak URL'si.
- `vesselfinder_web_lengths.csv`: bütün MMSI'ler ve arama durumları.
- `vesselfinder_web_ozeti.json`: kontrol edilen, bulunan ve bekleyen sayıları.

`length_kind=LOA`, "Length Overall (m)" alanıdır. Bu alan yoksa "Length / Beam"
bilgisinin uzunluk bileşeni `AIS_LENGTH_BEAM` etiketiyle aktarılır. İki alan
birbirinin yerine aynı hassasiyette sunulmaz. Birimler metredir. Gemi bulunmaması
(`NOT_FOUND`) ile sayfada boy bulunmaması (`LENGTH_UNAVAILABLE`) ayrı kaydedilir.
Güncel MMSI kaydı, 2024 veri dönemindeki gemi kimliğinin ayrıca doğrulandığı
anlamına gelmez; özellikle ad/IMO eksik ham kayıtlarda bu sınır dikkate alınmalıdır.

Her gemiden sonra dosyalar atomik olarak kaydedilir. Aynı komut tekrar
çalıştırıldığında tamamlanmış MMSI'ler sorgulanmaz; kalanlardan devam edilir.
Varsayılan dört gemi eşzamanlı işlenir (`--workers 1-4`); tüm iş parçacıkları
ortak bir hız sınırı kullanır. İstek başlangıçları arasında en az yarım saniye
bırakılır (`--delay`); dört iş parçacığı bu sınırı dört katına çıkarmaz. HTTP
401/403/429 veya insan doğrulaması görülürse tarama durur; erişim kontrolünü
aşmaya çalışmaz. Arka arkaya üç okuma hatası da taramayı durdurur.

```powershell
python -m unittest discover -s tests -p test_vesselfinder_web_lengths.py -v
```

### VesselFinder İndeks Kopyaları ile Birleştirilmiş Sonuç

Canlı site bağlantı zaman aşımı verirken Codex web aramasıyla VesselFinder'ın
indeksteki gemi sayfaları da sorgulanır. Kaynak yalnızca VesselFinder gemi detay
sayfası olabilir; sayfadaki MMSI tam eşleşmeden uzunluk aktarılmaz. LOA tercih
edilir, AIS boyu ayrı etiketlenir. Çelişen kimlik/boylar otomatik seçilmez.

`16_merge_vesselfinder_index.py`, `index_batches` JSON partilerindeki ölçüleri
canlı web sonuçlarıyla birleştirir. Canlı ölçü varsa öncelik ondadır. Bu betik
indeks aramasını kendi başına yapmaz; kaynağı belirtilmiş arama sonuçlarını alır.

```powershell
python 16_merge_vesselfinder_index.py --batch vessel_lengths/index_batches/initial.json
```

Sonuçlar:

- `mmsi_uzunluk_sonuc.csv`: tüm proje MMSI'leri, boy ve sorgu durumu.
- `eslesen_gemi_uzunluklari.csv`: yalnızca pozitif boyu doğrulanmış eşleşmeler.
- `cozulemeyen_mmsi.csv`: henüz doğrulanmış boyu bulunamayanlar.
- `birlesik_uzunluk_ozeti.json`: kapsama ve kaynak türü sayıları.

`retrieval_method=DIRECT_WEB` canlı sayfayı, `SEARCH_INDEX` indeks kopyasını
belirtir. `source_crawled` arama aracının gösterdiği tarama yaşıdır; gemi
ölçüsünün son doğrulama tarihi değildir. `INDEX_NO_RECORD`, indeksten kaynaklı
boy alınamadığını gösterir; canlı sitede geminin bulunmadığını kanıtlamaz.
`live_status` ve `index_status` bu iki sorgunun sonuçlarını ayrı saklar.
İndeks sorgularında birden fazla MMSI birlikte aranabilir; her ölçü yine tek
MMSI'ye kesin kimlik eşleştirmesiyle aktarılır. Sorgu metinleri JSON partilerinde
tutulur. 2024 AIS dönemiyle tarihsel gemi kimliği ayrıca doğrulanmış değildir.
