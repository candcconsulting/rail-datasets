"""
track_alignment.py
------------------
Single source of truth for the DALW track alignment.

1. `python track_alignment.py` (re)derives the alignment from the OpenStreetMap extract
   (osm_rail.json / osm_stations.json) and writes `track_alignment.json`.
2. `build_rail_dataset.py` imports this module (`load_alignment_set()`) so that EVERY
   discipline model (track, platforms, footbridges, amenities, signalling, lighting,
   fencing, corridor envelopes) is positioned from the same alignment geometry.

Method (be honest about what this is):
- Source data is OpenStreetMap (ODbL) railway centrelines, NOT a Network Rail survey or
  a Network Rail design alignment. OSM positional accuracy is typically in the order of
  1-3 m and the two running lines are digitised independently.
- WGS84 -> British National Grid (EPSG:27700) uses PROJ with the OSTN15 NTv2 grid
  (downloaded via the PROJ network CDN). The transformation actually used is recorded
  in the JSON output so this can be checked.
- NO "correction vectors" are applied to the OSM geometry. (An earlier version applied a
  tapered 55 m shift; that shift matches the British National Grid convergence angle
  (~0.43 deg here) over the 6.9 km corridor, i.e. it was compensating for a viewer that
  ignored grid convergence, not for an OSM error. The convergence is now written to
  IfcGeometricRepresentationContext.TrueNorth instead.)
- A single route centreline is taken midway between the two OSM running lines and is
  fitted with a PI-method layout of tangents and circular arcs. The Up and Down track
  alignments are exact parallel offsets of that layout at nominal track centres.
- There are NO transition curves (clothoids) and NO cant. That is a known simplification
  and is NOT compliant with Network Rail track design standards; the geometry is a smooth,
  believable approximation of the real railway, suitable for test data only.
"""

import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ALIGNMENT_JSON = os.path.join(HERE, "track_alignment.json")

# --------------------------------------------------------------------------------------
# Nominal design parameters (documented assumptions, see README.md)
# --------------------------------------------------------------------------------------
TRACK_GAUGE = 1.435              # m, standard gauge (between running edges)
SIX_FOOT = 1.970                 # m, nominal "six foot" between adjacent running edges (assumed)
TRACK_CENTRES = TRACK_GAUGE + SIX_FOOT   # 3.405 m nominal track centres (assumed)
RAIL_HEAD_WIDTH = 0.070          # m, approx. 56E1 head width
RAIL_CL_OFFSET = TRACK_GAUGE / 2.0 + RAIL_HEAD_WIDTH / 2.0  # running edge -> rail centreline
PLATFORM_OFFSET = 0.730          # m, running edge -> platform edge (RIS-7016-INS nominal)
PLATFORM_HEIGHT = 0.915          # m, above rail level (RIS-7016-INS nominal)

# Extent of the modelled corridor (BNG Eastings). Extends well beyond both stations so the
# track never starts/stops inside a platform.
MIN_E = 434150.0
MAX_E = 441800.0
MIN_DESIGN_RADIUS = 150.0        # m, lower bound used when fitting arcs
MAX_OSM_SPACING = 8.0            # m, OSM line pairs further apart than this are ignored

# OSM way sequences for the two running lines (west -> east)
NORTH_LINE_WAYS = [
    365676286, 821218644, 365676309, 365676330, 365676304,
    365676319, 821218642, 365676302, 365676291, 365676299,
    365676322, 821218649, 821218648, 821218646, 84659239,
]
SOUTH_LINE_WAYS = [
    821218645, 365676282, 115700092, 115700100, 94164061,
    821218643, 94163873, 94164098, 94163878, 69711107, 821218651,
    821218647, 821218641, 69711106,
]

# OSM platform ways: (station code, platform, osm way id)
OSM_PLATFORMS = [
    ("DIN", "P1", 115700097),
    ("DIN", "P2", 115700096),
    ("ALW", "P1", 115700098),
    ("ALW", "P2", 115700087),
]
OSM_STATION_NODES = {"DIN": 102223697, "ALW": 4563657321}


# ======================================================================================
# Geometry evaluators (pure python, no dependencies) - used by the dataset generator
# ======================================================================================
def _norm(a):
    while a > math.pi:
        a -= 2 * math.pi
    while a < -math.pi:
        a += 2 * math.pi
    return a


