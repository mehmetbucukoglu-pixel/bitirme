import os
import json
import numpy as np
import pandas as pd
import folium
from folium.plugins import HeatMap
from importlib.machinery import SourceFileLoader


def run_partial_segments_audit(
    summary_csv="marmara_segment_summary.csv",
    segments_csv="marmara_segmented_trajectories.csv",
    ports_csv="Marmara_Liman_Listesi_v2.csv",
    output_html="partial_segmentler_isi_haritasi.html",
    output_report_csv="partial_segmentler_kok_neden.csv",
    output_clusters_csv="partial_uc_nokta_kumeleri.csv",
):
    print("==================================================================")
    print("  FAZ 4: PARTIAL SEGMENTLER ISI HARİTASI VE KÖK NEDEN DENETİMİ    ")
    print("==================================================================")

    summary_df = pd.read_csv(summary_csv)
    summary_df["start_time_utc"] = pd.to_datetime(summary_df["start_time_utc"], utc=True)
    summary_df["end_time_utc"] = pd.to_datetime(summary_df["end_time_utc"], utc=True)

    # Veri penceresinin ilk/son 2 saati (pencere sınırı kesilmeleri)
    t_global_min = summary_df["start_time_utc"].min()
    t_global_max = summary_df["end_time_utc"].max()
    win_start_cutoff = t_global_min + pd.Timedelta(hours=2)
    win_end_cutoff = t_global_max - pd.Timedelta(hours=2)

    partial_cats = ["PARTIAL", "PORT_DEPARTURE", "PORT_ARRIVAL", "GATE_DEPARTURE", "GATE_ARRIVAL"]
    sub_df = summary_df[summary_df["segment_category"].isin(partial_cats)].copy()
    rt_df = summary_df[summary_df["segment_category"] == "PORT_ROUNDTRIP"].copy()
    target_ids = set(sub_df["global_segment_id"].astype(int)) | set(rt_df["global_segment_id"].astype(int))
    print(f"-> İncelenecek eksik uçlu segment sayısı: {len(sub_df):,} "
          f"(PARTIAL: {(sub_df['segment_category'] == 'PARTIAL').sum():,}) | PORT_ROUNDTRIP: {len(rt_df):,}")

    # İlk ve son noktaları tek geçişte topla
    first_pts = {}
    last_pts = {}
    for chunk in pd.read_csv(
        segments_csv,
        usecols=["segment_id", "latitude", "longitude", "speed", "nearest_port_code", "nearest_port_dist_m"],
        chunksize=500_000,
    ):
        c = chunk[chunk["segment_id"].isin(target_ids)]
        if c.empty:
            continue
        grp = c.groupby("segment_id", sort=False)
        for sid, row in grp.first().iterrows():
            if sid not in first_pts:
                first_pts[int(sid)] = (
                    float(row["latitude"]), float(row["longitude"]),
                    float(row["speed"]), str(row["nearest_port_code"]), float(row["nearest_port_dist_m"])
                )
        for sid, row in grp.last().iterrows():
            last_pts[int(sid)] = (
                float(row["latitude"]), float(row["longitude"]),
                float(row["speed"]), str(row["nearest_port_code"]), float(row["nearest_port_dist_m"])
            )

    rows = []
    entry_gap_heat = []   # Giriş gapleri (GAP_OR_ENTRY: PARTIAL + PORT_ARRIVAL)
    exit_gap_heat = []    # Çıkış gapleri (GAP_OR_EXIT: PARTIAL + PORT_DEPARTURE)
    roundtrip_heat = []   # PORT_ROUNDTRIP (opsiyonel)
    for _, r in rt_df.iterrows():
        fp = first_pts.get(int(r["global_segment_id"]))
        if fp is not None:
            roundtrip_heat.append([fp[0], fp[1], 1.0])

    for _, r in sub_df.iterrows():
        sid = int(r["global_segment_id"])
        fp = first_pts.get(sid)
        lp = last_pts.get(sid)
        if fp is None or lp is None:
            continue

        cat = str(r["segment_category"])
        o_open = r["origin_type"] == "GAP_OR_ENTRY"
        d_open = r["dest_type"] == "GAP_OR_EXIT"
        near_win_start = r["start_time_utc"] <= win_start_cutoff
        near_win_end = r["end_time_utc"] >= win_end_cutoff
        starts_anch = bool(r.get("starts_at_anchorage", False))
        ends_anch = bool(r.get("ends_at_anchorage", False))

        # Kök neden sınıflandırması
        reasons = []
        if (o_open and near_win_start) or (d_open and near_win_end):
            reasons.append("VERI_PENCERESI_SINIRI")
        if (o_open and starts_anch) or (d_open and ends_anch):
            reasons.append("DEMIRLEME_BASLANGIC_BITIS")
        if (o_open and fp[2] <= 2.0) or (d_open and lp[2] <= 2.0):
            reasons.append("MARJINAL_LIMAN_DISI_DURUS")
        if not reasons:
            reasons.append("ACIK_DENIZ_SINYAL_KOPUKLUGU")

        if o_open and cat in ("PARTIAL", "PORT_ARRIVAL"):
            entry_gap_heat.append([fp[0], fp[1], 1.0])
        if d_open and cat in ("PARTIAL", "PORT_DEPARTURE"):
            exit_gap_heat.append([lp[0], lp[1], 1.0])

        rows.append({
            "global_segment_id": sid,
            "mmsi": int(r["mmsi"]),
            "segment_category": r["segment_category"],
            "duration_min": r["duration_min"],
            "start_lat": round(fp[0], 5),
            "start_lon": round(fp[1], 5),
            "start_speed_kn": round(fp[2], 2),
            "end_lat": round(lp[0], 5),
            "end_lon": round(lp[1], 5),
            "end_speed_kn": round(lp[2], 2),
            "root_cause": "+".join(reasons),
        })

    audit_df = pd.DataFrame(rows)
    audit_df.to_csv(output_report_csv, index=False, encoding="utf-8-sig")

    print("\n--- KÖK NEDEN DAĞILIMI (PARTIAL + TEK UÇLU SEGMENTLER) ---")
    for cause, cnt in audit_df["root_cause"].value_counts().items():
        print(f"  • {cause:<38} : {cnt:,} (%{cnt/len(audit_df)*100:.1f})")

    # 0.02 derece (~2 km) grid kümeleme ile en yoğun açık uç noktalarını bul
    open_pts = []
    for _, r in audit_df.iterrows():
        if r["segment_category"] in ("PARTIAL", "PORT_ARRIVAL", "GATE_ARRIVAL"):
            open_pts.append((r["start_lat"], r["start_lon"], r["start_speed_kn"], "START"))
        if r["segment_category"] in ("PARTIAL", "PORT_DEPARTURE", "GATE_DEPARTURE"):
            open_pts.append((r["end_lat"], r["end_lon"], r["end_speed_kn"], "END"))
    op_df = pd.DataFrame(open_pts, columns=["lat", "lon", "speed_kn", "end_type"])
    op_df["grid_lat"] = (op_df["lat"] / 0.02).round() * 0.02
    op_df["grid_lon"] = (op_df["lon"] / 0.02).round() * 0.02
    clusters = (
        op_df.groupby(["grid_lat", "grid_lon"], as_index=False)
        .agg(
            count=("lat", "count"),
            med_lat=("lat", "median"),
            med_lon=("lon", "median"),
            med_speed_kn=("speed_kn", "median"),
            low_speed_pct=("speed_kn", lambda s: round(float((s <= 2.0).mean() * 100), 1)),
        )
        .sort_values("count", ascending=False)
        .head(30)
    )
    clusters.to_csv(output_clusters_csv, index=False, encoding="utf-8-sig")
    print(f"\n-> En yoğun 30 açık-uç kümesi kaydedildi: {output_clusters_csv}")

    # Folium Isı Haritası (Uydu Görüntüsü + Sokak Haritası Katmanları)
    seg_mod = SourceFileLoader("seg_mod", "03_trajectory_segmentation.py").load_module()
    ports_df = seg_mod.load_marmara_ports(ports_csv)

    fmap = folium.Map(location=[40.72, 28.80], zoom_start=9, tiles=None)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery",
        name="Esri Uydu Görüntüsü (Satellite)",
        overlay=False,
        control=True,
        show=True,
    ).add_to(fmap)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Street Map",
        name="Esri Sokak / Deniz Haritası",
        overlay=False,
        control=True,
        show=False,
    ).add_to(fmap)

    fg_entry = folium.FeatureGroup(name=f"Giriş Gap'leri (PARTIAL + PORT_ARRIVAL: {len(entry_gap_heat):,})", show=True)
    if entry_gap_heat:
        HeatMap(entry_gap_heat, radius=14, blur=18, max_zoom=13).add_to(fg_entry)
    fg_entry.add_to(fmap)

    fg_exit = folium.FeatureGroup(name=f"Çıkış Gap'leri (PARTIAL + PORT_DEPARTURE: {len(exit_gap_heat):,})", show=True)
    if exit_gap_heat:
        HeatMap(exit_gap_heat, radius=14, blur=18, max_zoom=13).add_to(fg_exit)
    fg_exit.add_to(fmap)

    fg_rt = folium.FeatureGroup(name=f"PORT_ROUNDTRIP ({len(roundtrip_heat):,} sefer — opsiyonel)", show=False)
    if roundtrip_heat:
        HeatMap(roundtrip_heat, radius=14, blur=18, max_zoom=13).add_to(fg_rt)
    fg_rt.add_to(fmap)

    fg_clusters = folium.FeatureGroup(name="Top 30 Yoğun Küme (opsiyonel)", show=False)
    for _, cl in clusters.iterrows():
        color = "#dc2626" if cl["low_speed_pct"] >= 50 else "#2563eb"
        folium.CircleMarker(
            location=[cl["med_lat"], cl["med_lon"]],
            radius=min(18, 5 + np.log1p(cl["count"]) * 2),
            color=color,
            fill=True,
            fill_opacity=0.6,
            tooltip=(
                f"<b>Küme: {int(cl['count'])} uç nokta</b><br>"
                f"Konum: {cl['med_lat']:.4f}, {cl['med_lon']:.4f}<br>"
                f"Medyan Hız: {cl['med_speed_kn']:.1f} kn | Düşük Hız (≤2kn): %{cl['low_speed_pct']}"
            ),
        ).add_to(fg_clusters)
    fg_clusters.add_to(fmap)

    fg_ports = folium.FeatureGroup(name=f"Mevcut {len(ports_df)} Liman", show=False)
    for _, p in ports_df.iterrows():
        a_m = float(p.get("semi_major_m", p["radius_m"]))
        b_m = float(p.get("semi_minor_m", p["radius_m"]))
        if abs(a_m - b_m) > 1.0:
            ang = np.deg2rad(float(p.get("angle_deg", 0.0)))
            m_lat = 111132.0
            m_lon = 111320.0 * np.cos(np.deg2rad(p["lat"]))
            ths = np.linspace(0, 2 * np.pi, 65)
            ux, vy = a_m * np.cos(ths), b_m * np.sin(ths)
            dx = ux * np.cos(ang) - vy * np.sin(ang)
            dy = ux * np.sin(ang) + vy * np.cos(ang)
            coords = [[float(p["lat"] + d_y / m_lat), float(p["lon"] + d_x / m_lon)] for d_x, d_y in zip(dx, dy)]
            folium.Polygon(
                locations=coords,
                color="#16a34a",
                weight=1.8,
                fill=False,
                tooltip=f"{p['port_name']} ({p['port_code']}) Elips {a_m:.0f}m×{b_m:.0f}m",
            ).add_to(fg_ports)
        else:
            folium.Circle(
                location=[p["lat"], p["lon"]],
                radius=float(p["radius_m"]),
                color="#16a34a",
                weight=1.5,
                fill=False,
                tooltip=f"{p['port_name']} ({p['port_code']}) R={p['radius_m']}m",
            ).add_to(fg_ports)
    fg_ports.add_to(fmap)

    folium.LayerControl(collapsed=False).add_to(fmap)
    fmap.save(output_html)
    print(f"-> Isı haritası kaydedildi: {output_html}\n")


if __name__ == "__main__":
    run_partial_segments_audit()
