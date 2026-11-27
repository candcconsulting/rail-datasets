"""
alignment_geometry.py
---------------------
IFC geometry helpers that build physical elements FROM the track alignment so that rails,
sleepers, ballast, platforms, fences and corridor envelopes are continuous, smooth and
exactly parallel to the alignment (no per-segment boxes, no steps).

Body geometry is written as closed IfcTriangulatedFaceSet ("Tessellation") meshes because
they are supported by virtually every IFC viewer. The semantic alignment itself is written
separately as IfcAlignment (see build_rail_dataset.build_track_model).
"""

import math


def _signed_area(poly):
    a = 0.0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        a += x1 * y2 - x2 * y1
    return a / 2.0


def _point_in_tri(p, a, b, c):
    def cross(o, u, v):
        return (u[0] - o[0]) * (v[1] - o[1]) - (u[1] - o[1]) * (v[0] - o[0])
    d1, d2, d3 = cross(a, b, p), cross(b, c, p), cross(c, a, p)
    neg = (d1 < 0) or (d2 < 0) or (d3 < 0)
    pos = (d1 > 0) or (d2 > 0) or (d3 > 0)
    return not (neg and pos)


def ear_clip(poly):
    """Triangulate a simple CCW polygon. Returns list of index triples (CCW)."""
    idx = list(range(len(poly)))
    tris = []
    guard = 0
    while len(idx) > 3 and guard < 10000:
        guard += 1
        n = len(idx)
        for k in range(n):
            i0, i1, i2 = idx[(k - 1) % n], idx[k], idx[(k + 1) % n]
            a, b, c = poly[i0], poly[i1], poly[i2]
            if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) <= 1e-12:
                continue  # reflex or degenerate
            if any(_point_in_tri(poly[j], a, b, c) for j in idx if j not in (i0, i1, i2)):
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            break
    if len(idx) == 3:
        tris.append(tuple(idx))
    return tris


def sweep_frames(alignment, stations, offset=0.0, dz=0.0):
    """Frames (x, y, z, bearing) along an alignment (route or track) at given stations."""
    return [alignment.xyz(s, offset, dz) for s in stations]


def triangulated_sweep(model, frames, profile, closed=True, ndp=4):
    """
    Sweep a 2D profile along a list of frames and return a closed IfcTriangulatedFaceSet.
      frames : [(x, y, z, bearing)] - bearing = direction of travel in the XY plane
      profile: [(u, v)] polygon, u = lateral (+ left of travel), v = vertical (+ up),
               or a callable f(i) -> polygon for station-dependent profiles (same vertex count)
    """
    prof0 = profile(0) if callable(profile) else profile
    flip = _signed_area(prof0) < 0
    m = len(prof0)
    coords = []
    for i, (x, y, z, b) in enumerate(frames):
        prof = profile(i) if callable(profile) else profile
        if flip:
            prof = list(reversed(prof))
        sb, cb = math.sin(b), math.cos(b)
        for (u, v) in prof:
            coords.append((round(x - u * sb, ndp), round(y + u * cb, ndp), round(z + v, ndp)))
    tris = []
    nf = len(frames)
    for i in range(nf - 1):
        for k in range(m):
            k2 = (k + 1) % m
            A = i * m + k + 1
            B = i * m + k2 + 1
            C = (i + 1) * m + k2 + 1
            D = (i + 1) * m + k + 1
            tris.append((A, B, C))
            tris.append((A, C, D))
    if closed:
        p = list(reversed(prof0)) if flip else prof0
        cap = ear_clip(p)
        last = (nf - 1) * m
        for (a, b2, c) in cap:
            tris.append((a + 1, c + 1, b2 + 1))                      # start cap faces backwards
            tris.append((last + a + 1, last + b2 + 1, last + c + 1))  # end cap faces forwards
    pl = model.create_entity("IfcCartesianPointList3D", CoordList=coords)
    return model.create_entity("IfcTriangulatedFaceSet", Coordinates=pl, Closed=closed, CoordIndex=tris)


def tessellated_shape(builder, items, styles=None):
    """IfcProductDefinitionShape with a 'Body'/'Tessellation' representation."""
    m = builder.model
    rep = m.createIfcShapeRepresentation(builder.body_context, "Body", "Tessellation", list(items))
    if styles:
        for item, style in zip(items, styles):
            if style is not None:
                m.createIfcStyledItem(item, [style], None)
    return m.createIfcProductDefinitionShape(None, None, [rep]), rep


def rect(u0, u1, v0, v1):
    return [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]


# Simplified 56E1 (BS113A) flat-bottom rail profile, metres. Origin = rail head centre at the
# top of rail; inclination (1:20) and exact head radii are NOT modelled.
RAIL_56E1_HEIGHT = 0.1588
RAIL_56E1_PROFILE = [
    (-0.0699, -0.1588), (0.0699, -0.1588), (0.0699, -0.1478), (0.0100, -0.1288),
    (0.0100, -0.0500), (0.0349, -0.0390), (0.0349, 0.0000), (-0.0349, 0.0000),
    (-0.0349, -0.0390), (-0.0100, -0.0500), (-0.0100, -0.1288), (-0.0699, -0.1478),
]