class HorizontalAlignment:
    """Tangent + circular arc layout built with the PI method (same construction as
    ifcopenshell.api.alignment.create_by_pi_method)."""

    def __init__(self, pis, radii):
        assert len(radii) == len(pis) - 2
        self.pis = [tuple(p) for p in pis]
        self.radii = list(radii)
        self.segments = []  # dicts: type LINE/ARC, s0, length, x0, y0, b0, (radius, turn)
        self._build()

    def _build(self):
        pis, radii = self.pis, self.radii
        n = len(pis)
        dirs, legs = [], []
        for i in range(n - 1):
            dx, dy = pis[i + 1][0] - pis[i][0], pis[i + 1][1] - pis[i][1]
            L = math.hypot(dx, dy)
            legs.append(L)
            dirs.append(math.atan2(dy, dx))
        cur = pis[0]
        s = 0.0
        for i in range(1, n - 1):
            b_in, b_out = dirs[i - 1], dirs[i]
            delta = _norm(b_out - b_in)
            R = radii[i - 1]
            T = R * math.tan(abs(delta) / 2.0)
            tc = (pis[i][0] - T * math.cos(b_in), pis[i][1] - T * math.sin(b_in))
            ct = (pis[i][0] + T * math.cos(b_out), pis[i][1] + T * math.sin(b_out))
            Lline = math.hypot(tc[0] - cur[0], tc[1] - cur[1])
            if Lline > 1e-6:
                self.segments.append(dict(type="LINE", s0=s, length=Lline, x0=cur[0], y0=cur[1], b0=b_in))
                s += Lline
            Larc = R * abs(delta)
            if Larc > 1e-6:
                self.segments.append(dict(type="ARC", s0=s, length=Larc, x0=tc[0], y0=tc[1], b0=b_in,
                                          radius=R, turn=1.0 if delta > 0 else -1.0))
                s += Larc
            cur = ct
        Lline = math.hypot(pis[-1][0] - cur[0], pis[-1][1] - cur[1])
        self.segments.append(dict(type="LINE", s0=s, length=Lline, x0=cur[0], y0=cur[1], b0=dirs[-1]))
        s += Lline
        self.length = s

    def _seg(self, s):
        lo, hi = 0, len(self.segments) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.segments[mid]["s0"] <= s:
                lo = mid
            else:
                hi = mid - 1
        return self.segments[lo]

    def point(self, s, offset=0.0):
        """Return (x, y, bearing) at distance-along s, with lateral offset (+ = left)."""
        seg = self._seg(s)
        u = s - seg["s0"]
        b0 = seg["b0"]
        if seg["type"] == "LINE":
            x = seg["x0"] + u * math.cos(b0)
            y = seg["y0"] + u * math.sin(b0)
            b = b0
        else:
            R, k = seg["radius"], seg["turn"]
            # centre is to the left for k=+1, right for k=-1
            cx = seg["x0"] - k * R * math.sin(b0)
            cy = seg["y0"] + k * R * math.cos(b0)
            b = b0 + k * u / R
            x = cx + k * R * math.sin(b)
            y = cy - k * R * math.cos(b)
        if offset:
            x -= offset * math.sin(b)
            y += offset * math.cos(b)
        return x, y, b

    def curvature(self, s):
        seg = self._seg(s)
        return 0.0 if seg["type"] == "LINE" else seg["turn"] / seg["radius"]

    def sample_stations(self, s0=None, s1=None, chord_tol=0.002, max_step=20.0, extra=()):
        """Distances-along for tessellation: exact on tangents, chord tolerance on arcs."""
        s0 = 0.0 if s0 is None else max(0.0, s0)
        s1 = self.length if s1 is None else min(self.length, s1)
        out = {round(s0, 6), round(s1, 6)}
        for seg in self.segments:
            a, b = seg["s0"], seg["s0"] + seg["length"]
            if b < s0 or a > s1:
                continue
            a, b = max(a, s0), min(b, s1)
            out.add(round(a, 6))
            out.add(round(b, 6))
            if seg["type"] == "ARC":
                step = min(max_step, math.sqrt(8.0 * seg["radius"] * chord_tol))
            else:
                step = max_step
            n = max(1, int(math.ceil((b - a) / step)))
            for i in range(1, n):
                out.add(round(a + (b - a) * i / n, 6))
        for e in extra:
            if s0 <= e <= s1:
                out.add(round(e, 6))
        res = []
        for v in sorted(out):          # drop near-duplicate stations (< 5 cm apart)
            if not res or v - res[-1] >= 0.05:
                res.append(v)
        if res[-1] != round(s1, 6):
            res[-1] = round(s1, 6)
        return res

    def project(self, x, y, step=None):
        """Closest distance-along and signed lateral offset (+ = left) of a point
        (analytic closest point on each line / arc segment)."""
        best = (1e18, 0.0)
        for seg in self.segments:
            L, b0 = seg["length"], seg["b0"]
            if seg["type"] == "LINE":
                u = (x - seg["x0"]) * math.cos(b0) + (y - seg["y0"]) * math.sin(b0)
                u = max(0.0, min(L, u))
            else:
                R, k = seg["radius"], seg["turn"]
                cx = seg["x0"] - k * R * math.sin(b0)
                cy = seg["y0"] + k * R * math.cos(b0)
                # bearing of the tangent at the closest point on the full circle
                ang = math.atan2(y - cy, x - cx)          # direction centre -> point
                b = ang + k * math.pi / 2.0                  # tangent bearing at that point
                u = k * _norm(b - b0) * R
                u = max(0.0, min(L, u))
            s = seg["s0"] + u
            px, py, _ = self.point(s)
            d = (px - x) ** 2 + (py - y) ** 2
            if d < best[0]:
                best = (d, s)
        s = best[1]
        px, py, b = self.point(s)
        off = -(x - px) * math.sin(b) + (y - py) * math.cos(b)
        return s, off

    def offset_layout(self, d):
        """PIs + radii of the exact parallel offset (+d = left) of this layout."""
        pis, n = self.pis, len(self.pis)
        dirs = [math.atan2(pis[i + 1][1] - pis[i][1], pis[i + 1][0] - pis[i][0]) for i in range(n - 1)]
        new_pis = []
        for i in range(n):
            if i == 0 or i == n - 1:
                b = dirs[0] if i == 0 else dirs[-1]
                new_pis.append((pis[i][0] - d * math.sin(b), pis[i][1] + d * math.cos(b)))
            else:
                n1 = (-math.sin(dirs[i - 1]), math.cos(dirs[i - 1]))
                n2 = (-math.sin(dirs[i]), math.cos(dirs[i]))
                dot = n1[0] * n2[0] + n1[1] * n2[1]
                mx, my = (n1[0] + n2[0]) / (1 + dot), (n1[1] + n2[1]) / (1 + dot)
                new_pis.append((pis[i][0] + d * mx, pis[i][1] + d * my))
        new_r = []
        for i in range(1, n - 1):
            delta = _norm(dirs[i] - dirs[i - 1])
            new_r.append(self.radii[i - 1] - d * (1.0 if delta > 0 else -1.0))
        return new_pis, new_r


