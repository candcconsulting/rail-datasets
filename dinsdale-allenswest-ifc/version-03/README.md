# DALW – Dinsdale to Allens West IFC 4.3 Rail Test Dataset

> [!IMPORTANT]
> This is a **synthetic test dataset**. It is built to look and behave like a real Network Rail
> deliverable so that validation, clearance-checking and review workflows can be tested against it.
> It has **not** been surveyed, designed, checked or approved by Network Rail or anyone else.
> Where a standard is mentioned, it tells you **where a nominal value came from**. It does **not**
> mean the dataset has been checked against that standard.

---

## 1. Rules (read before changing anything)

### R1 – One alignment is the source of truth
* `track_alignment.json` (built by `track_alignment.py`) is the **only** source of track geometry.
* Every discipline model takes its positions from it through `build_rail_dataset.py`
  (`ROUTE`, `TRACK_UP`, `TRACK_DOWN`, `station_frame()`, `route_placement()`,
  `platform_placement()`, `route_band()`).
* **Never** hard-code BNG coordinates, bearings or "station centre + straight rotation"
  for anything that has to line up with the track.
* **Never** apply "correction vectors" to source data to make it look right in one viewer.
  If something looks offset in a viewer, fix the georeferencing (see R6) and prove the fix.

### R2 – Rail and platform BIM elements must follow the real alignment
* Each running rail is **one continuous `IfcRail`**, swept along its track alignment. No
  per-segment boxes and no steps.
* Sleepers are `IfcTrackElement` (SLEEPER), typed by one `IfcTrackElementType`, and placed at a
  constant spacing (0.65 m) square to the alignment.
