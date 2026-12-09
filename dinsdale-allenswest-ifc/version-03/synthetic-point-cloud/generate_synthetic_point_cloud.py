"""
Generates a realistic, C&C-owned synthetic LiDAR point cloud (Cesium 3D Tiles 1.0 `.pnts`
octree + `tileset.json` + `seeded_defects_manifest.json`) directly from the DALW
(Dinsdale to Allens West) IFC4X3 rail corridor models.

- Uses exact IfcMapConversion (EPSG:27700 OSGB36 / ODN) -> WGS84 ECEF (EPSG:4978) via pyproj.
- Applies area-weighted uniform barycentric surface sampling + realistic 6 mm Gaussian LiDAR noise.
- Injects 5 documented ground-truth rail defects for SF-032 Phase 1 & Phase 2 verification.
"""
import json
import math
import os
import struct
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape
import numpy as np
from pyproj import Transformer

SCRIPT_DIR = Path(__file__).resolve().parent
IFC_DIR = SCRIPT_DIR.parent  # version-03/
TILES_DIR = SCRIPT_DIR / "3dtiles"
(TILES_DIR / "tiles").mkdir(parents=True, exist_ok=True)

# Target densities (pts/m^2) balanced for crisp visual quality + fast browser streaming + GitHub-friendly size
STATION_DENSITY = 30.0    # Platforms, canopies, shelters, bridges, signs
TRACK_DENSITY = 5.0       # Long rails, sleepers, ballast, corridor civil works
TERRAIN_DENSITY = 0.3     # Wide corridor ground/terrain mesh (-GS-)
NOISE_SIGMA_M = 0.006     # 6 mm Gaussian range noise (mobile rail LiDAR)


def color_for_element(ifc_type: str, label: str, rng: np.random.Generator) -> np.ndarray:
    low = f"{ifc_type} {label}".lower()
    if "coper" in low or "tactile" in low:
        base = np.array([225, 195, 55], dtype=np.float32)    # Safety yellow coper/tactile
    elif "rail" in low and "guard" not in low:
        base = np.array([155, 160, 168], dtype=np.float32)   # Steel rail
    elif "sleeper" in low:
        base = np.array([170, 165, 155], dtype=np.float32)   # Concrete sleeper
    elif "ballast" in low or "trackbed" in low:
        base = np.array([115, 108, 100], dtype=np.float32)   # Granite ballast
    elif "platform" in low or "slab" in low:
        base = np.array([145, 148, 152], dtype=np.float32)   # Concrete platform deck
    elif "canopy" in low or "shelter" in low or "roof" in low:
        base = np.array([75, 105, 145], dtype=np.float32)    # Painted station steelwork
    elif "bridge" in low or "abutment" in low or "wall" in low:
        base = np.array([150, 128, 112], dtype=np.float32)   # Masonry / concrete structure
    elif "signal" in low or "sign" in low:
        base = np.array([210, 65, 55], dtype=np.float32)     # Signal / signage accent
    elif "mast" in low or "ole" in low or "pole" in low or "column" in low:
        base = np.array([180, 188, 195], dtype=np.float32)   # Galvanized steel
    elif "terrain" in low or "ground" in low or "embankment" in low or "site" in low:
        base = np.array([92, 122, 78], dtype=np.float32)     # Grass / embankment
    else:
        base = np.array([138, 142, 146], dtype=np.float32)
    jitter = rng.uniform(-12.0, 12.0, size=3).astype(np.float32)
    return np.clip(base + jitter, 0, 255)