class VerticalProfile:
    """PI-method vertical layout: constant grades joined by symmetric parabolic curves
    (same construction as ifcopenshell layout_vertical_alignment_by_pi_method)."""

    def __init__(self, vpis, lengths):
        assert len(lengths) == len(vpis) - 2
        self.vpis = [tuple(p) for p in vpis]
        self.lengths = list(lengths)

    def z(self, s):
        v = self.vpis
        for i in range(1, len(v) - 1):
            L = self.lengths[i - 1]
            g1 = (v[i][1] - v[i - 1][1]) / (v[i][0] - v[i - 1][0])
            g2 = (v[i + 1][1] - v[i][1]) / (v[i + 1][0] - v[i][0])
            bvc = v[i][0] - L / 2.0
            evc = v[i][0] + L / 2.0
            if bvc <= s <= evc and L > 0:
                zb = v[i][1] - g1 * L / 2.0
                u = s - bvc
                return zb + g1 * u + (g2 - g1) * u * u / (2.0 * L)
        for i in range(len(v) - 1):
            if v[i][0] <= s <= v[i + 1][0] or (i == len(v) - 2):
                g = (v[i + 1][1] - v[i][1]) / (v[i + 1][0] - v[i][0])
                return v[i][1] + g * (s - v[i][0])
        return v[0][1]

    def curve_stations(self, step=5.0):
        out = []
        v = self.vpis
        for i in range(1, len(v) - 1):
            L = self.lengths[i - 1]
            a, b = v[i][0] - L / 2.0, v[i][0] + L / 2.0
            n = max(1, int(math.ceil(L / step)))
            out += [a + (b - a) * k / n for k in range(n + 1)]
        return out


class TrackAlignment:
    """Horizontal + vertical alignment of one track (or the route centreline)."""

    def __init__(self, name, pis, radii, vpis, vlengths, start_station=0.0):
        self.name = name
        self.h = HorizontalAlignment(pis, radii)
        self.v = VerticalProfile(vpis, vlengths)
        self.start_station = start_station

    @property
    def length(self):
        return self.h.length

    def xyz(self, s, offset=0.0, dz=0.0):
        x, y, b = self.h.point(s, offset)
        return x, y, self.v.z(s) + dz, b

    def stations(self, s0=None, s1=None, chord_tol=0.002, max_step=20.0):
        return self.h.sample_stations(s0, s1, chord_tol, max_step, extra=self.v.curve_stations())


class AlignmentSet:
    """Route centreline + the Up and Down track alignments, with station data.
    If `origin` (E, N, Z) is given, all geometry is returned in project (PCS) coordinates
    relative to that origin. If `rotate_rad` is given, PCS XY is rotated around the origin
    (e.g. -grid_convergence so local +Y aligns with True North while IfcMapConversion
    carries +grid_convergence back to BNG)."""

    def __init__(self, data, origin=(0.0, 0.0, 0.0), rotate_rad=0.0):
        self.data = data
        self.origin = origin
        self.rotate_rad = rotate_rad
        E0, N0, Z0 = origin
        c, s = math.cos(rotate_rad), math.sin(rotate_rad)

        def sh(pis):
            out = []
            for p in pis:
                dx, dy = p[0] - E0, p[1] - N0
                out.append((dx * c - dy * s, dx * s + dy * c))
            return out

        rc = data["route_centreline"]
        vp = data["vertical_profile"]
        self.vpis = [(s, z - Z0) for s, z in vp["vpis"]]
        self.vlengths = vp["lengths"]
        self.route = TrackAlignment("Route_Centreline", sh(rc["pis"]), rc["radii"], self.vpis, self.vlengths)
        self.tracks = {}
        for key, t in data["tracks"].items():
            self.tracks[key] = TrackAlignment(t["name"], sh(t["pis"]), t["radii"], self.vpis, self.vlengths)
            self.tracks[key].description = t["description"]
            self.tracks[key].offset_from_route = t["offset_from_route"]
            self.tracks[key].side = t.get("side", "north" if t["offset_from_route"] > 0 else "south")
        self.stations = data["stations"]

    def station_s(self, code):
        """Station reference (footbridge / station frame origin) = centre of the length over
        which BOTH platforms exist (OSM outlines)."""
        ps = self.stations[code]["platforms"].values()
        lo = max(p["s_start"] for p in ps)
        hi = min(p["s_end"] for p in ps)
        return (lo + hi) / 2.0