* Ballast is one continuous `IfcCourse` (BALLASTBED) swept along the route centreline.
* Platforms are swept along the alignment of the **track they serve**, so they curve with it. Nominal values:
  * platform edge **730 mm** from the running edge of the nearest rail
    (= 1.4475 m from the served track's centreline)
  * platform top **915 mm** above rail level
  * values taken from RIS-7016-INS. Nothing has been checked against that standard beyond the
    geometry tests in `qa_alignment_checks.py`.
* Platform lengths and positions come from the OpenStreetMap platform outlines. The end ramps sit
  inside those outlines.
* The track must run well past both ends of every platform (QA checks for at least 100 m).
  The track must never start or stop inside a station.
* Platform 1 is on the **south** side and serves the **Up** line (westbound, towards Darlington).
  Platform 2 is on the **north** side and serves the **Down** line (towards Saltburn). This follows
  UK left-hand running and a web check of the Dinsdale platform use. *Verify against the
  Sectional Appendix.*

### R3 – Station items use the component library and are placed on the alignment
* Shelters, footbridges, benches, TVMs, cycle shelters, bins, stiles and so on come from
  `components/generate_detailed_components.py`. They are used as-is and never stretched.
* They are placed with `platform_placement()` (distance behind the platform edge plus a position
  along the platform) or with `station_frame()`. Either way they follow the curved platform and
  stay square to it.
* The footbridge sits at the station reference: the middle of the stretch where **both** platforms
  exist. The zone from −3 m to +12 m around it is kept clear of other items.

### R4 – New civil elements (road bridges, structures, earthworks …)
Alignment-critical work, because clearance checks and NR reviewers will depend on it:
* Position by **distance along the alignment + lateral offset + height above rail level**. Use
  `route_placement()`, `route_band()` and `ROUTE.xyz(s, offset, dz)`.
* Use the correct IFC 4.3 classes. For example: `IfcBridge` + `IfcBridgePart` for road
  overbridges, `IfcEarthworksFill`/`IfcEarthworksCut` for earthworks, `IfcWall` (RETAININGWALL)
  for retaining walls.
* Every new element must pass `qa_alignment_checks.py`. Extend the envelope check for the new
  structure type. Note that the 1.60 m half-width envelope in QA is a **sanity check, not a
  gauging assessment**.
* Record any clearance value you use, and where it came from, in this README.

### R5 – Names, levels and IFC classes follow the GS register
* **`DALW-CCS-ALL-ZZ-DO-GS-0001.md` is the reference** for container file names (ISO 19650), CAD
  level names (section 5.2), Uniclass codes and IFC classes / PredefinedTypes (sections 3 and 5.2).
* `qa_document_conformance.py` compares the generated IFC files against that register. Run it after
  every build; any new level, class or Uniclass code must be added to the register first.
* Track centreline alignments use level **`RT-Ss_80_70_70-M-RailTrackCentreline3D`** (now in the register).
* PredefinedTypes must exist in **IFC4X3_ADD2** (e.g. `IfcRailwayPart` TRACK / PLAINTRACK / LINESIDE).

### R6 – Georeferencing
* EPSG:27700 (OSGB36 / British National Grid). Heights are in m ODN.
* All containers share one `IfcMapConversion` origin: Dinsdale, E 434583.0, N 513428.0,
  Z 55.20.
* Local project coordinates have `+Y` aligned to **True North** (rotated clockwise by the
  origin's grid convergence, ~0.4337°, from Grid North), `IfcGeometricRepresentationContext.TrueNorth = (0, 1)`,
  and `IfcMapConversion` carries `(XAxisAbscissa, XAxisOrdinate) = (cos γ, sin γ) = (0.999971, +0.007565)`
  to rotate back into Grid North (`EPSG:27700`). That way, both strict `IfcMapConversion`
  viewers and viewers that align `+Y` to True North (like Bentley iTwin / OpenRail on Google Maps)
  place the 7.8 km corridor on the exact same real-world track without a 51.5 m drift at Allens West.
* `IfcSite.RefLatitude/RefLongitude` hold the WGS84 position of the origin, with all angle
  components carrying the same sign.
* WGS84 → BNG conversion uses PROJ with the **OSTN15** grid (downloaded through the PROJ network).
  The operation actually used is recorded in `track_alignment.json` → `source.transformation`.
* Most NR routes are held in **Snake Grid**. This dataset uses plain BNG. If Snake Grid is
  needed, reproject the alignment JSON. Do not mix the two.

### R7 – Trust and honesty
* **Never overstate** what the software or the data can do, in articles, specs, UI copy or
  documentation.
* Say "nominal value from X" or "laid out after X". Do **not** say "compliant with X" or
  "certified to X" unless that check has actually been done and recorded.
* `ifcopenshell.validate` passing means schema and attribute checks only. It is not an IDS or MVD
  certification, and the generator now says so.
* Keep §4 (Known limitations) up to date.

---

## 2. Data lineage

| Step | File | Notes |
|---|---|---|
| Track source | `Z:\share\CandCSolutions\Library\NetworkRail\TrackCentreLine\NWR_GTCL*.gpkg` (latest used; currently `NWR_GTCL20261026.gpkg`) | Network Rail **Geospatial Track Centre Line** (Rail Data Marketplace, Open Government Licence). ELR **DSN1**, Track ID **1100** (Up Main) and **2100** (Down Main). Native EPSG:27700, so no datum transformation is applied to the track. Stated accuracy for these links (SOURCE = "Other") is **±1.5 m (95%)**. The GTCL spec says it is "for information only" and must not be used for safety-critical decisions. Contains OS data © Crown copyright and database rights 2026 Ordnance Survey AC0000849662. |
| Platform / station source | `osm_stations.json` | OpenStreetMap platform outlines (ODbL), projected onto the route centreline. GTCL has no platforms. |
| Alignment | `track_alignment.py` → `track_alignment.json` | Each GTCL track is fitted **separately** with tangents + circular arcs (PI method, max deviation 0.30 m, RMS ≈ 0.09 m). The route centreline is fitted midway between the two (0.15 m). Measured track centres: median 4.26 m (P05 3.70, P95 4.57). `python track_alignment.py --osm` runs the older OpenStreetMap method. |
| Geometry helpers | `alignment_geometry.py` | Sweeps sections along the alignment to make closed `IfcTriangulatedFaceSet` meshes. Simplified 56E1 rail section. |
| Models | `build_rail_dataset.py` | Writes all 11 IFC containers. Platforms are swept along the **track they serve**, with the edge 1.4475 m from that track's centreline. |
| QA | `qa_alignment_checks.py`, `qa_document_conformance.py` | Read the IFC files back. Check 8 compares each IfcAlignment against the GTCL line, read directly from the GeoPackage. |
| Superseded | `build_exact_track.py`, `exact_track_centerlines.json` | Kept for history only. **Do not use.** |

Regenerate:
```powershell
python track_alignment.py        # ~20 min (3 fits), only when the GTCL release or fit parameters change
python build_rail_dataset.py     # ~1 min
python qa_alignment_checks.py    # ~6 min
python qa_document_conformance.py
```

### Will it sit on Google Maps / photorealistic tiles?
The track geometry is Network Rail's own BNG geometry: ±1.5 m stated accuracy, fitted to within 0.3 m.
Where it lands in a viewer then depends on the **viewer's OSGB36 → WGS84 transformation**:
* With **OSTN15**, the expected error is well under 1 m on top of the source accuracy.
* With a 7-parameter Helmert, expect a further **2–5 m** of error.
* If the viewer ignores IfcMapConversion and uses IfcSite RefLatitude/RefLongitude + TrueNorth,
  those are now consistent with the map conversion (R6).

Check in your viewer which method it uses before judging the alignment against the imagery.

## 3. Review findings (November 2026) and what was changed

| # | Finding | Cause | Fix |
|---|---|---|---|
| 1 | No centreline alignment in the TR model | Never generated | `IfcAlignment` for Up and Down (horizontal + vertical layouts, `IfcCompositeCurve`/`IfcGradientCurve`) on level `RT-Ss_80_70_70-M-RailTrackCentreline3D`. Referenced into `IfcRailway`. `IfcRelPositions` links it to the rails and sleepers. |
| 2 | Rails visibly stepped | Each rail was hundreds of separate boxes, one per OSM segment. Each box had a constant height (stepped gradient) and unmitred ends | One continuous swept `IfcRail` per rail. Height comes from a smooth vertical profile (parabolic vertical curves). |
| 3 | Ballast/sleepers inconsistent | Ballast ran only along one line, centred on that line. Sleepers were every 0.65 m near stations but every 25 m elsewhere | Continuous ballast under both tracks. Sleepers at 0.65 m along the full route (23,649 instances sharing one mapped type shape). |
| 12 | Alignment only approximated the real railway (OSM, ±1–3 m) | No authoritative source available | Re-derived from Network Rail GTCL (DSN1 1100/2100). Each track is fitted separately, and platforms and signals follow the track they serve. |
| 4 | Track started mid-platform at Dinsdale | OSM extract clipped at E 434400 and the first OSM vertex was inside the platform | Corridor extended to E 434150 … 441800. Track now runs about 270 m beyond the Dinsdale platforms and about 350 m beyond Allens West. |
| 5 | Platforms/ramps collided with the rails | Platform edge was at ±2.55 m from an assumed straight station axis. Real track centres from OSM were ~4 m, so the edge sat inside the track. The station "axis" was also a single straight bearing | Platforms swept along the alignment with the edge at 1.4475 m from the track centreline. QA measures 730 mm from the running edge on the generated geometry. |
| 6 | Allens West badly aligned / platforms straight | `build_exact_track.py` applied a **55 m tapered "correction"** to the OSM track. That vector matches the BNG **grid convergence (0.434°) over the 6.9 km corridor**: a rotation of −0.434° moves Allens West by (+8.3, −51.4) m, against the applied (+9.8, −54.3) m. So the shift was compensating for a viewer that ignored grid convergence, not for an OSM error. The raw OSM track passes within 1–2.5 m of the OSM Allens West station node and through its platform outlines. Allens West also sits on a ~420–530 m radius curve, which straight platforms cannot follow | Shift removed. TrueNorth and RefLat/RefLong corrected (R6). Platforms follow the curve. |
| 7 | `IfcSite.RefLongitude` was `(-1, 28, 1, 668000)` | Mixed signs. IFC requires all components to share the sign, so viewers may read this as about −0.53° | Recomputed from the map-conversion origin with consistent signs. |
| 8 | Up/Down swapped | Script labelled the north track "Up" | North = Down (eastbound), south = Up (westbound), per left-hand running. |
| 9 | Signals/AWS off the track | AWS placed at `x−180 m` in grid X, not along the track. Signals sat at old shifted coordinates | Positioned by distance along the alignment. Signals on the left of the direction of travel, AWS in the four-foot 180 m on the approach. |
| 11 | Levels / Uniclass / classes differed from the GS register (pre-existing: `MD-MD-*` instead of `SU-SU-*`, crossing signs and stiles on the fence level, ~25 Uniclass codes, AWS / totem / feeder pillar classes) | Generator drifted from the register | Generator aligned to the register; `qa_document_conformance.py` added. |
| 10 | Overstated wording | "100% schema compliant", "survey elevation", "official OSTN15" (the grid was not actually used), "conforms to" lists | Wording corrected in the generator. `DALW-CCS-ALL-ZZ-DO-GS-0001.md` now carries a review notice (see Open Questions). |

Previous outputs are archived in `_archive/pre_alignment_fix_<timestamp>/`.

---

## 4. Known limitations (not verified / simplified)

* **Horizontal alignment:** tangents + circular arcs fitted to the NR GTCL lines (max 0.30 m).
  There are **no transition curves and no cant**, so it is **not** an NR design alignment.
  Curves are often short compound arcs, and the S-curve east of Dinsdale fits to R ≈ 211–236 m.
  The GTCL Down Main (2100) is sparsely digitised, with one chord of about 1.7 km.
* **Track centres:** measured from GTCL, not nominal (median 4.26 m). Because the GTCL links
  are ±1.5 m, the spacing variation (3.7–4.6 m) may partly be digitising error.
* **Vertical profile:** **estimated, not surveyed.** Rail level is 55.20 m at Dinsdale and 41.00 m
  at Allens West, with a constant grade between and 300 m vertical curves. The previous values
  were tuned to a Cesium terrain model. Cesium heights may be ellipsoidal rather than ODN (about
  50 m apart here), so the absolute heights should be checked against OS Terrain data.
* **Rail section:** simplified 56E1 (BS113A) outline, assumed. No 1:20 inclination.
  Sleeper and ballast dimensions are nominal and assumed.
* **Ballast:** modelled *below* the sleeper soffit. Crib ballast is not modelled, so sleepers and
  ballast do not clash with each other.
* **Body geometry:** tessellated meshes, chosen for viewer support. The rails are related to the
  alignment by `IfcRelPositions`, but they do **not** use `IfcSectionedSolidHorizontal` or
  `IfcLinearPlacement`.
* **Signals, AWS, location cases:** positions are illustrative. They are not taken from a
  signalling plan.
* **Footbridge at Allens West:** existence and position are not verified.
* **Pedestrian crossing:** the old position was converted back out of the shifted frame and
  projected onto the alignment. Its existence is not verified.
* **CAD levels, Uniclass codes, IFC classes** follow the GS register (R5).
* **Embodied-carbon property values:** illustrative and not verified.

---

## 5. QA (`qa_alignment_checks.py`, latest run)

See `qa_log.txt` for the full output. Latest run (20 Nov 2026): **30 passed, 0 failed**, and
`ifcopenshell.validate` reported 0 issues on all 11 containers. An earlier run found a feeder
pillar clashing with the Dinsdale cycle shelter; the pillar was moved. It checks:
1. IfcAlignment segments in the IFC match the alignment evaluator to within 5 mm.
2. Each rail is a single item, has no steps, and keeps a constant offset from its track.
3. The track runs at least 100 m past every platform.
4. Platform edge is 730 mm from the running edge and the top is 915 mm above rail, measured on
   the generated geometry.
5. No platform, station or lineside item comes inside a 1.60 m half-width envelope around either
   track (from 0 to 4.5 m above rail).
6. Bounding-box clashes between station items.
7. Georeferencing is identical across all containers.

---

## 6. Open questions

2. **Allens West footbridge.** Keep it, or replace it with the actual access arrangement?
3. **Heights.** Can we get OS Terrain 5/50 or survey rail levels to replace the estimated profile?
4. **Snake Grid.** Is a Snake Grid version of the alignment needed for NR reviewers?
