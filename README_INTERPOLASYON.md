# AIS Segmentlerinde Lineer İnterpolasyon — 3 ve 12 Dakika Karşılaştırması

Bu güncelleme, mevcut sefer segmentlerinden makine öğrenmesi için iki farklı
veri girdisi hazırlamayı sağlar. Her iki sürümde örnekleme aralığı **1 dakika**dır;
değişen tek interpolasyon parametresi, doldurulabilecek en uzun ölçüm boşluğudur:

| Sürüm | Nokta aralığı | Doldurulabilecek en uzun boşluk |
| :--- | :--- | :--- |
| `3min` | 60 saniye | 3 dakika, sınır dahil |
| `12min` | 60 saniye | 12 dakika, sınır dahil |

Amaç, iki girdiyi aynı model ayarları ve aynı doğrulama seferleriyle deneyerek
hangi interpolasyon sınırının daha düşük süre tahmin hatası verdiğini ölçmektir.
**Daha fazla ara nokta, tek başına daha doğru veri veya daha iyi model demek değildir.**

## Değişen ve Eklenen Dosyalar

| Dosya | Görevi |
| :--- | :--- |
| `03_trajectory_segmentation.py` | Mevcut segmentasyona ek olarak nokta çıktısına `point_state` alanını yazar. |
| `12_interpolate_segments.py` | Gerçek kayıtları korur, uygun boşluklara ara noktalar ekler ve 3/12 dakika girdilerini hazırlar. |
| `13_compare_eta_predictions.py` | İki modelin toplam segment süresi tahminlerini aynı gerçek sürelerle karşılaştırır. |
| `tests/test_interpolate_segments.py` | İnterpolasyon, kaynak etiketleri, boşluklar ve demirleme davranışını kontrol eder. |
| `tests/test_interpolation_comparison.py` | İki sürümün ortak sefer ayrımını ve MAE karşılaştırmasını kontrol eder. |

`12` ve `13` numaralı betikler model eğitmez. Model eğitimi, iki veri girdisi
hazırlandıktan sonra ayrıca yapılır. `13` numaralı betik model tahminlerini alır.

## İnterpolasyon Kuralları

1. Her `mmsi + segment_id` grubu kendi içinde işlenir. Farklı gemiler veya
   segmentler arasında ara nokta hesaplanmaz.
2. Birer dakikalık zaman çizelgesi segmentin **ilk gerçek ölçümünden** başlar.
   Örneğin ilk ölçüm `10:00:10` ise düzenli örnekler `10:01:10`, `10:02:10` şeklindedir.
3. Bir zaman noktasında gerçek ölçüm varsa o ölçüm kullanılır; aynı zamana
   ikinci bir kayıt eklenmez. Gerçek kayıtların tamamı korunur.
4. İki ardışık gerçek ölçüm arasındaki süre, sürümün 3 veya 12 dakika sınırını
   aşmıyorsa uygun dakikalara ara noktalar eklenir. Daha uzun boşluklar doldurulmaz.
5. Ara konumlar, mevcut Marmara AEQD düzlemindeki `x_m` ve `y_m` üzerinden
   doğrusal hesaplanır. İki ölçüm arasında sabit hız ve yönde hareket varsayılır;
   bulunan konumlar enlem/boylama geri dönüştürülür.
6. İlk gerçek ölçümden önce veya son gerçek ölçümden sonra nokta üretilmez.
7. Demirleme kayıtları ve bekleme süreleri korunur. `point_state` mevcutsa
   bilinen durum değişimleri veya durumu eksik kenarlar arasında nokta eklenmez.
   Eski CSV'de bu alan yoksa durum kontrolü için `03` çıktısı yeniden üretilmelidir.
8. Hız, geçerli iki uç değerden doğrusal hesaplanır. Yön açıları en kısa açı
   farkıyla hesaplanır: `359° → 1°` geçişinin ortası `0°` olur. Eksik/geçersiz
   hız veya yönlerden ara değer üretilmez.

Örneğin gerçek ölçümler aynı durumdayken `10:00` ve `10:05` zamanlarında gelmiş olsun:

| Zaman | 3 dakikalık sürüm | 12 dakikalık sürüm |
| :--- | :--- | :--- |
| 10:00 | Gerçek ölçüm | Gerçek ölçüm |
| 10:01 | Eklenmez | İnterpolasyon |
| 10:02 | Eklenmez | İnterpolasyon |
| 10:03 | Eklenmez | İnterpolasyon |
| 10:04 | Eklenmez | İnterpolasyon |
| 10:05 | Gerçek ölçüm | Gerçek ölçüm |

**Segmentasyondaki 12 dakikalık kopukluk sınırı ve 12–60 dakika köprüleme kuralları
aynı kalır.** Aynı seferde tutulan bir boşluk, otomatik olarak doldurulmuş sayılmaz.
Bu adım orijinal sefer sürelerini veya demirli/demirsiz model ayrımını değiştirmez.

## Gerekli Girdiler ve Çalıştırma

Python ortamında `pandas`, `numpy` ve `pyproj` bulunmalıdır:

```powershell
pip install pandas numpy pyproj
```

`12` numaralı betiğin girdisi, `03` tarafından üretilen
`marmara_segmented_trajectories.csv` dosyasıdır. Dosya MMSI ve segment kimliğine
göre gruplanmış olmalı; `mmsi`, `segment_id`, `timestamp`, `latitude`, `longitude`,
`x_m` ve `y_m` kolonlarını içermelidir.

Depo klasöründe iki sürümü birlikte hazırlamak için:

```powershell
python 12_interpolate_segments.py --compare
```

Farklı girdi veya çıktı klasörü kullanmak için:

```powershell
python 12_interpolate_segments.py --compare --input marmara_segmented_trajectories.csv --output-dir interpolation_comparison --seed 42
```

