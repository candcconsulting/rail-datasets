# DALW Synthetic LiDAR Point Cloud (`Cesium3DTiles`)

100% C&C-owned **synthetic LiDAR simulation** generated directly from the 11 `IFC4X3` models in `dinsdale-allenswest-ifc/version-03` for Reality-vs-BIM visual screening (`SpatialClassifier`) and quantitative clash/deviation verification (`SF-032`).

- **Point Count:** `1,743,678` colourised 3D points (`207` `.pnts` octree tiles, `~26.2 MB` total)
- **Source CRS -> Output CRS:** `EPSG:27700` (OSGB36 / Ordnance Datum Newlyn via `IfcMapConversion`) -> `EPSG:4978` (WGS84 ECEF)
- **Simulated Sensor Noise:** `6.0 mm` Gaussian normal displacement (mobile rail LiDAR)
- **Seeded Ground-Truth Defects:** See [`seeded_defects_manifest.json`](./seeded_defects_manifest.json):
  1. `SF032-DALW-CLASH-01` — Synthetic overhanging vegetation cluster (`300` pts, `~180 mm` intrusion at Allens West platform edge)
  2. `SF032-DALW-SHIFT-01` — Dinsdale platform surface shifted `+80 mm` laterally (exceeds `25 mm` as-built tolerance)
  3. `SF032-DALW-UNMODELLED-01` — Unmodelled `1.2 m × 0.8 m × 1.6 m` orange/grey trackside equipment cabinet (`350` pts) on Dinsdale platform
  4. `SF032-DALW-NOISE-01` — `3` isolated stray LiDAR outliers (verifies `minClusterPoints` noise rejection)
  5. `SF032-DALW-OCCLUDED-01` — Designated station element intentionally omitted (verifies `INCONCLUSIVE_NO_SCAN_COVERAGE`)

## Regenerating Locally
```bash
python generate_synthetic_point_cloud.py
```
Requires Python 3.11+ with `ifcopenshell`, `numpy`, and `pyproj`.
