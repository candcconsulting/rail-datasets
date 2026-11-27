"""
qa_alignment_checks.py
----------------------
Independent checks on the GENERATED IFC files (reads the IFC back with IfcOpenShell; it does
not trust the generator). Run after build_rail_dataset.py:

    python qa_alignment_checks.py

Checks
 1. IfcAlignment semantics in the track model match track_alignment.json (segment types,
    lengths, radii, start points).
 2. Rails are single continuous elements; rail mesh has no vertical or lateral steps.
 3. The track extends well beyond both ends of every platform.
 4. Platform edge offset from the nearest running edge (target 730 mm) and platform height
    above rail (target 915 mm), measured on the platform geometry.
 5. No station / lineside element intrudes into a simple 1.60 m half-width envelope around
    either track centreline between rail level and 4.5 m (except track-bed items).
 6. Pairwise bounding-box clashes between station items (AR / ES / EP / ST models).
 7. Georeferencing consistency across all containers.

This is a geometric sanity check for a TEST dataset - it is not a gauging or clearance
assessment to any Network Rail standard.
"""
import glob
import math
import os
import sys

import ifcopenshell
import ifcopenshell.geom

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(HERE)
from track_alignment import load_alignment_set, TRACK_CENTRES, TRACK_GAUGE  # noqa: E402

tr0 = ifcopenshell.open(os.path.join(HERE, "DALW-CCS-RUT-00-M3-TR-0001.ifc"))
mc0 = tr0.by_type("IfcMapConversion")[0]
E0, N0, Z0 = mc0.Eastings, mc0.Northings, mc0.OrthogonalHeight
GRID_CONV_RAD = math.atan2(mc0.XAxisOrdinate, mc0.XAxisAbscissa)
AS = load_alignment_set(origin=(E0, N0, Z0), rotate_rad=-GRID_CONV_RAD)
ROUTE = AS.route
HALF = TRACK_CENTRES / 2.0
results = []


def report(name, ok, detail):
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def f(name):
    return os.path.join(HERE, name)


settings = ifcopenshell.geom.settings()
settings.set("use-world-coords", True)


def product_vertices(model, products):
    out = {}
    for p in products:
        if not p.Representation:
            continue
        try:
            shp = ifcopenshell.geom.create_shape(settings, p)
        except Exception:
            continue
        v = shp.geometry.verts
        out[p] = [(v[i], v[i + 1], v[i + 2]) for i in range(0, len(v), 3)]
    return out


def to_route(x, y, z):
    s, v = ROUTE.h.project(x, y)
    return s, v, z - ROUTE.v.z(s)


def track_dist(x, y):
    """Distance from the nearest track centreline (tracks are fitted independently)."""
    return min(abs(trk.h.project(x, y)[1]) for trk in AS.tracks.values())


# ---------------------------------------------------------------------------------------
# 1. IfcAlignment semantics
# ---------------------------------------------------------------------------------------
tr = ifcopenshell.open(f("DALW-CCS-RUT-00-M3-TR-0001.ifc"))
aligns = tr.by_type("IfcAlignment")
report("1a IfcAlignment count", len(aligns) == 2, f"{len(aligns)} alignments: {[a.Name for a in aligns]}")
for a in aligns:
    key = "UP" if "Up" in a.Name else "DOWN"
    trk = AS.tracks[key]
    hor = [r for r in tr.by_type("IfcAlignmentHorizontal") if any(
        rel.RelatingObject == a for rel in r.Nests)]
    segs = []
    if hor:
        for rel in hor[0].IsNestedBy:
            for o in rel.RelatedObjects:
                if o.is_a("IfcAlignmentSegment"):
                    segs.append(o.DesignParameters)
    py = trk.h.segments
    segs_nz = [g for g in segs if g.SegmentLength > 1e-6]
    worst = 0.0
    n_ok = len(segs_nz) == len(py)
    if n_ok:
        for g, s in zip(segs_nz, py):
            worst = max(worst, abs(g.SegmentLength - s["length"]),
                        math.hypot(g.StartPoint.Coordinates[0] - s["x0"], g.StartPoint.Coordinates[1] - s["y0"]))
            if s["type"] == "ARC":
                worst = max(worst, abs(abs(g.StartRadiusOfCurvature) - s["radius"]))
    report(f"1b {a.Name} horizontal layout", n_ok and worst < 0.005,
           f"{len(segs_nz)} IFC segments vs {len(py)} evaluator segments, worst diff {worst * 1000:.2f} mm")
    lay = [r.Name for r in tr.by_type("IfcPresentationLayerAssignment")
           if any(getattr(i, "OfProductRepresentation", None) and i in a.Representation.Representations for i in r.AssignedItems)]
    report(f"1c {a.Name} CAD level", "RT-Ss_80_70_70-M-RailTrackCentreline3D" in lay, f"layers: {lay}")

