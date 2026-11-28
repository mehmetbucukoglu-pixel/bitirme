"""
GAP_OR_ENTRY ve GAP_OR_EXIT uclarinin neden GAP oldugunu yuzdelik olarak analiz eder.
"""
import numpy as np
import pandas as pd

print("-> Segment ozetleri ve nokta verisi okunuyor...")
sum_df = pd.read_csv("marmara_segment_summary.csv")
pts = pd.read_csv(
    "marmara_segmented_trajectories.csv",
    usecols=["segment_id", "timestamp", "x_m", "y_m", "speed", "nearest_port_dist_m"],
)
pts["ts"] = pd.to_datetime(pts["timestamp"], utc=True, errors="coerce").dt.as_unit("ns").astype("int64") / 1e9

# Her segmentin ilk ve son nokta bilgileri
first_pts = pts.groupby("segment_id", sort=False).first().reset_index()
last_pts = pts.groupby("segment_id", sort=False).last().reset_index()

df = sum_df.merge(
    first_pts.rename(columns={
        "ts": "t0", "x_m": "x0", "y_m": "y0", "speed": "s0", "nearest_port_dist_m": "d0"
    })[["segment_id", "t0", "x0", "y0", "s0", "d0"]],
    left_on="global_segment_id", right_on="segment_id", how="left"
).merge(
    last_pts.rename(columns={
        "ts": "t1", "x_m": "x1", "y_m": "y1", "speed": "s1", "nearest_port_dist_m": "d1"
    })[["segment_id", "t1", "x1", "y1", "s1", "d1"]],
    left_on="global_segment_id", right_on="segment_id", how="left"
)

df = df.sort_values(["mmsi", "t0"]).reset_index(drop=True)
t_global_min = df["t0"].min()
t_global_max = df["t1"].max()

# Ayni geminin onceki ve sonraki segmentiyle zaman ve mesafe farki
same_prev = df["mmsi"] == df["mmsi"].shift(1)
same_next = df["mmsi"] == df["mmsi"].shift(-1)

prev_gap_min = np.where(same_prev, (df["t0"] - df["t1"].shift(1)) / 60.0, np.nan)
prev_disp_m = np.where(same_prev, np.hypot(df["x0"] - df["x1"].shift(1), df["y0"] - df["y1"].shift(1)), np.nan)

next_gap_min = np.where(same_next, (df["t0"].shift(-1) - df["t1"]) / 60.0, np.nan)
next_disp_m = np.where(same_next, np.hypot(df["x0"].shift(-1) - df["x1"], df["y0"].shift(-1) - df["y1"]), np.nan)

# GAP_OR_ENTRY ve GAP_OR_EXIT uclarini ayri ayri siniflandir
def classify_gap(is_gap_mask, has_neighbor, gap_min, disp_m, spd, port_dist, t_edge, is_start):
    reasons = []
    for g, hn, gm, dm, s, pd_m, te in zip(is_gap_mask, has_neighbor, gap_min, disp_m, spd, pd_m_arr := port_dist, t_edge):
        if not g:
            continue
        # 1. Veri haftasi siniri (ilk/son segment ve global sinira <= 6 saat)
        if not hn:
            if (is_start and (te - t_global_min) <= 6 * 3600) or ((not is_start) and (t_global_max - te) <= 6 * 3600):
                reasons.append("1_VERI_HAFTASI_SINIRI")
            else:
                reasons.append("2_GEMI_ILK_VEYA_SON_GORUNUM (Marmara ici baslama/bitis)")
            continue
        # 2. Demirde/dururken uzun sinyal kopuklugu (yer degistirme <= 1000 m veya iki uc yavas)
        if dm <= 1000.0:
            if pd_m <= 2000.0:
                reasons.append("3_LIMAN_YAKINI_DURUS_KOPUKLUGU (<=2km, <=1km hareket)")
            else:
                reasons.append("4_DEMIRDE_VE_ACIKTA_SABIT_BEKLEME_GAP (>60dk, <=1km hareket)")
        else:
            # Hareket etmis ama >60 dk veya kopukluk kuralini asmis
            if pd_m <= 2000.0:
                reasons.append("5_LIMAN_YAKINI_HAREKETLI_KOPUKLUK (<=2km)")
            else:
                reasons.append("6_SEYIR_HALINDE_UZUN_AIS_KOPUKLUGU (>60dk veya tutarsiz)")
    return pd.Series(reasons)

entry_mask = df["origin_type"] == "GAP_OR_ENTRY"
exit_mask = df["dest_type"] == "GAP_OR_EXIT"

r_entry = classify_gap(entry_mask, same_prev, prev_gap_min, prev_disp_m, df["s0"], df["d0"], df["t0"], True)
r_exit = classify_gap(exit_mask, same_next, next_gap_min, next_disp_m, df["s1"], df["d1"], df["t1"], False)

all_gaps = pd.concat([r_entry, r_exit], ignore_index=True)
print(f"\nToplam GAP ucu sayisi: {len(all_gaps):,} (Entry: {len(r_entry):,}, Exit: {len(r_exit):,})")
vc = all_gaps.value_counts()
pct = (all_gaps.value_counts(normalize=True) * 100).round(2)
res = pd.DataFrame({"adet": vc, "yuzde_%": pct})
print("\n=== GAP NEDENLERI DAGILIMI (TUM GAP UCLARI) ===")
print(res.to_string())

# Demirde sabit bekleme (>60 dk, <=1km hareket) sure dagilimi
stay_mask_exit = exit_mask & same_next & (next_disp_m <= 1000.0)
print(f"\n--- 'Yerinde Bekleme' GAP sureleri (dk) (n={stay_mask_exit.sum():,}) ---")
print(pd.Series(next_gap_min[stay_mask_exit]).quantile([0.25, 0.5, 0.75, 0.9, 0.99]).round(1).to_string())

# Ayrica, eger 4_DEMIRDE_SABIT_BEKLEME ve 3_LIMAN_YAKINI_DURUS birlestirilseydi (sinirsiz sureli sabit bekleme koprulemesi)?
print(f"\nOzet: Tum GAP uclarinin %{(pct.get('3_LIMAN_YAKINI_DURUS_KOPUKLUGU (<=2km, <=1km hareket)',0) + pct.get('4_DEMIRDE_VE_ACIKTA_SABIT_BEKLEME_GAP (>60dk, <=1km hareket)',0)):.1f}'i geminin 1 km'den az yer degistirdigi bekleme bosluklarindan kaynaklaniyor.")
