# Dinsdale to Allens West (`DALW`) — IFC 4.3 Version Progression

> [!IMPORTANT]
> This is a **synthetic test dataset**. It is built to look and behave like a real Network Rail deliverable so that validation, clearance-checking, and review workflows can be tested against it. It has **not** been surveyed, designed, checked, or approved by Network Rail or anyone else.

This folder preserves **3 consecutive snapshots** of the 11-container `DALW` IFC 4.3 (`IFC4X3_ADD2`) rail corridor dataset to show the progression from early/flawed geometry to an alignment-driven, georeferenced dataset:

| Version | Date | Source Snapshot | Key Characteristics & Fixes |
|---|---|---|---|
| [`version-01/`](version-01/) | 2026-10-01 | `_archive/pre_alignment_fix_20261120_040553` | **Pre-alignment fix.** No `IfcAlignment` in the Track (`TR`) model; rails built as separate per-segment boxes (stepped vertical profile, unmitred ends); sleepers spaced at 0.65 m near stations and 25 m elsewhere; ballast centred on a single line; track clipped inside Dinsdale platform; platforms built on a straight assumed axis colliding with curved track; 55 m tapered "correction" vector applied in `build_exact_track.py`; mixed signs in `IfcSite.RefLongitude`; Up/Down track naming swapped; signals/AWS placed in grid X rather than along alignment. |
| [`version-02/`](version-02/) | 2026-11-20 | `_archive/osm_alignment_20261126_060926` | **OSM-based `IfcAlignment` rebuild.** Introduced `track_alignment.py` fitting tangents + circular arcs (43 segments per track) to OpenStreetMap track geometry (`track_alignment.json`). Continuous swept `IfcRail` elements, continuous ballast, 0.65 m sleeper spacing along the full route, platforms swept along served track at 730 mm edge offset / 915 mm height, Up/Down corrected, `IfcSite.RefLongitude` signs fixed, and 55 m artificial shift removed. QA: 30/30 checks passed (`qa_log.txt`). |
| [`version-03/`](version-03/) | 2026-11-26 | Current workspace | **GTCL `IfcAlignment` + True North `IfcMapConversion` fix.** Re-derived alignment from Network Rail Geospatial Track Centre Line (GTCL, OGL, ELR `DSN1`, Track IDs `1100` Up Main / `2100` Down Main; 85/87 segments, max 0.30 m fit deviation). Fixed `IfcMapConversion` `(XAxisAbscissa, XAxisOrdinate) = (0.999971, 0.007565)` with `TrueNorth = (0, 1)` to account for +0.4337° BNG grid convergence across the 7.8 km corridor. Aligned CAD levels, Uniclass codes, and IFC classes to `DALW-CCS-ALL-ZZ-DO-GS-0001.md` and added `qa_document_conformance.py`. QA: 32/32 alignment checks passed (`qa_log.txt`). |

## IFC Containers in Each Version

Each version contains the same 11 ISO 19650-named IFC 4.3 containers:

- `DALW-CCS-ALL-ZZ-M3-GS-0001.ifc` — Master spatial federation & georeferencing
- `DALW-CCS-RUT-00-M3-TR-0001.ifc` — Mainline track (`IfcAlignment`, `IfcRail`, sleepers, ballast)
- `DALW-CCS-RUT-00-M3-CV-0001.ifc` — Route boundary fencing & pedestrian crossing
- `DALW-CCS-RUT-01-M3-EP-0001.ifc` — Platform lighting & feeder pillars
- `DALW-CCS-RUT-ZZ-M3-ES-0001.ifc` — Signalling, AWS, TPWS, CIS, signage
- `DALW-CCS-DIN-01-M3-CV-0001.ifc` — Dinsdale Station platforms
- `DALW-CCS-DIN-ZZ-M3-ST-0001.ifc` — Dinsdale Station footbridge
- `DALW-CCS-DIN-01-M3-AR-0001.ifc` — Dinsdale Station shelters, benches, TVM, bins
- `DALW-CCS-ALW-01-M3-CV-0001.ifc` — Allens West Station platforms
- `DALW-CCS-ALW-ZZ-M3-ST-0001.ifc` — Allens West Station footbridge
- `DALW-CCS-ALW-01-M3-AR-0001.ifc` — Allens West Station shelters, benches, TVM, bins