Varsayılan çıktı klasörü:

```text
interpolation_comparison/
├── marmara_interpolated_3min.csv
├── marmara_interpolated_12min.csv
├── segment_split.csv
└── interpolation_comparison_summary.json
```

Tek sürüm hazırlamak da mümkündür:

```powershell
python 12_interpolate_segments.py --max-interpolation-gap-min 3
```

Tek sürüm modunda varsayılan çıktılar `marmara_interpolated_trajectories.csv`
ve `interpolasyon_ozeti.json` dosyalarıdır.

## Gerçek ve Hesaplanan Noktaları Ayırma

| Kolon | Anlamı |
| :--- | :--- |
| `point_source` | `GERÇEK` veya `İNTERPOLASYON`. |
| `is_interpolated` | Gerçek kayıtta `0`, eklenen noktada `1`. |
| `is_regular_sample` | Segmentin ilk ölçümünden başlayan dakikalık çizelgede yer alan noktada `1`. |
| `source_start_time_utc` | Noktanın dayandığı ilk gerçek ölçümün zamanı. |
| `source_end_time_utc` | Noktanın dayandığı son gerçek ölçümün zamanı. |
| `source_gap_sec` | Ara noktanın dayandığı iki ölçümün saniye farkı; gerçek kayıtta `0`. |
| `interpolation_block_id` | Aynı segment içindeki doldurulmayan sınırlarla ayrılan blok. |
| `dataset_split` | Karşılaştırma modunda ortak `train`, `validation` veya `test` kümesi. |

Çıktı dosyası, gerçek kayıtlar ile eklenen dakikalık noktaların birleşimidir;
**bütün satırların arası bir dakika değildir**. Model için yalnızca düzenli
örnekler gerekiyorsa `is_regular_sample == 1` seçilir. Uzun boşluklarda bu
satırlarda da eksik zamanlar kalır; farklı bloklar kesintisiz bir model
penceresinde birleştirilmemelidir.

`GERÇEK`, interpolasyon aşamasına gelen orijinal kaydı ifade eder. Önceki
temizlik aşamasında hız gibi bazı alanların tamamlanmış olabileceğini değiştirmez.
Hesaplanmayan en yakın liman bilgileri yeni noktalarda boş bırakılır.

## Adil Model Karşılaştırması

Karşılaştırma modunda iki sürüm aynı gerçek kayıtları ve aynı seferleri içerir.
Ortak ayrım `segment_split.csv` dosyasına ve noktaların `dataset_split` kolonuna
yazılır. `seed=42` ile sefer kimliğinin sabit hash değerinden yaklaşık **%70 eğitim,
%15 doğrulama, %15 test** ayrımı yapılır. Aynı segmentin bütün noktaları iki
sürümde de aynı kümede kalır. Bu ayrım gemi veya zaman bazında holdout değildir.

İki sürüm için aynı model mimarisini, ayarlarını ve hedef tanımını kullanın.
Demirli ve direkt seferleri proje kararına uygun ayrı modellerde eğitin.
İnterpolasyon sınırını doğrulama kümesinde seçin; test kümesini son değerlendirmeye ayırın.

Canlı ETA girdilerinde hem `timestamp` hem `source_end_time_utc` tahmin anına
kadar olmalıdır. Gelecekte gelecek ölçüm, geçmiş bir ara noktayı hesaplamak için
kullanılmışsa o nokta daha önceki bir canlı tahmine girdi olamaz.

## Model Tahminlerini MAE ile Ölçme

`13_compare_eta_predictions.py`, sefer başına **tek toplam segment süresi**
tahminini ölçer. Kayan pencereler için kalan süre metriği hesaplamaz.
Her modelin tahmin CSV'si şu kolonları içermelidir:

```text
mmsi,segment_id,predicted_duration_min
271000001,17,42.5
```

İki dosya da ortak manifestteki doğrulama seferlerinin tamamını ve yalnızca
onları kapsamalıdır. Eksik, fazla veya yinelenen seferler reddedilir.
Gerçek süreler orijinal `marmara_segment_summary.csv` dosyasından alınır;
bu özet dosyası değerlendirme aşamasında ayrıca gereklidir.

```powershell
python 13_compare_eta_predictions.py --predictions-3min predictions_3min.csv --predictions-12min predictions_12min.csv
```

Sonuç `interpolation_comparison/eta_mae_comparison.csv` dosyasına yazılır.
Genel, direkt ve demirli seferler için **MAE dakika cinsinden** raporlanır.
Örneğin `MAE=5`, tahminin gerçek süreden ortalama 5 dakika saptığını gösterir;
daha düşük MAE daha iyidir.

Son test değerlendirmesi için iki modele ait test tahminlerini verin:

```powershell
python 13_compare_eta_predictions.py --predictions-3min test_predictions_3min.csv --predictions-12min test_predictions_12min.csv --split test --output interpolation_comparison/eta_mae_test.csv
```

Kısmi segmentlerde özet süre, gözlenen parçanın süresidir. Gerçek limana varış
ETA'sını değerlendirmek için uygun tamamlanmış seferleri ortak manifestte iki
model için aynı şekilde seçip `--splits` ile verin.

## Kontroller

İnterpolasyon ve karşılaştırma testleri:

```powershell
python -m unittest discover -s tests -p "test_interpol*.py" -v
```

Kontroller gerçek noktaların korunmasını, 3/12 dakika sınırlarını, uzun
boşlukları, demirlemeyi, yön açılarını, ortak sefer ayrımını ve doğru MAE
hesabını kapsar. Testlerin geçmesi gerçek veride hangi sürümün daha iyi
olduğunu göstermez; bu sonuç modeller eğitilip tahminleri karşılaştırıldığında elde edilir.