# ---------------------------------------------------------------------------------------
# 2. Rail continuity
# ---------------------------------------------------------------------------------------
rails = tr.by_type("IfcRail")
report("2a Running rails", len(rails) == 4, f"{len(rails)} IfcRail elements: {[r.Name for r in rails]}")
for r in rails:
    items = r.Representation.Representations[0].Items
    fs = items[0]
    pts = fs.Coordinates.CoordList
    m = 12  # profile vertex count
    tops = [pts[i * m + 6] for i in range(len(pts) // m)]   # a head vertex per frame
    max_dz, max_lat, max_gap = 0.0, 0.0, 0.0
    for a_, b_ in zip(tops, tops[1:]):
        ds = math.hypot(b_[0] - a_[0], b_[1] - a_[1])
        max_gap = max(max_gap, ds)
        max_dz = max(max_dz, abs(b_[2] - a_[2]) / max(ds, 1e-6))
    # lateral smoothness: offset of every frame from the track centreline must be constant
    key = "UP" if r.Name.startswith("Up") else "DOWN"
    offs = [abs(AS.tracks[key].h.project(p[0], p[1])[1]) for p in tops[::5]]
    spread = max(offs) - min(offs)
    report(f"2b {r.Name} continuity", len(items) == 1 and max_dz < 0.01 and spread < 0.002,
           f"{len(items)} item, {len(tops)} frames, max frame gap {max_gap:.1f} m, max grade {max_dz * 100:.3f}%, "
           f"lateral offset spread {spread * 1000:.2f} mm")

# ---------------------------------------------------------------------------------------
# 3. Track extent vs platforms
# ---------------------------------------------------------------------------------------
for code, sd in AS.stations.items():
    for pl, p in sd["platforms"].items():
        before, after = p["s_start"], ROUTE.length - p["s_end"]
        report(f"3 Track extent {code} {pl}", before > 100 and after > 100,
               f"track runs {before:.0f} m before and {after:.0f} m beyond the platform")

# ---------------------------------------------------------------------------------------
# 4 & 5. Platform geometry and track envelope
# ---------------------------------------------------------------------------------------
EDGE_TARGET = 0.730
for code in ("DIN", "ALW"):
    cv = ifcopenshell.open(f(f"DALW-CCS-{code}-01-M3-CV-0001.ifc"))
    verts = product_vertices(cv, cv.by_type("IfcElement"))
    for plat_name in ("Platform_1", "Platform_2"):
        coper = [p for p in verts if p.Name.endswith(f"{plat_name}_Coping_Stones")][0]
        offs, tops = [], []
        for (x, y, z) in verts[coper]:
            s, v, dz = to_route(x, y, z)
            offs.append(track_dist(x, y) - TRACK_GAUGE / 2.0)
            tops.append(dz)
        report(f"4 {code} {plat_name} edge offset / height",
               abs(min(offs) - EDGE_TARGET) < 0.003 and abs(max(tops) - 0.915) < 0.003,
               f"edge {min(offs) * 1000:.1f} mm from running edge (target 730), top {max(tops) * 1000:.1f} mm above rail (target 915)")
    worst = (9.9, None)
    for p, vs in verts.items():
        for (x, y, z) in vs[::3]:
            s, v, dz = to_route(x, y, z)
            if -0.05 < dz < 4.5:
                d = track_dist(x, y)
                if d < worst[0]:
                    worst = (d, p.Name)
    report(f"5 {code} platform vs track envelope", worst[0] >= 1.4475 - 0.002,
           f"closest platform vertex {worst[0]:.3f} m from a track centreline ({worst[1]}); "
           f"minimum allowed = half gauge + 730 mm = 1.4475 m")

for fname, label in [("DALW-CCS-DIN-01-M3-AR-0001.ifc", "DIN AR"), ("DALW-CCS-ALW-01-M3-AR-0001.ifc", "ALW AR"),
                     ("DALW-CCS-RUT-ZZ-M3-ES-0001.ifc", "ES"), ("DALW-CCS-RUT-01-M3-EP-0001.ifc", "EP"),
                     ("DALW-CCS-RUT-00-M3-CV-0001.ifc", "Route CV"),
                     ("DALW-CCS-DIN-ZZ-M3-ST-0001.ifc", "DIN ST"), ("DALW-CCS-ALW-ZZ-M3-ST-0001.ifc", "ALW ST")]:
    md = ifcopenshell.open(f(fname))
    prods = [p for p in md.by_type("IfcElement") if not (p.is_a("IfcTrackElement") or (p.Name or "").startswith("AWS_")
             or (p.is_a("IfcSlab") and "Crossing" in (p.Name or "")))]   # track-bed items sit in the four-foot by design
    verts = product_vertices(md, prods)
    bad = []
    for p, vs in verts.items():
        dmin = 9.9
        stride = max(2, len(vs) // 4000)   # long route fences: sample ~4000 vertices
        for (x, y, z) in vs[::stride]:
            s, v, dz = to_route(x, y, z)
            if 0.0 < dz < 4.5:
                dmin = min(dmin, track_dist(x, y))
        if dmin < 1.60:
            bad.append(f"{p.Name} ({dmin:.2f} m)")
    report(f"5 {label} items vs 1.60 m track envelope (0-4.5 m above rail)", not bad,
           "none inside" if not bad else "; ".join(bad[:8]))

# ---------------------------------------------------------------------------------------
# 6. Station item clashes (axis-aligned boxes in the route frame)
# ---------------------------------------------------------------------------------------
for code in ("DIN", "ALW"):
    boxes = []
    for fname in [f"DALW-CCS-{code}-01-M3-AR-0001.ifc", "DALW-CCS-RUT-ZZ-M3-ES-0001.ifc",
                  "DALW-CCS-RUT-01-M3-EP-0001.ifc", f"DALW-CCS-{code}-ZZ-M3-ST-0001.ifc"]:
        md = ifcopenshell.open(f(fname))
        prods = [p for p in md.by_type("IfcElement") if (p.Name or "").startswith(code) or "ST-0001" in fname]
        for p, vs in product_vertices(md, prods).items():
            sv = [to_route(*q) for q in vs]
            boxes.append((f"{os.path.basename(fname)[9:12]}:{p.Name}",
                          min(a[0] for a in sv), max(a[0] for a in sv), min(a[1] for a in sv),
                          max(a[1] for a in sv), min(a[2] for a in sv), max(a[2] for a in sv)))
    clashes = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            ov = [min(a[k + 1], b[k + 1]) - max(a[k], b[k]) for k in (1, 3, 5)]
            if all(o > 0.01 for o in ov):
                clashes.append(f"{a[0]} x {b[0]}")
    report(f"6 {code} station item box clashes", not clashes,
           f"{len(boxes)} items, {len(clashes)} overlaps" + (": " + "; ".join(clashes[:10]) if clashes else ""))

# ---------------------------------------------------------------------------------------
# 7. Georeferencing consistency
# ---------------------------------------------------------------------------------------
sig = set()
for path in sorted(glob.glob(f("DALW-*.ifc"))):
    md = ifcopenshell.open(path)
    mc = md.by_type("IfcMapConversion")
    ctx = [c for c in md.by_type("IfcGeometricRepresentationContext") if not c.is_a("IfcGeometricRepresentationSubContext")]
    tn = ctx[0].TrueNorth.DirectionRatios if ctx and ctx[0].TrueNorth else None
    site = md.by_type("IfcSite")[0]
    lat_ok = len({math.copysign(1, c) for c in site.RefLatitude if c}) == 1
    lon_ok = len({math.copysign(1, c) for c in site.RefLongitude if c}) == 1
    sig.add((mc[0].Eastings, mc[0].Northings, mc[0].OrthogonalHeight,
             round(mc[0].XAxisAbscissa, 6), round(mc[0].XAxisOrdinate, 6),
             tn and tuple(round(t, 6) for t in tn),
             tuple(site.RefLatitude), tuple(site.RefLongitude), lat_ok and lon_ok))
report("7 Georeferencing identical in all containers", len(sig) == 1 and all(s[-1] for s in sig),
       f"{len(sig)} distinct signature(s): {sorted(sig)[:2]}")

# ---------------------------------------------------------------------------------------
# 8. Fitted track alignments vs the Network Rail GTCL source (read independently)
# ---------------------------------------------------------------------------------------
src = AS.data.get("source", {}).get("path")
if src and os.path.exists(src):
    import sqlite3
    from shapely import wkb
    from shapely.geometry import Point
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    for key, trk in AS.tracks.items():
        meta = AS.data["tracks"][key]["nr_gtcl"]
        blob = con.execute("select geom from NWR_GTCL where ASSET_ID = ?", (meta["ASSET_ID"],)).fetchone()[0]
        env = (blob[3] >> 1) & 7
        ls = wkb.loads(bytes(blob[8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[env]:]))
        devs = []
        s_ = 0.0
        ca, sa = mc0.XAxisAbscissa, mc0.XAxisOrdinate
        while s_ <= trk.length:
            x, y, _ = trk.h.point(s_)
            e_bng = E0 + ca * x - sa * y
            n_bng = N0 + sa * x + ca * y
            devs.append(ls.distance(Point(e_bng, n_bng)))
            s_ += 5.0
        report(f"8 {trk.name} vs NR GTCL {meta['ELR']}/{meta['TRACK_ID']}", max(devs) < 0.35,
               f"max {max(devs):.3f} m, mean {sum(devs) / len(devs):.3f} m over {len(devs)} samples "
               f"(GTCL stated accuracy for SOURCE '{meta['SOURCE']}': see track_alignment.json)")

print("\nSUMMARY: %d passed, %d failed" % (sum(1 for r in results if r[1]), sum(1 for r in results if not r[1])))