def load_alignment_set(path=ALIGNMENT_JSON, origin=(0.0, 0.0, 0.0), rotate_rad=0.0):
    with open(path, encoding="utf-8") as f:
        return AlignmentSet(json.load(f), origin, rotate_rad=rotate_rad)


# ======================================================================================
# Derivation from OSM (run as script)
# ======================================================================================
def _resample(pts, step):
    out = [pts[0]]
    acc = 0.0
    for a, b in zip(pts, pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L == 0:
            continue
        t = step - acc
        while t <= L:
            out.append((a[0] + (b[0] - a[0]) * t / L, a[1] + (b[1] - a[1]) * t / L))
            t += step
        acc = L - (t - step)
    if math.hypot(out[-1][0] - pts[-1][0], out[-1][1] - pts[-1][1]) > step * 0.25:
        out.append(pts[-1])
    return out


def _nearest_on_polyline(pts, x, y):
    best = (1e18, None)
    for a, b in zip(pts, pts[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / L2))
        px, py = a[0] + t * dx, a[1] + t * dy
        d = (px - x) ** 2 + (py - y) ** 2
        if d < best[0]:
            best = (d, (px, py))
    return math.sqrt(best[0]), best[1]


def _rdp(pts, tol):
    keep = [0, len(pts) - 1]
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        a, b = pts[i], pts[j]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy) or 1e-9
        dmax, idx = 0.0, None
        for k in range(i + 1, j):
            d = abs(dy * (pts[k][0] - a[0]) - dx * (pts[k][1] - a[1])) / L
            if d > dmax:
                dmax, idx = d, k
        if idx is not None and dmax > tol:
            keep.append(idx)
            stack += [(i, idx), (idx, j)]
    return sorted(set(keep))


def _deviation(h, pts):
    return [abs(h.project(x, y)[1]) for x, y in pts]


_RADIUS_CACHE = {}


def _fit_radius_at(pis, i, pts):
    """Radius for interior PI i that best fits the centreline points near that PI, subject to
    the tangent length fitting within 49% of each adjacent leg."""
    key = (tuple(pis[i - 1]), tuple(pis[i]), tuple(pis[i + 1]))
    if key in _RADIUS_CACHE:
        return _RADIUS_CACHE[key]
    _RADIUS_CACHE[key] = r = _fit_radius_uncached(pis, i, pts)
    return r