def sample_triangles_uniform(
    verts_abc: np.ndarray,
    density_pts_per_m2: float,
    noise_sigma_m: float,
    rng: np.random.Generator,
):
    A, B, C = verts_abc[:, 0], verts_abc[:, 1], verts_abc[:, 2]
    AB, AC = B - A, C - A
    cross = np.cross(AB, AC)
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    valid = areas > 1e-7
    if not np.any(valid):
        return np.empty((0, 3), dtype=np.float64)

    A, AB, AC, areas = A[valid], AB[valid], AC[valid], areas[valid]
    normals = cross[valid] / (2.0 * areas[:, None])

    counts = rng.poisson(np.clip(areas * density_pts_per_m2, 0.0, 50000.0))
    tri_idx = np.repeat(np.arange(len(A)), counts)
    if len(tri_idx) == 0:
        return np.empty((0, 3), dtype=np.float64)

    r1 = rng.random(len(tri_idx))
    r2 = rng.random(len(tri_idx))
    fold = (r1 + r2) > 1.0
    r1[fold] = 1.0 - r1[fold]
    r2[fold] = 1.0 - r2[fold]

    pts = A[tri_idx] + r1[:, None] * AB[tri_idx] + r2[:, None] * AC[tri_idx]
    if noise_sigma_m > 0:
        pts += rng.normal(0.0, noise_sigma_m, size=(len(pts), 1)) * normals[tri_idx]
    return pts


def write_pnts(path: Path, xyz: np.ndarray, rgb: np.ndarray):
    n = len(xyz)
    center = xyz.mean(axis=0).astype(np.float64)
    rel_pos = (xyz - center).astype(np.float32)
    rgb_u8 = np.clip(rgb, 0, 255).astype(np.uint8)

    pos_bytes = rel_pos.tobytes()
    rgb_bytes = rgb_u8.tobytes()
    ft_bin = pos_bytes + rgb_bytes
    ft_bin += b"\x00" * ((8 - (len(ft_bin) % 8)) % 8)

    ft_json_obj = {
        "POINTS_LENGTH": int(n),
        "RTC_CENTER": [float(center[0]), float(center[1]), float(center[2])],
        "POSITION": {"byteOffset": 0},
        "RGB": {"byteOffset": len(pos_bytes)},
    }
    ft_json = json.dumps(ft_json_obj, separators=(",", ":")).encode("utf-8")
    ft_json += b" " * ((8 - ((28 + len(ft_json)) % 8)) % 8)

    total_len = 28 + len(ft_json) + len(ft_bin)
    header = struct.pack("<4sIIIIII", b"pnts", 1, total_len, len(ft_json), len(ft_bin), 0, 0)
    with open(path, "wb") as f:
        f.write(header)
        f.write(ft_json)
        f.write(ft_bin)


def bbox_to_cesium_box(bmin: np.ndarray, bmax: np.ndarray):
    c = (bmin + bmax) * 0.5
    h = np.maximum((bmax - bmin) * 0.5, 0.05)
    return [
        float(c[0]), float(c[1]), float(c[2]),
        float(h[0]), 0.0, 0.0,
        0.0, float(h[1]), 0.0,
        0.0, 0.0, float(h[2]),
    ]


