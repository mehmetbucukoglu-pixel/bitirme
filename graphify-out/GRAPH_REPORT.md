# Graph Report - BITIRME SON  (2026-11-28)

## Corpus Check
- Large corpus: 47 files · ~684,263 words. Semantic extraction will be expensive (many Claude tokens). Consider running on a subfolder.

## Summary
- 96 nodes · 194 edges · 7 communities (6 shown, 1 thin omitted)
- Extraction: 100% EXTRACTED · 0% INFERRED · 0% AMBIGUOUS
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- Community 0
- Community 1
- Community 2
- Community 3
- Community 4
- Community 5
- Community 6

## God Nodes (most connected - your core abstractions)
1. `clean_ais()` - 12 edges
2. `apply_physical_and_alpha_cleaning()` - 7 edges
3. `main()` - 7 edges
4. `plot_and_analyze_delta_t()` - 6 edges
5. `load_marmara_ports()` - 6 edges
6. `find_virtual_gate_crossings()` - 6 edges
7. `segment_trajectories()` - 6 edges
8. `project_to_marmara_xy()` - 5 edges
9. `flag_long_port_voyages()` - 5 edges
10. `visualize_vessel_segment()` - 5 edges

## Surprising Connections (you probably didn't know these)
- `euclidean_distance_m()` --calls--> `numpy`  [EXTRACTED]
  02_physical_and_alpha_cleaning.py →   _Bridges community 3 → community 2_
- `apply_physical_and_alpha_cleaning()` --calls--> `pandas`  [EXTRACTED]
  02_physical_and_alpha_cleaning.py →   _Bridges community 3 → community 1_
- `load_marmara_ports()` --calls--> `pandas`  [EXTRACTED]
  03_trajectory_segmentation.py →   _Bridges community 2 → community 1_
- `select_diverse_segments()` --calls--> `pandas`  [EXTRACTED]
  04_visualize_segments.py →   _Bridges community 4 → community 1_
- `main()` --calls--> `folium`  [EXTRACTED]
  05_port_diagnostics_and_heatmap.py →   _Bridges community 6 → community 4_

## Import Cycles
- None detected.

## Communities (7 total, 1 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.14
Nodes (9): clean_ais(), Config, distances(), haversine_m(), main(), norm(), numeric(), resolve_columns() (+1 more)

### Community 1 - "Community 1"
Cohesion: 0.15
Nodes (3): extract_selected_dynamic_columns(), classify_gap(), analyze_dataset_quality_and_units()

### Community 2 - "Community 2"
Cohesion: 0.24
Nodes (6): find_nearest_ports_2d_chunked(), find_virtual_gate_crossings(), flag_long_port_voyages(), load_marmara_ports(), project_to_marmara_xy(), segment_trajectories()

### Community 3 - "Community 3"
Cohesion: 0.26
Nodes (5): apply_physical_and_alpha_cleaning(), compute_minimal_cog_diff(), euclidean_distance_m(), plot_and_analyze_delta_t(), project_to_marmara_xy()

### Community 4 - "Community 4"
Cohesion: 0.26
Nodes (5): add_working_tile_layers(), build_interactive_gallery_html(), load_ports(), select_diverse_segments(), visualize_vessel_segment()

### Community 5 - "Community 5"
Cohesion: 0.28
Nodes (4): C(), median(), S(), xy()

## Knowledge Gaps
- **1 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `clean_ais()` connect `Community 0` to `Community 1`, `Community 2`?**
  _High betweenness centrality (0.094) - this node is a cross-community bridge._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.1383399209486166 - nodes in this community are weakly interconnected._
- **Why does `load_marmara_ports()` connect `Community 2` to `Community 1`?**
  _High betweenness centrality (0.035) - this node is a cross-community bridge._
- **Why does `find_virtual_gate_crossings()` connect `Community 2` to `Community 1`?**
  _High betweenness centrality (0.035) - this node is a cross-community bridge._