def _fit_radius_uncached(pis, i, pts):
    d_in = math.atan2(pis[i][1] - pis[i - 1][1], pis[i][0] - pis[i - 1][0])
    d_out = math.atan2(pis[i + 1][1] - pis[i][1], pis[i + 1][0] - pis[i][0])
    l_in = math.hypot(pis[i][0] - pis[i - 1][0], pis[i][1] - pis[i - 1][1])
    l_out = math.hypot(pis[i + 1][0] - pis[i][0], pis[i + 1][1] - pis[i][1])
    delta = abs(_norm(d_out - d_in))
    tmax = 0.49 * min(l_in, l_out)
    rmax = tmax / max(math.tan(delta / 2.0), 1e-9)
    a = ((pis[i - 1][0] + pis[i][0]) / 2, (pis[i - 1][1] + pis[i][1]) / 2)
    b = ((pis[i][0] + pis[i + 1][0]) / 2, (pis[i][1] + pis[i + 1][1]) / 2)
    cand = [r for r in [MIN_DESIGN_RADIUS * (1.12 ** k) for k in range(70)] if r <= rmax] or [rmax]
    rr = max(l_in, l_out) ** 2 / 4.0
    loc = [p for p in pts if (p[0] - pis[i][0]) ** 2 + (p[1] - pis[i][1]) ** 2 <= rr]
    if len(loc) > 30:
        loc = loc[::max(1, len(loc) // 30)]
    if not loc:
        return round(min(rmax, 2000.0), 1)
    errs = []
    for r in cand:
        local_h = HorizontalAlignment([a, pis[i], b], [r])
        errs.append(max(abs(local_h.project(x, y)[1]) for (x, y) in loc))
    # prefer the LARGEST radius whose fit is close to the best achievable fit
    emin = min(errs)
    ok = [r for r, e in zip(cand, errs) if e <= max(emin + 0.25, 0.75)]
    return round(max(ok), 1)


def _fit_radii(pis, pts):
    return [_fit_radius_at(pis, i, pts) for i in range(1, len(pis) - 1)]


def _intersect(p1, p2, p3, p4):
    d1 = (p2[0] - p1[0], p2[1] - p1[1])
    d2 = (p4[0] - p3[0], p4[1] - p3[1])
    den = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(den) < 1e-12:
        return None
    t = ((p3[0] - p1[0]) * d2[1] - (p3[1] - p1[1]) * d2[0]) / den
    return (p1[0] + t * d1[0], p1[1] + t * d1[1]), t


def _simplify_layout(pis, cidx, pts, tol):
    """Greedy PI reduction: repeatedly merge two consecutive PIs into one (intersection of the
    outer legs) or drop a PI, refitting radii, while the local fit stays within `tol`.
    Produces longer single arcs instead of chains of short compound arcs."""
    radii = _fit_radii(pis, pts)

    def local_dev(p, r, j0, j1):
        h = HorizontalAlignment(p, r)
        lo = cidx[max(0, j0)]
        hi = cidx[min(len(cidx) - 1, j1)]
        sub = pts[lo:hi + 1:2]
        return max((abs(h.project(x, y)[1]) for (x, y) in sub), default=0.0)

    improved = True
    while improved:
        improved = False
        best = None
        n = len(pis)
        for j in range(1, n - 1):
            options = []
            # (a) drop PI j
            options.append(("drop", pis[:j] + pis[j + 1:], cidx[:j] + cidx[j + 1:], j, j - 1))
            # (b) merge PI j and j+1 into the intersection of the outer legs
            if j + 1 <= n - 2:
                res = _intersect(pis[j - 1], pis[j], pis[j + 2], pis[j + 1])
                if res is not None:
                    X, t = res
                    if t > 0.5:  # X lies ahead of pis[j-1] in the direction of travel
                        newp = pis[:j] + [X] + pis[j + 2:]
                        newc = cidx[:j] + [(cidx[j] + cidx[j + 1]) // 2] + cidx[j + 2:]
                        options.append(("merge", newp, newc, j, j))
            for kind, newp, newc, j_at, jfit in options:
                # refit radii around the change
                newr = radii[:]
                if kind == "drop":
                    newr = radii[:j - 1] + radii[j:]
                else:
                    newr = radii[:j - 1] + [0.0] + radii[j + 1:]
                for k in range(max(1, jfit - 1), min(len(newp) - 1, jfit + 2)):
                    newr[k - 1] = _fit_radius_at(newp, k, pts)
                try:
                    dev = local_dev(newp, newr, jfit - 3, jfit + 3)
                except Exception:
                    continue
                if dev <= tol and (best is None or dev < best[0]):
                    best = (dev, newp, newc, newr)
        if best is not None:
            _, pis, cidx, radii = best
            improved = True
    return pis, cidx, radii


def derive_from_osm():
    import pyproj
    pyproj.network.set_network_enabled(True)
    tr = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:27700", always_xy=True)
    rail = json.load(open(os.path.join(HERE, "osm_rail.json"), encoding="utf-8"))
    st = json.load(open(os.path.join(HERE, "osm_stations.json"), encoding="utf-8"))
    rn = {e["id"]: (e["lat"], e["lon"]) for e in rail["elements"] if e["type"] == "node"}
    sn = {e["id"]: (e["lat"], e["lon"]) for e in st["elements"] if e["type"] == "node"}
    rw = {e["id"]: e for e in rail["elements"] if e["type"] == "way"}
    sw = {e["id"]: e for e in st["elements"] if e["type"] == "way"}

    def bng(lat, lon):
        return tr.transform(lon, lat)

    def line(way_ids):
        out = []
        for wid in way_ids:
            p = [bng(*rn[n]) for n in rw[wid]["nodes"] if n in rn]
            if p[0][0] > p[-1][0]:
                p.reverse()
            for q in p:
                if MIN_E - 50 <= q[0] <= MAX_E + 50 and (not out or math.hypot(q[0] - out[-1][0], q[1] - out[-1][1]) > 0.1):
                    out.append(q)
        return out

    north = line(NORTH_LINE_WAYS)
    south = line(SOUTH_LINE_WAYS)
    try:
        transform_desc = tr.get_last_used_operation().description
    except Exception:  # older pyproj
        transform_desc = tr.description
    north_r = _resample(north, 2.0)

    # Route centreline midway between the two OSM running lines (only where both lines exist
    # and are plausibly parallel - the line ends in the extract are not co-terminous)
    mids, spacing = [], []
    for (x, y) in north_r:
        d, (px, py) = _nearest_on_polyline(south, x, y)
        if d > MAX_OSM_SPACING:
            continue
        mids.append(((x + px) / 2.0, (y + py) / 2.0))
        spacing.append(d)
    # light smoothing (moving average over ~20 m) to suppress digitising noise
    w = 5
    sm = []
    for i in range(len(mids)):
        a, b = max(0, i - w), min(len(mids), i + w + 1)
        sm.append((sum(p[0] for p in mids[a:b]) / (b - a), sum(p[1] for p in mids[a:b]) / (b - a)))
    centre = [p for p in sm if MIN_E <= p[0] <= MAX_E]

    FIT_TOL = 1.0  # m, max deviation of the fitted layout from the OSM-derived centreline
    idx = _rdp(centre, 0.5)
    pis = [centre[i] for i in idx]
    print(f"  RDP (0.5 m) seed: {len(pis)} PIs")
    pis, cidx, radii = _simplify_layout(pis, idx, centre, FIT_TOL)
    h = HorizontalAlignment(pis, radii)
    devs = _deviation(h, centre)
    mx = max(devs)
    rms = math.sqrt(sum(d * d for d in devs) / len(devs))
    tol = FIT_TOL
    print(f"  simplified: {len(pis)} PIs, min R {min(radii):.1f} m, max dev {mx:.2f} m, rms {rms:.2f} m")

    # Station references and platform extents from OSM
    stations = {}
    for code, nid in OSM_STATION_NODES.items():
        x, y = bng(*sn[nid])
        s, off = h.project(x, y)
        stations[code] = {"osm_station_node": nid, "osm_node_bng": [round(x, 3), round(y, 3)],
                          "osm_node_s": round(s, 3), "osm_node_offset": round(off, 3), "platforms": {}}
    for code, pl, wid in OSM_PLATFORMS:
        pts = [bng(*sn[n]) for n in sw[wid]["nodes"] if n in sn]
        proj = [h.project(x, y) for x, y in pts]
        ss = [p[0] for p in proj]
        offs = [p[1] for p in proj]
        stations[code]["platforms"][pl] = {
            "osm_way": wid, "s_start": round(min(ss), 2), "s_end": round(max(ss), 2),
            "length": round(max(ss) - min(ss), 2),
            "side": "left" if sum(offs) / len(offs) > 0 else "right",
            "offset_min": round(min(offs), 2), "offset_max": round(max(offs), 2),
        }
    for code, sd in stations.items():
        ps = sd["platforms"].values()
        s_lo = max(p["s_start"] for p in ps)
        s_hi = min(p["s_end"] for p in ps)
        sd["s_ref"] = round((s_lo + s_hi) / 2.0, 2)  # station reference = centre of the platform overlap

    # Vertical profile (rail level, m ODN) - ESTIMATED, not surveyed (see README)
    Z_DIN, Z_ALW = 55.20, 41.00
    s_din, s_alw = stations["DIN"]["s_ref"], stations["ALW"]["s_ref"]
    din_hi = max(p["s_end"] for p in stations["DIN"]["platforms"].values()) + 60.0
    alw_lo = min(p["s_start"] for p in stations["ALW"]["platforms"].values()) - 60.0
    vpis = [[0.0, Z_DIN], [din_hi + 150.0, Z_DIN], [alw_lo - 150.0, Z_ALW], [round(h.length, 3), Z_ALW]]
    vlengths = [300.0, 300.0]

    # Track alignments as exact parallel offsets. Route runs west -> east, so left = north.
    # UK left-hand running: eastbound (Down, to Saltburn) uses the NORTH track,
    # westbound (Up, to Darlington) uses the SOUTH track.
    half = TRACK_CENTRES / 2.0
    tracks = {}
    for key, name, off, desc in [
        ("DOWN", "DALW_Down_Main", +half, "Down Main (eastbound, towards Middlesbrough / Saltburn) - north track"),
        ("UP", "DALW_Up_Main", -half, "Up Main (westbound, towards Darlington) - south track"),
    ]:
        p2, r2 = h.offset_layout(off)
        tracks[key] = {"name": name, "description": desc, "offset_from_route": off,
                       "pis": [[round(a, 4), round(b, 4)] for a, b in p2], "radii": [round(r, 4) for r in r2]}

    sp = sorted(spacing)
    out = {
        "_note": "Generated by track_alignment.py from OpenStreetMap data. Not a Network Rail survey or design.",
        "crs": "EPSG:27700 (OSGB36 / British National Grid); heights m ODN (estimated)",
        "source": {
            "osm_rail": "osm_rail.json", "osm_stations": "osm_stations.json",
            "licence": "OpenStreetMap contributors, ODbL 1.0",
            "transformation": transform_desc,
            "north_line_ways": NORTH_LINE_WAYS, "south_line_ways": SOUTH_LINE_WAYS,
        },
        "parameters": {"track_gauge": TRACK_GAUGE, "six_foot": SIX_FOOT, "track_centres": TRACK_CENTRES,
                       "platform_offset": PLATFORM_OFFSET, "platform_height": PLATFORM_HEIGHT,
                       "min_e": MIN_E, "max_e": MAX_E, "rdp_tolerance": tol},
        "route_centreline": {"pis": [[round(a, 4), round(b, 4)] for a, b in pis], "radii": radii,
                             "length": round(h.length, 3)},
        "vertical_profile": {"vpis": vpis, "lengths": vlengths, "status": "ESTIMATED - not surveyed"},
        "tracks": tracks,
        "stations": stations,
        "qa": {
            "fit_max_deviation_from_osm_centreline_m": round(mx, 3),
            "fit_rms_deviation_m": round(rms, 3),
            "osm_track_spacing_min_m": round(sp[0], 2), "osm_track_spacing_median_m": round(sp[len(sp) // 2], 2),
            "osm_track_spacing_max_m": round(sp[-1], 2),
            "min_radius_m": min(radii), "pi_count": len(pis),
        },
    }
    with open(ALIGNMENT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(json.dumps(out["qa"], indent=2))
    print(json.dumps(stations, indent=2))
    print("Transformation:", transform_desc)
    print(f"Wrote {ALIGNMENT_JSON} (route length {h.length:.1f} m)")


def _stations_and_profile(h, bng, sn, sw):
    """Station references / platform extents (OSM platform outlines projected onto the route
    centreline h) and the ESTIMATED vertical profile."""
    stations = {}
    for code, nid in OSM_STATION_NODES.items():
        x, y = bng(*sn[nid])
        s, off = h.project(x, y)
        stations[code] = {"osm_station_node": nid, "osm_node_bng": [round(x, 3), round(y, 3)],
                          "osm_node_s": round(s, 3), "osm_node_offset": round(off, 3), "platforms": {}}
    for code, pl, wid in OSM_PLATFORMS:
        pts = [bng(*sn[n]) for n in sw[wid]["nodes"] if n in sn]
        proj = [h.project(x, y) for x, y in pts]
        ss = [p[0] for p in proj]
        offs = [p[1] for p in proj]
        stations[code]["platforms"][pl] = {
            "osm_way": wid, "s_start": round(min(ss), 2), "s_end": round(max(ss), 2),
            "length": round(max(ss) - min(ss), 2),
            "side": "left" if sum(offs) / len(offs) > 0 else "right",
            "offset_min": round(min(offs), 2), "offset_max": round(max(offs), 2),
        }
    for code, sd in stations.items():
        ps = sd["platforms"].values()
        sd["s_ref"] = round((max(p["s_start"] for p in ps) + min(p["s_end"] for p in ps)) / 2.0, 2)
    Z_DIN, Z_ALW = 55.20, 41.00   # m ODN - ESTIMATED, not surveyed (see README)
    din_hi = max(p["s_end"] for p in stations["DIN"]["platforms"].values()) + 60.0
    alw_lo = min(p["s_start"] for p in stations["ALW"]["platforms"].values()) - 60.0
    vpis = [[0.0, Z_DIN], [din_hi + 150.0, Z_DIN], [alw_lo - 150.0, Z_ALW], [round(h.length + 50.0, 3), Z_ALW]]
    return stations, vpis, [300.0, 300.0]


NR_GTCL_DIR = r"Z:\share\CandCSolutions\Library\NetworkRail\TrackCentreLine"
NR_ELR = "DSN1"                      # Darlington - Saltburn
NR_TRACKS = {"UP": "1100", "DOWN": "2100"}   # NR Track IDs: 1100 Up Main, 2100 Down Main
NR_FIT_TOL = 0.30                    # m, max deviation of fitted layout from the NR centreline


def _latest_gtcl():
    import glob
    files = sorted(glob.glob(os.path.join(NR_GTCL_DIR, "NWR_GTCL*.gpkg")))
    if not files:
        raise SystemExit(f"No NWR_GTCL*.gpkg found in {NR_GTCL_DIR}")
    return files[-1]


def derive_from_nr_gtcl():
    """Alignment from Network Rail's Geospatial Track Centre Line (GTCL, Open Government Licence),
    ELR DSN1, Track IDs 1100 (Up Main) and 2100 (Down Main). Each track is fitted separately;
    the route centreline is fitted midway between the two fitted tracks."""
    import sqlite3
    from shapely import wkb
    import pyproj
    pyproj.network.set_network_enabled(True)
    tr = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:27700", always_xy=True)

    gpkg = _latest_gtcl()
    con = sqlite3.connect(f"file:{gpkg}?mode=ro", uri=True)

    def geom(blob):
        env = (blob[3] >> 1) & 7
        return wkb.loads(bytes(blob[8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[env]:]))

    raw, meta = {}, {}
    for key, tid in NR_TRACKS.items():
        rows = con.execute(
            """select g.ASSET_ID, g.SOURCE, g.SUPERCEDED, g.GEOMETRY_UPDATED, g.geom
               from NWR_GTCL g join rtree_NWR_GTCL_geom r on g.id = r.id
               where g.ELR = ? and g.TRACK_ID = ? and r.maxx >= ? and r.minx <= ?""",
            (NR_ELR, tid, MIN_E, MAX_E)).fetchall()
        if len(rows) != 1:
            raise SystemExit(f"Expected one GTCL link for {NR_ELR}/{tid}, found {len(rows)}")
        aid, src, sup, upd, g = rows[0]
        pts = [tuple(c[:2]) for c in geom(g).coords]
        if pts[0][0] > pts[-1][0]:
            pts.reverse()
        raw[key] = pts
        meta[key] = {"ASSET_ID": aid, "ELR": NR_ELR, "TRACK_ID": tid, "SOURCE": src,
                     "SUPERCEDED": sup, "GEOMETRY_UPDATED": upd, "vertices": len(pts)}
        print(f"  GTCL {NR_ELR}/{tid}: {len(pts)} vertices, SOURCE={src}, ASSET_ID={aid}")

    def clip(pts):
        return [p for p in _resample(pts, 4.0) if MIN_E <= p[0] <= MAX_E]

    fitted, fits_qa = {}, {}
    for key in ("UP", "DOWN"):
        pts = clip(raw[key])
        _RADIUS_CACHE.clear()
        idx = _rdp(pts, 0.20)
        pis, _, radii = _simplify_layout([pts[i] for i in idx], idx, pts, NR_FIT_TOL)
        h = HorizontalAlignment(pis, radii)
        devs = _deviation(h, pts)
        fitted[key] = h
        fits_qa[key] = {"max_dev_m": round(max(devs), 3), "rms_dev_m": round(math.sqrt(sum(d * d for d in devs) / len(devs)), 3),
                        "pi_count": len(pis), "min_radius_m": min(radii)}
        print(f"  {key}: {len(pis)} PIs, min R {min(radii):.0f} m, max dev {max(devs):.3f} m")

    # Route centreline midway between the fitted tracks
    up, dn = fitted["UP"], fitted["DOWN"]
    mids, spacing = [], []
    s = 0.0
    while s <= up.length:
        x, y, _ = up.point(s)
        sd, _o = dn.project(x, y)
        px, py, _ = dn.point(sd)
        mids.append(((x + px) / 2.0, (y + py) / 2.0))
        spacing.append(math.hypot(px - x, py - y))
        s += 4.0
    centre = [p for p in mids if MIN_E <= p[0] <= MAX_E]
    _RADIUS_CACHE.clear()
    idx = _rdp(centre, 0.10)
    pis, _, radii = _simplify_layout([centre[i] for i in idx], idx, centre, 0.15)
    h = HorizontalAlignment(pis, radii)
    devs = _deviation(h, centre)
    print(f"  ROUTE: {len(pis)} PIs, max dev {max(devs):.3f} m")

    # OSM is still used for station / platform positions (GTCL has no platforms)
    st = json.load(open(os.path.join(HERE, "osm_stations.json"), encoding="utf-8"))
    sn = {e["id"]: (e["lat"], e["lon"]) for e in st["elements"] if e["type"] == "node"}
    sw = {e["id"]: e for e in st["elements"] if e["type"] == "way"}
    bng = lambda lat, lon: tr.transform(lon, lat)
    stations, vpis, vlengths = _stations_and_profile(h, bng, sn, sw)
    try:
        transform_desc = tr.get_last_used_operation().description
    except Exception:
        transform_desc = tr.description

    tracks = {}
    for key, name, desc in [
        ("UP", "DALW_Up_Main", "Up Main (NR Track ID 1100, westbound towards Darlington)"),
        ("DOWN", "DALW_Down_Main", "Down Main (NR Track ID 2100, eastbound towards Middlesbrough / Saltburn)"),
    ]:
        f = fitted[key]
        offs = []
        s = 0.0
        while s <= f.length:
            x, y, _ = f.point(s)
            offs.append(h.project(x, y)[1])
            s += 25.0
        offs.sort()
        med = offs[len(offs) // 2]
        side = "north" if med > 0 else "south"
        tracks[key] = {"name": name, "description": f"{desc} - {side} track", "side": side,
                       "offset_from_route": round(med, 4),
                       "offset_from_route_min": round(offs[0], 3), "offset_from_route_max": round(offs[-1], 3),
                       "pis": [[round(a, 4), round(b, 4)] for a, b in f.pis], "radii": f.radii,
                       "nr_gtcl": meta[key]}
        print(f"  {key} is the {side} track (median offset {med:+.3f} m from route centreline)")

    sp = sorted(spacing)
    out = {
        "_note": ("Generated by track_alignment.py from Network Rail Geospatial Track Centre Line (GTCL) open "
                  "data. Fitted design-style layout; not a Network Rail design alignment. GTCL is for "
                  "information only and must not be used for safety-critical decisions."),
        "crs": "EPSG:27700 (OSGB36 / British National Grid); heights m ODN (estimated)",
        "source": {
            "dataset": os.path.basename(gpkg), "path": gpkg,
            "publisher": "Network Rail, Rail Data Marketplace",
            "licence": "Open Government Licence. Contains OS data (c) Crown copyright and database rights 2026 Ordnance Survey AC0000849662",
            "stated_accuracy": "SOURCE 'Other' +/-1.5 m (95%); 'New Feature Extracted' +/-0.25 m (95%) - RDM GTCL Tech Spec v2.1",
            "platforms": "OpenStreetMap platform outlines (ODbL) projected onto the route centreline",
            "platform_transformation": transform_desc,
        },
        "parameters": {"track_gauge": TRACK_GAUGE, "track_centres_median": round(sp[len(sp) // 2], 3),
                       "track_centres_min": round(sp[0], 3), "track_centres_max": round(sp[-1], 3),
                       "platform_offset": PLATFORM_OFFSET, "platform_height": PLATFORM_HEIGHT,
                       "min_e": MIN_E, "max_e": MAX_E, "fit_tolerance": NR_FIT_TOL},
        "route_centreline": {"pis": [[round(a, 4), round(b, 4)] for a, b in pis], "radii": radii,
                             "length": round(h.length, 3), "max_dev_from_track_midline_m": round(max(devs), 3)},
        "vertical_profile": {"vpis": vpis, "lengths": vlengths, "status": "ESTIMATED - not surveyed"},
        "tracks": tracks,
        "stations": stations,
        "qa": {"track_fits": fits_qa,
               "fit_max_deviation_from_osm_centreline_m": max(v["max_dev_m"] for v in fits_qa.values()),
               "track_centres_median_m": round(sp[len(sp) // 2], 3),
               "track_centres_p05_m": round(sp[len(sp) // 20], 3), "track_centres_p95_m": round(sp[-len(sp) // 20], 3)},
    }
    with open(ALIGNMENT_JSON, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print(json.dumps(out["qa"], indent=2))
    print(json.dumps({k: {p: (v["s_start"], v["s_end"]) for p, v in sd["platforms"].items()} for k, sd in stations.items()}))
    print(f"Wrote {ALIGNMENT_JSON} (route length {h.length:.1f} m)")


if __name__ == "__main__":
    if "--osm" in sys.argv:
        derive_from_osm()
    else:
        derive_from_nr_gtcl()