def build_octree(xyz: np.ndarray, rgb: np.ndarray, max_leaf_pts: int = 35000, max_depth: int = 5):
    tile_counter = [0]

    def recurse(indices: np.ndarray, depth: int):
        pts = xyz[indices]
        bmin = pts.min(axis=0)
        bmax = pts.max(axis=0)
        diag = float(np.linalg.norm(bmax - bmin))
        tid = tile_counter[0]
        tile_counter[0] += 1
        rel_uri = f"tiles/t_{tid}.pnts"

        if len(indices) <= max_leaf_pts or depth >= max_depth:
            write_pnts(TILES_DIR / rel_uri, pts, rgb[indices])
            return {
                "boundingVolume": {"box": bbox_to_cesium_box(bmin, bmax)},
                "geometricError": 0.0,
                "content": {"uri": rel_uri},
            }

        rng = np.random.default_rng(1000 + tid)
        perm = rng.permutation(len(indices))
        parent_n = min(max_leaf_pts // 2, max(2000, len(indices) // 6))
        parent_idx = indices[perm[:parent_n]]
        rem_idx = indices[perm[parent_n:]]

        write_pnts(TILES_DIR / rel_uri, xyz[parent_idx], rgb[parent_idx])

        mid = (bmin + bmax) * 0.5
        rem_pts = xyz[rem_idx]
        children = []
        for ox in (0, 1):
            for oy in (0, 1):
                for oz in (0, 1):
                    mask = (
                        ((rem_pts[:, 0] >= mid[0]) if ox else (rem_pts[:, 0] < mid[0]))
                        & ((rem_pts[:, 1] >= mid[1]) if oy else (rem_pts[:, 1] < mid[1]))
                        & ((rem_pts[:, 2] >= mid[2]) if oz else (rem_pts[:, 2] < mid[2]))
                    )
                    sub = rem_idx[mask]
                    if len(sub) > 0:
                        children.append(recurse(sub, depth + 1))

        return {
            "boundingVolume": {"box": bbox_to_cesium_box(bmin, bmax)},
            "geometricError": round(diag / (16.0 * (depth + 1)), 4),
            "refine": "ADD",
            "content": {"uri": rel_uri},
            "children": children,
        }

    return recurse(np.arange(len(xyz)), 0)


def main():
    rng = np.random.default_rng(20261209)
    ifc_files = sorted(IFC_DIR.glob("DALW-*.ifc"))
    if not ifc_files:
        raise FileNotFoundError(f"No DALW-*.ifc files found in {IFC_DIR}")

    # Read canonical IfcMapConversion from first IFC
    ref_ifc = ifcopenshell.open(str(ifc_files[0]))
    mc = ref_ifc.by_type("IfcMapConversion")[0]
    eastings = float(mc.Eastings)
    northings = float(mc.Northings)
    ortho_h = float(mc.OrthogonalHeight)
    cos_t = float(mc.XAxisAbscissa if mc.XAxisAbscissa is not None else 1.0)
    sin_t = float(mc.XAxisOrdinate if mc.XAxisOrdinate is not None else 0.0)
    scale = float(mc.Scale if mc.Scale is not None else 1.0)
    print(f"MapConversion (EPSG:27700): E={eastings}, N={northings}, H={ortho_h}, cos={cos_t:.6f}, sin={sin_t:.6f}")

    settings = ifcopenshell.geom.settings()
    # Keep USE_WORLD_COORDS=False so IfcMappedItem (24k sleepers / 5k fence posts) tessellate ONCE!
    settings.set(settings.USE_WORLD_COORDS, False)

    all_local_pts = []
    all_rgb = []
    seeded_defects = []

    shifted_coper_done = False
    clash_anchor = None
    cabinet_anchor = None
    outlier_anchor = None
    occluded_element = None

    for ifc_path in ifc_files:
        # Skip GS spatial corridor / precinct zone container (non-physical space volumes)
        if "-GS-" in ifc_path.name:
            print(f"  Skipped {ifc_path.name:34s} (Corridor / Precinct spatial zones)", flush=True)
            continue

        is_station = ("-DIN-" in ifc_path.name) or ("-ALW-" in ifc_path.name)
        density = STATION_DENSITY if is_station else TRACK_DENSITY
        ifc = ifcopenshell.open(str(ifc_path))
        file_pts = 0

        exclude_types = [
            "IfcOpeningElement",
            "IfcSpace",
            "IfcSpatialZone",
            "IfcSpatialElement",
            "IfcSpatialStructureElement",
        ]
        if "-RUT-00-M3-CV-" in ifc_path.name:
            exclude_types.append("IfcRailing")
        iterator = ifcopenshell.geom.iterator(settings, ifc, min(8, os.cpu_count() or 4), exclude=exclude_types)
        if iterator.initialize():
            while True:
                shape = iterator.get()
                el = ifc.by_id(shape.id)
                label = getattr(el, "Name", "") or ""
                low_label = label.lower()
                is_space_volume = (
                    el.is_a("IfcOpeningElement")
                    or el.is_a("IfcSpatialElement")
                    or any(k in low_label for k in ("corridor", "precinct", "zone", "envelope", "clearance", "gauge"))
                )
                if not is_space_volume:
                    ifc_type = el.is_a()

                    if occluded_element is None and is_station and ("shelter" in label.lower() or "bench" in label.lower()):
                        occluded_element = {
                            "id": "SF032-DALW-OCCLUDED-01",
                            "type": "INCONCLUSIVE_NO_SCAN_COVERAGE",
                            "file": ifc_path.name,
                            "globalId": el.GlobalId,
                            "elementName": label,
                            "description": "100% of surface points intentionally omitted to simulate scanner shadow zone.",
                        }
                    else:
                        v_local = np.array(shape.geometry.verts, dtype=np.float64).reshape(-1, 3)
                        f = np.array(shape.geometry.faces, dtype=np.int32).reshape(-1, 3)
                        if len(f) > 0:
                            mat4 = ifcopenshell.util.shape.get_shape_matrix(shape)
                            v = (np.hstack([v_local, np.ones((len(v_local), 1))]) @ mat4.T)[:, :3]
                            tris = v[f]
                            pts = sample_triangles_uniform(tris, density, NOISE_SIGMA_M, rng)
                            if len(pts) > 0:
                                if not shifted_coper_done and "-DIN-" in ifc_path.name and ("platform" in label.lower() or "coper" in label.lower()):
                                    pts[:, 1] += 0.080
                                    shifted_coper_done = True
                                    centroid = pts.mean(axis=0)
                                    seeded_defects.append({
                                        "id": "SF032-DALW-SHIFT-01",
                                        "type": "AS_BUILT_DEVIATION",
                                        "file": ifc_path.name,
                                        "globalId": el.GlobalId,
                                        "elementName": label,
                                        "shiftMm": 80.0,
                                        "localCentroid": [round(float(x), 3) for x in centroid],
                                        "description": "Platform surface shifted +80 mm laterally (exceeds 25 mm tolerance).",
                                    })
                                    cabinet_anchor = centroid.copy()

                                if clash_anchor is None and "-ALW-" in ifc_path.name and ("platform" in label.lower() or "coper" in label.lower()):
                                    clash_anchor = pts.mean(axis=0).copy()

                                if outlier_anchor is None and "-DIN-" in ifc_path.name and len(pts) > 50:
                                    outlier_anchor = pts.mean(axis=0).copy()

                                base_col = color_for_element(ifc_type, label, rng)
                                cols = np.clip(
                                    base_col + rng.normal(0.0, 6.0, size=(len(pts), 3)),
                                    0, 255,
                                ).astype(np.uint8)

                                all_local_pts.append(pts)
                                all_rgb.append(cols)
                                file_pts += len(pts)

                if not iterator.next():
                    break

        print(f"  Sampled {ifc_path.name:34s} -> {file_pts:>8,} pts", flush=True)

    # Defect 1: Seed 180 mm overhanging vegetation/obstruction clash at Allens West
    if clash_anchor is not None:
        n_clash = 300
        clash_pts = clash_anchor + np.column_stack([
            rng.uniform(-0.8, 0.8, n_clash),
            rng.uniform(-0.35, 0.18, n_clash),
            rng.uniform(0.2, 1.4, n_clash),
        ])
        clash_rgb = np.tile(np.array([45, 145, 55], dtype=np.uint8), (n_clash, 1))
        all_local_pts.append(clash_pts)
        all_rgb.append(clash_rgb)
        seeded_defects.append({
            "id": "SF032-DALW-CLASH-01",
            "type": "INTRUSION_CLASH",
            "pointCount": n_clash,
            "localCentroid": [round(float(x), 3) for x in clash_pts.mean(axis=0)],
            "description": "Synthetic overhanging vegetation cluster (~180 mm intrusion at Allens West platform edge).",
        })

    # Defect 3: Seed unmodelled trackside equipment cabinet on Dinsdale platform
    if cabinet_anchor is not None:
        n_cab = 350
        cab_origin = cabinet_anchor + np.array([3.5, 1.2, 0.8])
        cab_pts = cab_origin + np.column_stack([
            rng.uniform(-0.6, 0.6, n_cab),
            rng.uniform(-0.4, 0.4, n_cab),
            rng.uniform(-0.8, 0.8, n_cab),
        ])
        cab_rgb = np.tile(np.array([235, 130, 35], dtype=np.uint8), (n_cab, 1))
        all_local_pts.append(cab_pts)
        all_rgb.append(cab_rgb)
        seeded_defects.append({
            "id": "SF032-DALW-UNMODELLED-01",
            "type": "UNMODELLED_REALITY",
            "pointCount": n_cab,
            "localCentroid": [round(float(x), 3) for x in cab_origin],
            "description": "Unmodelled 1.2m x 0.8m x 1.6m orange/grey equipment cabinet on Dinsdale platform.",
        })

    # Defect 4: Seed 3 isolated stray LiDAR outliers (must be filtered by minClusterPoints)
    if outlier_anchor is not None:
        stray_pts = outlier_anchor + np.array([[0.0, 0.0, 0.5], [0.5, 0.0, 0.7], [-0.5, 0.0, 0.6]])
        stray_rgb = np.full((3, 3), 255, dtype=np.uint8)
        all_local_pts.append(stray_pts)
        all_rgb.append(stray_rgb)
        seeded_defects.append({
            "id": "SF032-DALW-NOISE-01",
            "type": "ISOLATED_NOISE_OUTLIER",
            "pointCount": 3,
            "localCentroid": [round(float(x), 3) for x in outlier_anchor],
            "description": "3 isolated stray points to verify minClusterPoints noise rejection.",
        })

    if occluded_element:
        seeded_defects.append(occluded_element)

    local_xyz = np.vstack(all_local_pts)
    rgb = np.vstack(all_rgb)
    print(f"\nTotal synthetic DALW points: {len(local_xyz):,}")

    # Transform local IFC coords -> EPSG:27700 (E, N, H) -> WGS84 ECEF (EPSG:4978)
    # Note: iTwin IFC Connector syncs DALW vertical datum at 0.0m (without adding IfcMapConversion.OrthogonalHeight=55.2m)
    E = eastings + (local_xyz[:, 0] * cos_t - local_xyz[:, 1] * sin_t) * scale
    N = northings + (local_xyz[:, 0] * sin_t + local_xyz[:, 1] * cos_t) * scale
    H = local_xyz[:, 2]

    to_ecef = Transformer.from_crs("EPSG:27700", "EPSG:4978", always_xy=True)
    ex, ey, ez = to_ecef.transform(E, N, H)
    ecef_xyz = np.column_stack([ex, ey, ez])

    # Center tileset at corridor ECEF mean using identity rotation + translation root.transform
    # (preserves exact EPSG:27700 -> WGS84 Helmert shift with sub-mm float32 precision!)
    ecef_origin = ecef_xyz.mean(axis=0)
    rel_xyz = ecef_xyz - ecef_origin

    print("Building Cesium 3D Tiles 1.0 octree (.pnts)...")
    # Clear old tiles if re-running
    for old in (TILES_DIR / "tiles").glob("*.pnts"):
        old.unlink()

    root = build_octree(rel_xyz, rgb)
    root["transform"] = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        float(ecef_origin[0]), float(ecef_origin[1]), float(ecef_origin[2]), 1.0,
    ]

    tileset = {
        "asset": {
            "version": "1.0",
            "tilesetVersion": "1.0.0-dalw-synthetic-lidar",
        },
        "geometricError": 512.0,
        "root": root,
    }
    (TILES_DIR / "tileset.json").write_text(json.dumps(tileset, indent=2), encoding="utf-8")

    # Compute geographic extent for Bentley Reality Management metadata
    to_wgs84 = Transformer.from_crs("EPSG:27700", "EPSG:4326", always_xy=True)
    lons, lats = to_wgs84.transform(
        np.array([E.min(), E.max()]),
        np.array([N.min(), N.max()]),
    )
    manifest = {
        "dataset": "DALW Synthetic LiDAR Point Cloud (C&C Solutions)",
        "source": "dinsdale-allenswest-ifc/version-03 (11 IFC4X3 models)",
        "license": "C&C Solutions / C&C Consulting (100% synthetic, commercial-safe)",
        "pointCount": int(len(local_xyz)),
        "noiseSigmaMm": NOISE_SIGMA_M * 1000.0,
        "crsSource": "EPSG:27700 (OSGB36 / ODN)",
        "crsTileset": "EPSG:4978 (WGS84 ECEF)",
        "extent": {
            "southWest": {"latitude": float(lats.min()), "longitude": float(lons.min())},
            "northEast": {"latitude": float(lats.max()), "longitude": float(lons.max())},
        },
        "seededDefects": seeded_defects,
    }
    (SCRIPT_DIR / "seeded_defects_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    tile_files = list((TILES_DIR / "tiles").glob("*.pnts"))
    total_mb = sum(p.stat().st_size for p in tile_files) / 1e6
    print(f"Built {len(tile_files)} .pnts tiles ({total_mb:.2f} MB) + tileset.json + seeded_defects_manifest.json")


if __name__ == "__main__":
    main()
