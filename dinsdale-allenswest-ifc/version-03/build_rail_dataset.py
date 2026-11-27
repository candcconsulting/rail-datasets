"""
build_rail_dataset.py
---------------------
Generator for the DALW IFC 4.3 (IFC4X3_ADD2) multi-discipline rail TEST dataset.
Corridor: Dinsdale Station to Allens West Station (Tees Valley Line).

IMPORTANT - read README.md. This is a synthetic test dataset. Element types, levels and
file names follow IFC 4.3 and Network Rail / ISO 19650 conventions as closely as we can,
but nothing here has been surveyed, designed or checked by Network Rail, and references to
standards describe the INTENT behind a value, not a certified compliance check.

Alignment-driven geometry (see track_alignment.py / alignment_geometry.py):
- ONE alignment source (track_alignment.json, derived from OpenStreetMap) drives every
  model. Rails, sleepers and ballast are swept along the IfcAlignment geometry; platforms
  are swept along the same alignment at the nominal platform offset; all station items are
  placed in a station frame that follows the curved route centreline.
- The Up and Down track centrelines are exported as IfcAlignment (horizontal + vertical
  layouts with IfcCompositeCurve / IfcGradientCurve geometry) on level
  "RT-Ss_80_70_70-M-RailTrackCentreline3D" in DALW-CCS-RUT-00-M3-TR-0001.ifc.

ISO 19650 container naming: [Project]-[Originator]-[Volume]-[Level]-[Type]-[Role]-[Number]
  Originator: CCS. Roles: TR, CV, ST, AR, ES, EP, GS (see README.md).

Georeferencing (EPSG:27700 British National Grid / ODN heights):
- Shared project origin for every container: Dinsdale (E 434583.0, N 513428.0).
- +X = Grid East, +Y = Grid North (IfcMapConversion XAxisAbscissa=1, XAxisOrdinate=0).
- IfcGeometricRepresentationContext.TrueNorth carries the grid convergence at the origin
  so viewers that position by IfcSite lat/long + TrueNorth agree with IfcMapConversion.
- Heights are ESTIMATED (not surveyed).
"""

import os
import sys
import math
import json
import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.alignment
import ifcopenshell.api.georeference
import ifcopenshell.api.style
import ifcopenshell.api.pset
import ifcopenshell.validate
import ifcopenshell.guid

HERE = os.path.dirname(os.path.abspath(__file__))

# Add components directory to sys.path to import the station component geometry builders
COMPONENTS_DIR = os.path.join(HERE, "components")
if COMPONENTS_DIR not in sys.path:
    sys.path.append(COMPONENTS_DIR)
if HERE not in sys.path:
    sys.path.append(HERE)

from generate_detailed_components import (
    build_shelter_geometry,
    build_footbridge_geometry,
    build_bench_geometry,
    build_tvm_geometry,
    build_cycle_shelter_geometry,
    build_waste_bin_geometry,
    build_stile_geometry
)
from track_alignment import (
    load_alignment_set, TRACK_GAUGE, RAIL_CL_OFFSET,
    PLATFORM_OFFSET, PLATFORM_HEIGHT,
)
from alignment_geometry import (
    triangulated_sweep, sweep_frames, tessellated_shape, rect,
    RAIL_56E1_PROFILE, RAIL_56E1_HEIGHT,
)

OUTPUT_DIR = HERE

# Project origin (PCS) - Dinsdale. Shared by every container's IfcMapConversion.
DINSDALE_E = 434583.0
DINSDALE_N = 513428.0
DINSDALE_Z = 55.20   # m ODN - ESTIMATED rail level at Dinsdale (not surveyed, see README)

def true_north_info():
    """Grid convergence at the project origin: returns (convergence_rad, (lat, lon)).
    Local PCS +Y is aligned to True North (rotated by -convergence from Grid North) so viewers
    that orient +Y to True North and strict IfcMapConversion viewers both land on the same spot."""
    try:
        import pyproj
        pyproj.network.set_network_enabled(True)
        to_ll = pyproj.Transformer.from_crs("EPSG:27700", "EPSG:4326", always_xy=True)
        to_en = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:27700", always_xy=True)
        lon, lat = to_ll.transform(DINSDALE_E, DINSDALE_N)
        e2, n2 = to_en.transform(lon, lat + 0.01)
        dx, dy = e2 - DINSDALE_E, n2 - DINSDALE_N
        # True North in grid coords is (-sin g, cos g); +g rotates True -> Grid CCW
        g = math.atan2(-dx, dy)
        return g, (lat, lon)
    except Exception:
        return math.radians(0.4337), (54.514980, -1.467324)


GRID_CONV_RAD, ORIGIN_LATLON = true_north_info()

# Single source of truth for all alignment-dependent geometry (PCS coordinates, +Y = True North)
AS = load_alignment_set(origin=(DINSDALE_E, DINSDALE_N, DINSDALE_Z), rotate_rad=-GRID_CONV_RAD)
ROUTE = AS.route                  # route centreline, midway between the Up and Down tracks
TRACK_UP = AS.tracks["UP"]        # NR Track ID 1100, westbound towards Darlington
TRACK_DOWN = AS.tracks["DOWN"]    # NR Track ID 2100, eastbound towards Middlesbrough / Saltburn
_P = AS.data["parameters"]
TRACK_CENTRES = _P.get("track_centres_median", _P.get("track_centres", 3.405))   # measured (NR GTCL)
HALF_CENTRES = TRACK_CENTRES / 2.0
# largest distance of either track from the route centreline (tracks are fitted independently)
HALF_MAX = max(max(abs(t.get("offset_from_route_min", t["offset_from_route"])),
                   abs(t.get("offset_from_route_max", t["offset_from_route"])))
               for t in AS.data["tracks"].values())

# Platform edge offset from the centreline of the track it serves:
#   half gauge (to running edge) + 730 mm platform offset = 1.4475 m
EDGE_FROM_TRACK = TRACK_GAUGE / 2.0 + PLATFORM_OFFSET
RAMP_LENGTH = 11.0   # m, platform end ramp (1:12 for the 915 mm platform height)

# Platforms: P1 = south side (serves the Up line), P2 = north side (serves the Down line).
# Extents along the route come from the OpenStreetMap platform outlines (track_alignment.json).
PLATFORM_SIDE = {"P1": -1, "P2": +1}
PLATFORM_TRACK = {"P1": TRACK_UP, "P2": TRACK_DOWN}
assert TRACK_UP.side == "south" and TRACK_DOWN.side == "north", "P1/P2 sides assume Up = south track"
PLATFORM_DESC = {
    "P1": "Platform 1 (Up line / towards Darlington & Bishop Auckland)",
    "P2": "Platform 2 (Down line / towards Middlesbrough & Saltburn)",
}


def platform_extent(code, plat):
    p = AS.stations[code]["platforms"][plat]
    return p["s_start"], p["s_end"]


FOOTBRIDGE_ZONE = (-3.0, 12.0)   # station-local lx range kept clear for the footbridge stairs


def platform_s(code, plat, lx):
    """Map a design position lx (metres from the station reference / footbridge, laid out for a
    100 m platform) onto the real platform: positions inside the footbridge zone are kept as-is,
    positions outside it are compressed (never stretched) so they stay clear of the end ramps."""
    s_ref = AS.station_s(code)
    s0, s1 = platform_extent(code, plat)
    lo, hi = s0 + RAMP_LENGTH + 1.0, s1 - RAMP_LENGTH - 1.0
    a, b = FOOTBRIDGE_ZONE
    if a <= lx <= b:
        return s_ref + lx
    if lx < a:
        k = min(1.0, (s_ref + a - lo) / (50.0 + a))
        return s_ref + a + (lx - a) * k
    k = min(1.0, (hi - (s_ref + b)) / (50.0 - b))
    return s_ref + b + (lx - b) * k


def platform_v(plat, dist_from_edge):
    """Lateral offset from the centreline of the SERVED track of a point `dist_from_edge`
    metres behind the platform edge (away from the track)."""
    return PLATFORM_SIDE[plat] * (EDGE_FROM_TRACK + dist_from_edge)


def track_s(trk, s_route, v_route=0.0):
    """Distance along a track alignment that corresponds to distance s_route on the route."""
    x, y, _ = ROUTE.h.point(s_route, v_route)
    return trk.h.project(x, y)[0]





def dd_to_compound(dd):
    """Decimal degrees -> IfcCompoundPlaneAngleMeasure (all components share the sign)."""
    sign = -1 if dd < 0 else 1
    a = abs(dd)
    d = int(a)
    m_ = int((a - d) * 60)
    s_ = int(((a - d) * 60 - m_) * 60)
    us = int(round(((((a - d) * 60 - m_) * 60) - s_) * 1e6))
    if us >= 1000000:
        us -= 1000000
        s_ += 1
    return (sign * d, sign * m_, sign * s_, sign * us)


class IfcRailBuilder:
    def __init__(self, project_name):
        self.model = ifcopenshell.api.run("project.create_file", version="IFC4X3")
        self.project = ifcopenshell.api.run("root.create_entity", self.model, ifc_class="IfcProject", name=project_name)
        
        # 1. EXPLICITLY ASSIGN METRE UNIT (Prevent millimeter default 1000x scale discrepancy)
        ifcopenshell.api.run("unit.assign_unit", self.model, length={"is_metric": True, "raw": "METRE"})
        
        # 2. Assign complete SI units required by openBIM, BS EN standards, and Bentley iTwin
        ua = self.model.by_type("IfcUnitAssignment")[0]
        units = list(ua.Units)
        existing_types = {u.UnitType for u in units}
        extra_units = [
            ("ENERGYUNIT", None, "JOULE"),
            ("POWERUNIT", None, "WATT"),
            ("MASSUNIT", "KILO", "GRAM"),
            ("FORCEUNIT", "KILO", "NEWTON"),
            ("TIMEUNIT", None, "SECOND"),
            ("ILLUMINANCEUNIT", None, "LUX"),
            ("ELECTRICVOLTAGEUNIT", None, "VOLT"),
            ("ELECTRICCURRENTUNIT", None, "AMPERE"),
            ("FREQUENCYUNIT", None, "HERTZ"),
            ("PRESSUREUNIT", None, "PASCAL"),
            ("PLANEANGLEUNIT", None, "RADIAN"),
            ("THERMODYNAMICTEMPERATUREUNIT", None, "DEGREE_CELSIUS"),
        ]
        for ut, pfx, nm in extra_units:
            if ut not in existing_types:
                u = self.model.createIfcSIUnit(None, ut, pfx, nm)
                units.append(u)
        ua.Units = units

        # 3. 3D Geometric Contexts. Local +Y is True North; IfcMapConversion carries grid convergence.
        self.context = ifcopenshell.api.run("context.add_context", self.model, context_type="Model")
        self.context.TrueNorth = self.model.createIfcDirection((0.0, 1.0))
        self.body_context = ifcopenshell.api.run(
            "context.add_context", self.model,
            context_type="Model", context_identifier="Body",
            target_view="MODEL_VIEW", parent=self.context
        )

        # 4. UNIFIED EPSG:27700 Georeferencing Anchor for the entire corridor
        # Every discipline model in the federation shares the EXACT same PCS origin and orientation
        ifcopenshell.api.run("georeference.add_georeferencing", self.model)
        ifcopenshell.api.run(
            "georeference.edit_georeferencing", self.model,
            projected_crs={
                "Name": "EPSG:27700",
                "Description": "OSGB36 / British National Grid",
                "GeodeticDatum": "OSGB 1936",
                "VerticalDatum": "Ordnance Datum Newlyn",
                "MapProjection": "Transverse Mercator",
                "MapZone": "BNG",
            },
            coordinate_operation={
                "Eastings": float(DINSDALE_E),
                "Northings": float(DINSDALE_N),
                "OrthogonalHeight": float(DINSDALE_Z),
                "XAxisAbscissa": float(math.cos(GRID_CONV_RAD)), # Local +X (True East) -> Grid
                "XAxisOrdinate": float(math.sin(GRID_CONV_RAD)),
                "Scale": 1.0,
            }
        )

        # 5. Master Spatial Hierarchy: IfcProject -> IfcSite. RefLatitude/RefLongitude are the
        #    WGS84 position of the IfcMapConversion origin (pyproj, OSTN15), with consistent signs.
        self.site = ifcopenshell.api.run("root.create_entity", self.model, ifc_class="IfcSite", name="TeesValleyLine_Corridor_Site")
        self.site.Description = "Tees Valley Line rail corridor (test dataset) - OSGB36 / BNG EPSG:27700"
        self.site.RefLatitude = dd_to_compound(ORIGIN_LATLON[0])
        self.site.RefLongitude = dd_to_compound(ORIGIN_LATLON[1])
        self.site.RefElevation = float(DINSDALE_Z)
        self.site.ObjectPlacement = self.make_placement(0.0, 0.0, 0.0)
        ifcopenshell.api.run("aggregate.assign_object", self.model, relating_object=self.project, products=[self.site])

        self.styles = {}
        self.layers = {}

    def assign_to_layer(self, rep_or_items, layer_name, description=None):
        """
        Assigns IFC representation items or product definitions to a CAD level conforming to
        Network Rail NR_L2_INI_EDT_CP0091 Issue 4 (Clause 9.6.1 Table 6).
        """
        if layer_name not in self.layers:
            layer = ifcopenshell.api.run("layer.add_layer", self.model, name=layer_name)
            if description:
                layer.Description = description
            self.layers[layer_name] = layer
        else:
            layer = self.layers[layer_name]

        items = []
        if isinstance(rep_or_items, (list, tuple, set)):
            for item in rep_or_items:
                if hasattr(item, "is_a") and item.is_a("IfcProductDefinitionShape"):
                    for rep in item.Representations:
                        items.append(rep)
                        items.extend(rep.Items)
                elif hasattr(item, "is_a") and item.is_a("IfcShapeRepresentation"):
                    items.append(item)
                    items.extend(item.Items)
                elif hasattr(item, "is_a") and item.is_a("IfcProduct"):
                    if item.Representation:
                        for rep in item.Representation.Representations:
                            items.append(rep)
                            items.extend(rep.Items)
                else:
                    items.append(item)
        elif hasattr(rep_or_items, "is_a") and rep_or_items.is_a("IfcProductDefinitionShape"):
            for rep in rep_or_items.Representations:
                items.append(rep)
                items.extend(rep.Items)
        elif hasattr(rep_or_items, "is_a") and rep_or_items.is_a("IfcShapeRepresentation"):
            items.append(rep_or_items)
            items.extend(rep_or_items.Items)
        elif hasattr(rep_or_items, "is_a") and rep_or_items.is_a("IfcProduct"):
            if rep_or_items.Representation:
                for rep in rep_or_items.Representation.Representations:
                    items.append(rep)
                    items.extend(rep.Items)
        else:
            items.append(rep_or_items)

        if items:
            ifcopenshell.api.run("layer.assign_layer", self.model, items=items, layer=layer)
        return layer

    def add_cad_metadata(self, product, level_name, originating_disp, element_group, logical_desc, status="P", uniclass_code=None, uniclass_desc=None):
        """
        Attaches Network Rail CAD Symbology and Uniclass 2015 Classification metadata to an IFC element.
        """
        pset = ifcopenshell.api.run("pset.add_pset", self.model, product=product, name="Pset_NetworkRail_CADSymbology")
        props = {
            "NR_CAD_Level": level_name,
            "NR_CAD_OriginatingDiscipline": originating_disp,
            "NR_CAD_ElementGroup": element_group,
            "NR_CAD_LogicalDescriptor": logical_desc,
            "NR_CAD_Status": status,
            "NR_Standard_Reference": "NR_L2_INI_EDT_CP0091_Issue_4 (Clause 9.6.1)",
        }
        if uniclass_code:
            props["Uniclass2015_Code"] = uniclass_code
        if uniclass_desc:
            props["Uniclass2015_Title"] = uniclass_desc
        ifcopenshell.api.run("pset.edit_pset", self.model, pset=pset, properties=props)

    def get_or_create_style(self, name, rgb, transparency=0.0):
        if name in self.styles:
            return self.styles[name]
        r, g, b = rgb
        style = ifcopenshell.api.run("style.add_style", self.model, name=name)
        ifcopenshell.api.run(
            "style.add_surface_style", self.model, style=style,
            attributes={
                "SurfaceColour": {"Name": name, "Red": float(r), "Green": float(g), "Blue": float(b)},
                "Transparency": float(transparency)
            }
        )
        self.styles[name] = style
        return style

    def make_placement(self, x=0.0, y=0.0, z=0.0, rot_z=0.0):
        pt = self.model.createIfcCartesianPoint((float(x), float(y), float(z)))
        axis = self.model.createIfcDirection((0.0, 0.0, 1.0))
        ref_dir = self.model.createIfcDirection((math.cos(rot_z), math.sin(rot_z), 0.0))
        axis2 = self.model.createIfcAxis2Placement3D(pt, axis, ref_dir)
        return self.model.createIfcLocalPlacement(None, axis2)

    def create_box_geometry(self, dx, dy, dz, cx=0.0, cy=0.0, cz=0.0):
        pt = self.model.createIfcCartesianPoint((float(cx), float(cy), float(cz)))
        axis = self.model.createIfcDirection((0.0, 0.0, 1.0))
        ref_dir = self.model.createIfcDirection((1.0, 0.0, 0.0))
        pos = self.model.createIfcAxis2Placement3D(pt, axis, ref_dir)
        profile = self.model.createIfcRectangleProfileDef("AREA", None, None, float(dx), float(dy))
        solid = self.model.createIfcExtrudedAreaSolid(profile, pos, axis, float(dz))
        rep = self.model.createIfcShapeRepresentation(self.body_context, "Body", "SweptSolid", [solid])
        return self.model.createIfcProductDefinitionShape(None, None, [rep]), rep

    def create_cylinder_geometry(self, radius, height, cx=0.0, cy=0.0, cz=0.0):
        pt = self.model.createIfcCartesianPoint((float(cx), float(cy), float(cz)))
        axis = self.model.createIfcDirection((0.0, 0.0, 1.0))
        ref_dir = self.model.createIfcDirection((1.0, 0.0, 0.0))
        pos = self.model.createIfcAxis2Placement3D(pt, axis, ref_dir)
        profile = self.model.createIfcCircleProfileDef("AREA", None, None, float(radius))
        solid = self.model.createIfcExtrudedAreaSolid(profile, pos, axis, float(height))
        rep = self.model.createIfcShapeRepresentation(self.body_context, "Body", "SweptSolid", [solid])
        return self.model.createIfcProductDefinitionShape(None, None, [rep]), rep

    def make_box_solid(self, dx, dy, dz, cx=0.0, cy=0.0, cz=0.0, rot_z=0.0):
        pt = self.model.createIfcCartesianPoint((float(cx), float(cy), float(cz)))
        axis = self.model.createIfcDirection((0.0, 0.0, 1.0))
        if rot_z == 0.0:
            ref_dir = self.model.createIfcDirection((1.0, 0.0, 0.0))
        else:
            ref_dir = self.model.createIfcDirection((math.cos(rot_z), math.sin(rot_z), 0.0))
        pos = self.model.createIfcAxis2Placement3D(pt, axis, ref_dir)
        profile = self.model.createIfcRectangleProfileDef("AREA", None, None, float(dx), float(dy))
        return self.model.createIfcExtrudedAreaSolid(profile, pos, axis, float(dz))

    def make_cylinder_solid(self, radius, height, cx=0.0, cy=0.0, cz=0.0):
        pt = self.model.createIfcCartesianPoint((float(cx), float(cy), float(cz)))
        axis = self.model.createIfcDirection((0.0, 0.0, 1.0))
        ref_dir = self.model.createIfcDirection((1.0, 0.0, 0.0))
        pos = self.model.createIfcAxis2Placement3D(pt, axis, ref_dir)
        profile = self.model.createIfcCircleProfileDef("AREA", None, None, float(radius))
        return self.model.createIfcExtrudedAreaSolid(profile, pos, axis, float(height))

    def make_sloped_box_solid(self, width, height, x1, y1, z1, x2, y2, z2):
        dx = x2 - x1
        dy = y2 - y1
        dz = z2 - z1
        length = math.hypot(dx, dy, dz)
        if length < 1e-4:
            length = 1e-4
        dir_vec = self.model.createIfcDirection((dx/length, dy/length, dz/length))
        if abs(dy) < 0.9:
            ref_dir = self.model.createIfcDirection((0.0, 1.0, 0.0))
        else:
            ref_dir = self.model.createIfcDirection((1.0, 0.0, 0.0))
        pt = self.model.createIfcCartesianPoint((float(x1), float(y1), float(z1)))
        pos = self.model.createIfcAxis2Placement3D(pt, dir_vec, ref_dir)
        profile = self.model.createIfcRectangleProfileDef("AREA", None, None, float(width), float(height))
        ext_dir = self.model.createIfcDirection((0.0, 0.0, 1.0))
        return self.model.createIfcExtrudedAreaSolid(profile, pos, ext_dir, float(length))

    def make_sloped_cylinder_solid(self, radius, x1, y1, z1, x2, y2, z2):
        dx = x2 - x1
        dy = y2 - y1
        dz = z2 - z1
        length = math.hypot(dx, dy, dz)
        if length < 1e-4:
            length = 1e-4
        dir_vec = self.model.createIfcDirection((dx/length, dy/length, dz/length))
        if abs(dy) < 0.9:
            ref_dir = self.model.createIfcDirection((0.0, 1.0, 0.0))
        else:
            ref_dir = self.model.createIfcDirection((1.0, 0.0, 0.0))
        pt = self.model.createIfcCartesianPoint((float(x1), float(y1), float(z1)))
        pos = self.model.createIfcAxis2Placement3D(pt, dir_vec, ref_dir)
        profile = self.model.createIfcCircleProfileDef("AREA", None, None, float(radius))
        ext_dir = self.model.createIfcDirection((0.0, 0.0, 1.0))
        return self.model.createIfcExtrudedAreaSolid(profile, pos, ext_dir, float(length))


    def create_composite_geometry(self, solids):
        rep = self.model.createIfcShapeRepresentation(self.body_context, "Body", "SweptSolid", solids)
        return self.model.createIfcProductDefinitionShape(None, None, [rep]), rep

    def create_styled_shape(self, styled_solids):
        """Builds high-detail multi-solid representation with per-solid surface styles"""
        solids = [s for s, _ in styled_solids]
        rep = self.model.createIfcShapeRepresentation(self.body_context, "Body", "SweptSolid", solids)
        for solid, style in styled_solids:
            if style is not None:
                self.model.createIfcStyledItem(solid, [style], "Style")
        pdef = self.model.createIfcProductDefinitionShape(None, None, [rep])
        return pdef, rep

    def save(self, filepath):
        print(f"Writing {filepath}...")
        self.model.write(filepath)
        print(f"Validating {os.path.basename(filepath)}...")
        logger = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(self.model, logger)
        err_count = len(logger.statements)
        if err_count > 0:
            print(f"ifcopenshell.validate reported {err_count} issue(s):")
            for st_ in logger.statements[:5]:
                print("   ", str(st_.get("message", st_))[:300].replace("\n", " "))
        else:
            print("ifcopenshell.validate: 0 issues (schema/attribute/where-rule checks only - not an IDS or MVD certification)")


def station_frame(station_code, lx, ly, lz=0.0):
    """Station-local (lx along the route from the station reference, ly lateral from the route
    centreline, + = north/left, lz above rail level) -> PCS (x, y, z, bearing).
    Follows the curved alignment, so station items stay square to the track."""
    s = AS.station_s(station_code) + lx
    return ROUTE.xyz(s, ly, lz)


def station_local_to_global_placement(builder, station_code, lx, ly, lz, local_rot_z=0.0):
    x, y, z, b = station_frame(station_code, lx, ly, lz)
    return builder.make_placement(x, y, z, rot_z=b + local_rot_z)


def route_placement(builder, s, offset=0.0, dz=0.0, local_rot_z=0.0, alignment=None):
    x, y, z, b = (alignment or ROUTE).xyz(s, offset, dz)
    return builder.make_placement(x, y, z, rot_z=b + local_rot_z)


def platform_placement(builder, code, plat, lx, dist_from_edge, lz, local_rot_z=0.0):
    """Place an item on a platform: lx = design position from platform centre (100 m layout),
    dist_from_edge = metres behind the platform edge, lz = height above rail level."""
    trk = PLATFORM_TRACK[plat]
    s = track_s(trk, platform_s(code, plat, lx))
    x, y, z, b = trk.xyz(s, platform_v(plat, dist_from_edge), lz)
    return builder.make_placement(x, y, z, rot_z=b + local_rot_z)


def route_band(builder, s0, s1, v0, v1, z0, z1, alignment=None, max_step=5.0, chord_tol=0.002):
    """Closed mesh of a rectangular section (lateral v0..v1, height z0..z1 above rail level)
    swept along the alignment between distances s0..s1 (PCS coordinates)."""
    al = alignment or ROUTE
    st = al.stations(s0, s1, chord_tol=chord_tol, max_step=max_step)
    return triangulated_sweep(builder.model, sweep_frames(al, st), rect(min(v0, v1), max(v0, v1), z0, z1))


def route_block(builder, s, half_len, v0, v1, z0, z1, alignment=None):
    """Short block (post, pier, plinth) square to the alignment at distance s."""
    return route_band(builder, s - half_len, s + half_len, v0, v1, z0, z1, alignment, max_step=2 * half_len + 1)


ALIGNMENT_LEVEL = "RT-Ss_80_70_70-M-RailTrackCentreline3D"
SLEEPER_SPACING = 0.65   # m, nominal concrete sleeper spacing (assumed)
SLEEPER_LENGTH = 2.50    # m, nominal (assumed, not manufacturer data)
SLEEPER_WIDTH = 0.285    # m, nominal
SLEEPER_DEPTH = 0.20     # m, nominal
RAILPAD = 0.010          # m
SLEEPER_TOP_DZ = -(RAIL_56E1_HEIGHT + RAILPAD)          # below rail level
BALLAST_TOP_DZ = SLEEPER_TOP_DZ - SLEEPER_DEPTH          # ballast modelled below sleeper soffit
BALLAST_DEPTH = 0.30     # m below sleeper soffit (assumed)
BALLAST_SHOULDER = 0.40  # m beyond sleeper ends (assumed)
BALLAST_SLOPE = 1.5      # 1 vertical : 1.5 horizontal


# ----------------------------------------------------------------------------------
# 1. Track Discipline: DALW-CCS-RUT-00-M3-TR-0001.ifc (alignment-driven)
# ----------------------------------------------------------------------------------
def build_track_model():
    filename = "DALW-CCS-RUT-00-M3-TR-0001.ifc"
    print(f"\n--- Generating Track Model: {filename} ---")
    builder = IfcRailBuilder("DALW_Track_Mainline")
    m = builder.model

    railway = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailway", name="TeesValleyLine")
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=builder.site, products=[railway])

    track_structure = m.createIfcRailwayPart(
        GlobalId=ifcopenshell.guid.new(), Name="Up_and_Down_Main_Lines",
        Description="Double track plain line, Dinsdale to Allens West (test dataset)",
        PredefinedType="TRACK", UsageType="LONGITUDINAL")
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[track_structure])

    steel_style = builder.get_or_create_style("RailSteel", (0.55, 0.58, 0.62))
    sleeper_style = builder.get_or_create_style("ConcreteSleeper", (0.75, 0.73, 0.70))
    ballast_style = builder.get_or_create_style("BallastBed", (0.42, 0.40, 0.38))

    # Sleeper type with a single representation map (instances use one shared mapped shape)
    sleeper_type = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcTrackElementType",
                                        name="Concrete_Monobloc_Sleeper", predefined_type="SLEEPER")
    sleeper_type.Description = (f"Concrete monobloc sleeper, nominal {SLEEPER_LENGTH:.2f} x {SLEEPER_WIDTH:.3f} x "
                                f"{SLEEPER_DEPTH:.2f} m (assumed dimensions, not manufacturer data)")
    s_solid = builder.make_box_solid(SLEEPER_WIDTH, SLEEPER_LENGTH, SLEEPER_DEPTH, 0.0, 0.0, -SLEEPER_DEPTH)
    m.createIfcStyledItem(s_solid, [sleeper_style], None)
    s_rep = m.createIfcShapeRepresentation(builder.body_context, "Body", "SweptSolid", [s_solid])
    origin3d = m.createIfcAxis2Placement3D(m.createIfcCartesianPoint((0.0, 0.0, 0.0)), None, None)
    s_map = m.createIfcRepresentationMap(origin3d, s_rep)
    sleeper_type.RepresentationMaps = [s_map]
    builder.assign_to_layer(s_rep, "TR-TR-Sleepers-P", "Track - Concrete Sleepers - Proposed")
    builder.add_cad_metadata(sleeper_type, "TR-TR-Sleepers-P", "TR", "TR", "Sleepers", "P", "Pr_20_85_71_84", "Sleepers")
    mapped = m.createIfcMappedItem(s_map, m.createIfcCartesianTransformationOperator3D(
        None, None, m.createIfcCartesianPoint((0.0, 0.0, 0.0)), None, None))
    sleeper_inst_rep = m.createIfcShapeRepresentation(builder.body_context, "Body", "MappedRepresentation", [mapped])
    sleeper_pdef = m.createIfcProductDefinitionShape(None, None, [sleeper_inst_rep])
    builder.assign_to_layer(sleeper_inst_rep, "TR-TR-Sleepers-P", "Track - Concrete Sleepers - Proposed")

    all_sleepers = []
    for key, trk, label in [("UP", TRACK_UP, "Up_Main"), ("DOWN", TRACK_DOWN, "Down_Main")]:
        # --- IfcAlignment (semantic horizontal + vertical layout, with geometry) ---------
        alignment = ifcopenshell.api.alignment.create_by_pi_method(
            m, name=trk.name,
            hpoints=[list(p) for p in trk.h.pis], radii=list(trk.h.radii),
            vpoints=[list(v) for v in AS.vpis], lengths=list(AS.vlengths))
        alignment.Description = (f"{trk.description}. Track centreline at rail level. Tangents + circular arcs "
                                 f"fitted to Network Rail GTCL open data; no transitions or cant (test dataset).")
        if alignment.Representation:
            builder.assign_to_layer(alignment.Representation, ALIGNMENT_LEVEL,
                                    "Rail track centreline 3D (IfcAlignment)")
        ifcopenshell.api.run("spatial.reference_structure", m, products=[alignment], relating_structure=railway)
        pset_al = ifcopenshell.api.run("pset.add_pset", m, product=alignment, name="DALW_AlignmentSource")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_al, properties={
            "Source": AS.data["source"].get("dataset", "OpenStreetMap") + " via track_alignment.py",
            "HorizontalMethod": "PI method: tangents + circular arcs (no transition curves)",
            "VerticalStatus": "Estimated - not surveyed",
            "TrackCentresMedian": float(TRACK_CENTRES),
            "OffsetFromRouteCentreline": float(trk.offset_from_route),
            "FitMaxDeviationFromSource": float(AS.data["qa"].get("track_fits", {}).get(key, {}).get("max_dev_m", AS.data["qa"]["fit_max_deviation_from_osm_centreline_m"])),
            "CadLevel": ALIGNMENT_LEVEL,
        })

        plain_track = m.createIfcRailwayPart(
            GlobalId=ifcopenshell.guid.new(), Name=f"{label}_Plain_Track",
            Description=trk.description, PredefinedType="PLAINTRACK", UsageType="LONGITUDINAL")
        ifcopenshell.api.run("aggregate.assign_object", m, relating_object=track_structure, products=[plain_track])

        # --- Running rails: one continuous IfcRail per rail, swept along the alignment ---
        st = trk.stations(chord_tol=0.002, max_step=20.0)
        positioned = []
        for side, side_name in [(+1, "North"), (-1, "South")]:
            mesh = triangulated_sweep(m, sweep_frames(trk, st, offset=side * RAIL_CL_OFFSET), RAIL_56E1_PROFILE)
            pdef, rep = tessellated_shape(builder, [mesh], [steel_style])
            rail = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRail", name=f"{label}_{side_name}_Rail", predefined_type="RAIL")
            rail.Description = f"{trk.description} - {side_name.lower()} running rail, continuous, swept along {trk.name}"
            rail.Representation = pdef
            rail.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
            ifcopenshell.api.run("spatial.assign_container", m, relating_structure=plain_track, products=[rail])
            builder.assign_to_layer(pdef, "TR-TR-Rail-P", "Track - Running Rails - Proposed")
            builder.add_cad_metadata(rail, "TR-TR-Rail-P", "TR", "TR", "Rail", "P", "Pr_20_85_71_71", "Rails")
            pset = ifcopenshell.api.run("pset.add_pset", m, product=rail, name="Pset_RailCommon")
            ifcopenshell.api.run("pset.edit_pset", m, pset=pset, properties={
                "RailProfileType": "56E1 (BS113A) - simplified section, assumed",
                "NominalRailMass": 56.0,
                "TrackGauge": TRACK_GAUGE * 1000.0,
            })
            positioned.append(rail)

        # --- Sleepers at constant spacing along the alignment ---------------------------
        sleepers = []
        n_sl = int((trk.length - 1.0) / SLEEPER_SPACING)
        for i in range(n_sl + 1):
            s = 0.5 + i * SLEEPER_SPACING
            x, y, z, b = trk.xyz(s, 0.0, SLEEPER_TOP_DZ)
            sl = m.create_entity("IfcTrackElement", GlobalId=ifcopenshell.guid.new(),
                                 Name=f"Sleeper_{label}_{i + 1:05d}", PredefinedType="SLEEPER",
                                 ObjectPlacement=builder.make_placement(x, y, z, rot_z=b),
                                 Representation=sleeper_pdef)
            sleepers.append(sl)
        all_sleepers.extend(sleepers)
        m.createIfcRelContainedInSpatialStructure(ifcopenshell.guid.new(), None, f"{label} sleepers", None, sleepers, plain_track)
        m.createIfcRelPositions(ifcopenshell.guid.new(), None, f"{trk.name} positions", None, alignment, positioned + sleepers)
        print(f"  {trk.name}: length {trk.length:.1f} m, {len(st)} sweep stations, {len(sleepers)} sleepers")

    m.createIfcRelDefinesByType(ifcopenshell.guid.new(), None, "Sleeper type", None, all_sleepers, sleeper_type)

    # --- Ballast bed: one continuous trapezoid under both tracks, swept along the route ---
    top_half = HALF_MAX + SLEEPER_LENGTH / 2.0 + BALLAST_SHOULDER
    bot_half = top_half + BALLAST_DEPTH * BALLAST_SLOPE
    z_top, z_bot = BALLAST_TOP_DZ, BALLAST_TOP_DZ - BALLAST_DEPTH
    profile = [(-bot_half, z_bot), (bot_half, z_bot), (top_half, z_top), (-top_half, z_top)]
    st = ROUTE.stations(chord_tol=0.005, max_step=25.0)
    b_mesh = triangulated_sweep(m, sweep_frames(ROUTE, st), profile)
    b_pdef, b_rep = tessellated_shape(builder, [b_mesh], [ballast_style])
    ballast = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcCourse", name="Ballast_Bed_Mainline", predefined_type="BALLASTBED")
    ballast.Description = (f"Ballast bed under both tracks, {BALLAST_DEPTH:.2f} m below sleeper soffit, "
                           f"shoulders {BALLAST_SHOULDER:.2f} m, side slopes 1:{BALLAST_SLOPE} (assumed). "
                           "Crib ballast between sleepers is not modelled (avoids self-clashes).")
    ballast.Representation = b_pdef
    ballast.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=track_structure, products=[ballast])
    builder.assign_to_layer(b_pdef, "TR-TR-Ballast-P", "Track - Ballast Bed - Proposed")
    builder.add_cad_metadata(ballast, "TR-TR-Ballast-P", "TR", "TR", "Ballast", "P", "Pr_10_55_85_07", "Track Ballast")

    filepath = os.path.join(OUTPUT_DIR, filename)
    builder.save(filepath)


# ----------------------------------------------------------------------------------
# 2 & 5. Civil Platforms - swept along the alignment at the nominal platform offset
# ----------------------------------------------------------------------------------
def build_civil_platforms(station_code, station_name):
    filename = f"DALW-CCS-{station_code}-01-M3-CV-0001.ifc"
    print(f"\n--- Generating Civil Platforms Model: {filename} ---")
    builder = IfcRailBuilder(f"DALW_{station_code}_Civil_Project")
    m = builder.model

    railway = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailway", name="TeesValleyLine")
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=builder.site, products=[railway])

    station_part = m.createIfcRailwayPart(
        GlobalId=ifcopenshell.guid.new(),
        Name=f"{station_name}_Station",
        PredefinedType="LINESIDE",
        UsageType="REGION"
    )
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[station_part])

    coper_style = builder.get_or_create_style("PrecastCopingStone", (0.88, 0.88, 0.86))
    tactile_style = builder.get_or_create_style("TactilePavingBuff", (0.95, 0.82, 0.35))
    tarmac_style = builder.get_or_create_style("PlatformTarmac", (0.28, 0.29, 0.31))
    subbase_style = builder.get_or_create_style("ReinforcedConcreteSubbase", (0.68, 0.70, 0.72))
    brick_style = builder.get_or_create_style("EngineeringBrick", (0.45, 0.28, 0.22))
    white_style = builder.get_or_create_style("SafetyWhiteLine", (0.95, 0.95, 0.95))
    yellow_style = builder.get_or_create_style("SafetyYellowLine", (0.98, 0.85, 0.10))
    fence_style = builder.get_or_create_style("PalisadeFenceSteel", (0.15, 0.28, 0.18))
    conc_style = builder.get_or_create_style("PlatformConcrete", (0.80, 0.80, 0.80))

    H = PLATFORM_HEIGHT      # 0.915 above rail level
    DECK_W = 6.00            # platform width behind the edge

    def element(ifc_class, name, predefined, obj_type, desc, items, styles, level, level_desc,
                logical, uniclass, uniclass_t, pset_name, pset_props, material):
        pdef, _ = tessellated_shape(builder, items, styles)
        ent = ifcopenshell.api.run("root.create_entity", m, ifc_class=ifc_class, name=name, predefined_type=predefined)
        if obj_type:
            ent.ObjectType = obj_type
        ent.Description = desc
        ent.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
        ent.Representation = pdef
        builder.assign_to_layer(pdef, level, level_desc)
        builder.add_cad_metadata(ent, level, "CV", "CV", logical, "P", uniclass, uniclass_t)
        ps = ifcopenshell.api.run("pset.add_pset", m, product=ent, name=pset_name)
        ifcopenshell.api.run("pset.edit_pset", m, pset=ps, properties=pset_props)
        mat = ifcopenshell.api.run("material.add_material", m, name=material)
        ifcopenshell.api.run("material.assign_material", m, products=[ent], material=mat)
        return ent

    for plat in ("P1", "P2"):
        desc = PLATFORM_DESC[plat]
        trk = PLATFORM_TRACK[plat]                           # platforms are swept along the SERVED track
        r0, r1 = platform_extent(station_code, plat)        # OSM outline extents on the route (incl. ramps)
        s0, s1 = track_s(trk, r0), track_s(trk, r1)          # ... converted to distance along the track
        d0, d1 = s0 + RAMP_LENGTH, s1 - RAMP_LENGTH          # full-height platform
        plat_len = d1 - d0
        V = lambda d: platform_v(plat, d)                    # distance behind edge -> offset from track CL
        band = lambda *args, trk=trk: route_band(builder, *args, alignment=trk)    # sweep along the SERVED track
        block = lambda *args, trk=trk: route_block(builder, *args, alignment=trk)
        s_gate0 = track_s(trk, AS.station_s(station_code) + 0.50)   # gateway next to the footbridge stairs
        s_gate1 = track_s(trk, AS.station_s(station_code) + 3.00)

        plat_part = m.createIfcFacilityPartCommon(
            GlobalId=ifcopenshell.guid.new(),
            Name=f"{station_code}_Platform_{plat[1]}",
            Description=f"{desc}; extents from OpenStreetMap outline way {AS.stations[station_code]['platforms'][plat]['osm_way']}",
            PredefinedType="SUPERSTRUCTURE",
            UsageType="LATERAL",
            ObjectType="PLATFORM"
        )
        ifcopenshell.api.run("aggregate.assign_object", m, relating_object=station_part, products=[plat_part])
        pn = f"{station_code}_Platform_{plat[1]}"
        prods = []

        prods.append(element(
            "IfcSlab", f"{pn}_Coping_Stones", "USERDEFINED", "PLATFORM_COPER",
            f"{desc} - 914 mm precast concrete copings; edge {PLATFORM_OFFSET * 1000:.0f} mm from running edge, "
            f"top {H * 1000:.0f} mm above rail (nominal values, ref. RIS-7016-INS)",
            [band(d0, d1, V(0.0), V(0.914), H - 0.10, H)], [coper_style],
            "CV-CV-Platform_Copers-P", "Civil - Platform Copings - Proposed", "Platform_Copers",
            "Pr_20_85_64_65", "Platform Copings", "Pset_SlabCommon",
            {"Reference": "Precast platform coper (nominal)", "NominalLength": float(plat_len)},
            "Precast Concrete (Coper)"))
        prods.append(element(
            "IfcCovering", f"{pn}_Tactile_Paving", "FLOORING", "TACTILE_PAVING",
            f"{desc} - 400 mm blister tactile warning strip",
            [band(d0, d1, V(0.73), V(1.13), H, H + 0.015)], [tactile_style],
            "CV-CV-Tactile_Paving-P", "Civil - Tactile Paving - Proposed", "Tactile_Paving",
            "Pr_25_71_31_87", "Tactile Hazard Warning Paving Units", "Pset_CoveringCommon",
            {"Reference": "Blister tactile warning paving", "TotalThickness": 0.015},
            "Buff Tactile Paving (Blister)"))
        prods.append(element(
            "IfcCovering", f"{pn}_Safety_White_Line", "MEMBRANE", "SAFETY_MARKING",
            "100 mm white platform edge line",
            [band(d0, d1, V(0.65), V(0.75), H, H + 0.005)], [white_style],
            "CV-CV-Safety_Marking-P", "Civil - Platform Safety Markings - Proposed", "Safety_Marking",
            "Pr_35_30_89_88", "Thermoplastic Safety Line Markings", "Pset_CoveringCommon",
            {"Reference": "Platform edge white line"}, "Safety White Thermoplastic Marking"))
        prods.append(element(
            "IfcCovering", f"{pn}_Safety_Yellow_Line", "MEMBRANE", "SAFETY_MARKING",
            "100 mm yellow platform safety line",
            [band(d0, d1, V(1.15), V(1.25), H, H + 0.005)], [yellow_style],
            "CV-CV-Safety_Marking-P", "Civil - Platform Safety Markings - Proposed", "Safety_Marking",
            "Pr_35_30_89_88", "Thermoplastic Safety Line Markings", "Pset_CoveringCommon",
            {"Reference": "Platform yellow line"}, "Safety Yellow Thermoplastic Marking"))
        prods.append(element(
            "IfcSlab", f"{pn}_Tarmac_Deck", "FLOOR", "PLATFORM_DECK",
            f"{desc} - bituminous wearing course behind the copers",
            [band(d0, d1, V(0.914), V(DECK_W), H - 0.10, H)], [tarmac_style],
            "CV-CV-Platform_Deck-P", "Civil - Platform Deck - Proposed", "Platform_Deck",
            "Pr_25_71_31_08", "Bituminous Platform Surfacing", "Pset_SlabCommon",
            {"Reference": "Platform bituminous deck", "NominalLength": float(plat_len), "PlatformWidth": DECK_W},
            "Tarmacadam Surface Course (AC 10 Close Surf)"))
        prods.append(element(
            "IfcSlab", f"{pn}_Subbase_Slab", "BASESLAB", "STRUCTURAL_SUBBASE",
            "Reinforced concrete sub-base slab on granular fill",
            [band(d0, d1, V(0.25), V(DECK_W - 0.05), H - 0.50, H - 0.10)], [subbase_style],
            "CV-CV-Foundation-P", "Civil - Platform Sub-base - Proposed", "Foundation",
            "Pr_20_85_64_83", "Platform Sub-base Slabs", "Pset_SlabCommon",
            {"Reference": "Reinforced concrete sub-base", "Thickness": 0.40}, "Reinforced Concrete C32/40"))

        # Riser wall set back behind the coper overhang, with piers every 3 m
        riser_items = [band(d0, d1, V(0.25), V(0.60), 0.0, H - 0.10)]
        npier = int(plat_len / 3.0)
        for i in range(npier):
            s_p = d0 + (i + 0.5) * plat_len / max(npier, 1)
            riser_items.append(block(s_p, 0.225, V(0.15), V(0.60), 0.0, H - 0.10))
        prods.append(element(
            "IfcWall", f"{pn}_Riser_Wall", "SOLIDWALL", "RISER_WALL",
            "Engineering brick platform wall with piers at ~3 m centres, set back behind the coper overhang",
            riser_items, [brick_style] * len(riser_items),
            "CV-CV-Platform_Wall-P", "Civil - Platform Walls - Proposed", "Platform_Wall",
            "Pr_20_85_64_70", "Platform Support Walls", "Pset_WallCommon",
            {"Reference": "Class A engineering brickwork"}, "Class A Engineering Brickwork"))

        # Rear palisade fence 6.0 m behind the edge, with a 2.5 m gateway near the footbridge
        fence_items = []
        runs = [(d0, min(s_gate0, d1)), (max(s_gate1, d0), d1)] if d0 < s_gate0 < d1 else [(d0, d1)]
        for ra, rb in runs:
            if rb - ra < 0.5:
                continue
            fence_items.append(band(ra, rb, V(DECK_W - 0.025), V(DECK_W + 0.025), H + 1.70, H + 1.75))
            fence_items.append(band(ra, rb, V(DECK_W - 0.025), V(DECK_W + 0.025), H + 0.20, H + 0.25))
            fence_items.append(band(ra, rb, V(DECK_W - 0.01), V(DECK_W + 0.01), H + 0.05, H + 1.80))
            n_posts = max(1, int((rb - ra) / 2.5))
            for i in range(n_posts + 1):
                fence_items.append(block(ra + (rb - ra) * i / n_posts, 0.05,
                                               V(DECK_W - 0.05), V(DECK_W + 0.05), H, H + 1.90))
        prods.append(element(
            "IfcRailing", f"{pn}_Palisade_Fence", "FENCE", "SECURITY_FENCE",
            "1.8 m steel palisade platform boundary fence with passenger gateway",
            fence_items, [fence_style] * len(fence_items),
            "CV-CV-Boundary_Fence-P", "Civil - Boundary Fence - Proposed", "Boundary_Fence",
            "Pr_30_59_30_60", "Palisade Security Fences", "Pset_RailingCommon",
            {"Reference": "Palisade boundary fence", "Height": 1.80}, "Galvanized PPC Green Steel"))

        # Platform end ramps (within the OSM platform outline), sloping to rail level
        for end_name, ra, rb, rising in [("West", s0, d0, True), ("East", d1, s1, False)]:
            st = trk.stations(ra, rb, max_step=1.0)
            frames = sweep_frames(trk, st)

            def prof(i, st=st, ra=ra, rb=rb, rising=rising):
                t = (st[i] - ra) / (rb - ra)
                top = max(0.05, H * (t if rising else 1.0 - t))
                return rect(min(V(0.0), V(DECK_W)), max(V(0.0), V(DECK_W)), 0.0, top)
            mesh = triangulated_sweep(m, frames, prof)
            prods.append(element(
                "IfcRamp", f"{pn}_End_Ramp_{end_name}", "STRAIGHT_RUN_RAMP", "PLATFORM_END_RAMP",
                f"Platform end ramp ({end_name}), ~1:12 over {RAMP_LENGTH:.0f} m",
                [mesh], [conc_style], "CV-CV-Access_Ramp-P", "Civil - Platform Ramps - Proposed", "Access_Ramp",
                "Pr_20_85_64_67", "Platform Access Ramps", "Pset_RampCommon",
                {"Reference": "Platform end ramp"}, "Reinforced Concrete (Ramp)"))

        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=plat_part, products=prods)
        print(f"  {pn}: track s {s0:.1f}-{s1:.1f} ({s1 - s0:.1f} m incl. ramps), edge {V(0.0):+.4f} m from {trk.name} CL")

    filepath = os.path.join(OUTPUT_DIR, filename)
    builder.save(filepath)


# ----------------------------------------------------------------------------------
# 3 & 6. Structural Footbridges (High-Detail Warren Truss per NR-GN-CIV-200-07)
# ----------------------------------------------------------------------------------
def build_structural_footbridge(station_code, station_name, bridge_x=0.0):
    filename = f"DALW-CCS-{station_code}-ZZ-M3-ST-0001.ifc"
    print(f"\n--- Generating High-Detail Structural Footbridge Model: {filename} ---")
    builder = IfcRailBuilder(f"DALW_{station_code}_Structural_Project")
    m = builder.model
    
    railway = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailway", name="TeesValleyLine")
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=builder.site, products=[railway])
    
    bridge = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcBridge", name=f"{station_name}_Station_Footbridge", predefined_type="GIRDER")
    bridge.Description = "Network Rail standard modular steel Warren truss footbridge with twin access staircases, DDA handrails and 1.8m anti-vandal parapet screens per NR-GN-CIV-200-07"
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[bridge])
    
    # Generate presentation-grade Warren truss footbridge geometry from component library
    styled_bridge_solids = build_footbridge_geometry(builder)
    bridge.ObjectPlacement = station_local_to_global_placement(builder, station_code, bridge_x, 0.0, 0.0)
    pdef, rep = builder.create_styled_shape(styled_bridge_solids)
    bridge.Representation = pdef
    builder.assign_to_layer(pdef, "CV-CV-Footbridge_Truss-P", "Civil Engineering / Structural - Modular Warren Truss Footbridge per NR-GN-CIV-200-07 - Proposed")
    builder.add_cad_metadata(bridge, "CV-CV-Footbridge_Truss-P", "CV", "CV", "Footbridge_Truss", "P", "Pr_20_85_32_88", "Truss Bridges")

    pset = ifcopenshell.api.run("pset.add_pset", m, product=bridge, name="Pset_BridgeCommon")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset, properties={
        "Reference": "Network Rail Standard Modular Warren Truss Footbridge",
        "ClearHeadroom": 5.20,
        "ParapetHeight": 1.80,
        "SpanLength": 13.50,
        "DeckWidth": 2.40,
        "DesignLiveLoad": 5.0,
        "ComplianceStandard": "NR-GN-CIV-200-07 / BS EN 1993-2",
    })
    
    filepath = os.path.join(OUTPUT_DIR, filename)
    builder.save(filepath)


# ----------------------------------------------------------------------------------
# 4 & 7. Architectural Amenities (High-Detail Shelters, TVM, Benches, Cycle Shelter)
# ----------------------------------------------------------------------------------
def build_architectural_amenities(station_code, station_name):
    filename = f"DALW-CCS-{station_code}-01-M3-AR-0001.ifc"
    print(f"\n--- Generating High-Detail Architectural Amenities Model: {filename} ---")
    builder = IfcRailBuilder(f"DALW_{station_code}_Architectural_Project")
    m = builder.model
    
    railway = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailway", name="TeesValleyLine")
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=builder.site, products=[railway])
    
    station_fac = m.createIfcFacilityPartCommon(
        GlobalId=ifcopenshell.guid.new(),
        Name=f"{station_name}_Station_Architecture",
        PredefinedType="SUPERSTRUCTURE",
        UsageType="REGION",
        ObjectType="STATION_FACILITY"
    )
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[station_fac])
    
    # Platform-relative offsets, metres BEHIND the platform edge (rear fence is 6.0 m behind).
    # Positions follow the curved platform via platform_placement().
    SHELTER_D = 4.60   # rear half of the platform, well clear of the yellow line (1.25 m)
    FENCE_D = 5.25     # against the rear fence
    H = PLATFORM_HEIGHT

    # 1. High-Detail Passenger Waiting Shelters (Austin Mohawk Glazed Barrel-Vault Canopy)
    # Clear of footbridge trestle (u in [-3, 12]) and set well back from yellow line
    for s_name, plat, sx, sd, rot_z, desc in [
        (f"{station_code}_P1_Waiting_Shelter", "P1", -18.0, SHELTER_D, math.pi, "Platform 1 Modular Glazed Passenger Waiting Shelter"),
        (f"{station_code}_P2_Waiting_Shelter", "P2", 22.0, SHELTER_D, 0.0, "Platform 2 Modular Glazed Passenger Waiting Shelter"),
    ]:
        shelter_solids = build_shelter_geometry(builder)
        shelter = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcBuildingElementProxy", name=s_name, predefined_type="USERDEFINED")
        shelter.ObjectType = "PASSENGER_SHELTER"
        shelter.Description = f"{desc} with 6 HSS columns, curved polycarbonate canopy, 10mm glass, manifestation, integrated teak bench and timetable case"
        shelter.ObjectPlacement = platform_placement(builder, station_code, plat, sx, sd, H, local_rot_z=rot_z)
        pdef_sh, _ = builder.create_styled_shape(shelter_solids)
        shelter.Representation = pdef_sh
        builder.assign_to_layer(pdef_sh, "AR-AR-Passenger_Shelter-P", "Architecture - Modular Glazed Passenger Waiting Shelters - Proposed")
        builder.add_cad_metadata(shelter, "AR-AR-Passenger_Shelter-P", "AR", "AR", "Passenger_Shelter", "P", "Pr_40_50_07_79", "Passenger Shelters")
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=station_fac, products=[shelter])

        pset = ifcopenshell.api.run("pset.add_pset", m, product=shelter, name="Pset_ManufacturerCommon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset, properties={
            "Manufacturer": "Austin Mohawk / Macemain Amstad",
            "ModelReference": "Apex Glazed Station Shelter 6x2.2m",
            "GlazingSpecification": "10mm Clear Toughened Safety Glass with DDA Manifestation",
            "CanopySpecification": "UV-resistant Translucent Polycarbonate Barrel Vault",
            "Finish": "Network Rail Dark Blue Polyester Powder Coat (PPC)",
        })

    # 2. High-Detail Ticket Vending Machine (TVM) Kiosk (Scheidt & Bachmann)
    tvm_solids = build_tvm_geometry(builder)
    tvm = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcDistributionElement", name=f"{station_code}_Ticket_Vending_Machine", predefined_type="USERDEFINED")
    tvm.ObjectType = "TICKET_MACHINE"
    tvm.Description = "Network Rail standard self-service TVM kiosk with weather canopy, 19in daylight touchscreen, card reader, collection bowl and illuminated sign"
    tvm.ObjectPlacement = platform_placement(builder, station_code, "P1", -34.0, SHELTER_D + 0.35, H, local_rot_z=math.pi)
    pdef_tvm, _ = builder.create_styled_shape(tvm_solids)
    tvm.Representation = pdef_tvm
    builder.assign_to_layer(pdef_tvm, "AR-EP-Ticket_Machine-P", "Architecture / E&P - Passenger Ticket Vending Machine Kiosks - Proposed")
    builder.add_cad_metadata(tvm, "AR-EP-Ticket_Machine-P", "AR", "EP", "Ticket_Machine", "P", "Pr_75_50_76_89", "Ticket Vending Machines")
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=station_fac, products=[tvm])

    pset_tvm = ifcopenshell.api.run("pset.add_pset", m, product=tvm, name="Pset_DistributionElementCommon")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_tvm, properties={
        "Manufacturer": "Scheidt & Bachmann / Worldline",
        "ModelReference": "Ticket XPress NR-DDA-2026",
        "PaymentMethods": "Contactless, ApplePay, GooglePay, Chip & PIN, Cash",
        "Display": "19-inch High-Brightness Touchscreen",
        "IPRating": "IP65 Weatherproof",
    })
    
    # 3. High-Detail Network Rail 3-Seater Teak Platform Benches
    # Positioned against the rear palisade fence (v = +-7.80m) facing squarely towards the tracks
    for b_name, plat, bx, rot_z in [
        (f"{station_code}_Bench_P1_West", "P1", -8.0, 0.0),
        (f"{station_code}_Bench_P1_East", "P1", 22.0, 0.0),
        (f"{station_code}_Bench_P1_FarEast", "P1", 38.0, 0.0),
        (f"{station_code}_Bench_P2_FarWest", "P2", -36.0, math.pi),
        (f"{station_code}_Bench_P2_West", "P2", -20.0, math.pi),
        (f"{station_code}_Bench_P2_East", "P2", 36.0, math.pi),
    ]:
        bench_solids = build_bench_geometry(builder)
        bench = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcFurnishingElement", name=b_name, predefined_type="USERDEFINED")
        bench.ObjectType = "BENCH"
        bench.Description = "Network Rail standard 3-seater ergonomic hardwood teak and powder coated dark blue steel platform bench (facing track against rear fence)"
        bench.ObjectPlacement = platform_placement(builder, station_code, plat, bx, FENCE_D, H, local_rot_z=rot_z)
        pdef_b, _ = builder.create_styled_shape(bench_solids)
        bench.Representation = pdef_b
        builder.assign_to_layer(pdef_b, "AR-AR-Station_Seating-P", "Architecture - Network Rail Standard Platform Benches - Proposed")
        builder.add_cad_metadata(bench, "AR-AR-Station_Seating-P", "AR", "AR", "Station_Seating", "P", "Pr_40_50_07_08", "Benches")
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=station_fac, products=[bench])

    # 4. High-Detail Sheffield Cycle Shelter (Curved Arch Portal Frame with 4 Toast Racks)
    cycle_solids = build_cycle_shelter_geometry(builder)
    cycle_shelter = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcBuildingElementProxy", name=f"{station_code}_Cycle_Shelter", predefined_type="USERDEFINED")
    cycle_shelter.ObjectType = "CYCLE_SHELTER"
    cycle_shelter.Description = "Modular curved arch galvanized steel cycle parking shelter with UV-resistant polycarbonate roof and 4 stainless steel Sheffield toast racks"
    cycle_shelter.ObjectPlacement = platform_placement(builder, station_code, "P1", -44.0, SHELTER_D, H, local_rot_z=math.pi)
    pdef_cs, _ = builder.create_styled_shape(cycle_solids)
    cycle_shelter.Representation = pdef_cs
    builder.assign_to_layer(pdef_cs, "AR-AR-Cycle_Shelter-P", "Architecture - Sheffield Modular Curved Cycle Shelters & Stands - Proposed")
    builder.add_cad_metadata(cycle_shelter, "AR-AR-Cycle_Shelter-P", "AR", "AR", "Cycle_Shelter", "P", "Pr_40_50_07_18", "Cycle Shelters")
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=station_fac, products=[cycle_shelter])

    # 5. High-Detail Dual-Stream Station Recycling & Waste Bins
    for bin_name, plat, bin_x, rot_z in [
        (f"{station_code}_Bin_P1", "P1", -5.0, 0.0),
        (f"{station_code}_Bin_P2", "P2", 14.0, math.pi),
    ]:
        bin_solids = build_waste_bin_geometry(builder)
        st_bin = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcFurnishingElement", name=bin_name, predefined_type="USERDEFINED")
        st_bin.ObjectType = "WASTE_BIN"
        st_bin.Description = "Network Rail approved fire-resistant dual-stream stainless steel platform recycling and waste bin station"
        st_bin.ObjectPlacement = platform_placement(builder, station_code, plat, bin_x, FENCE_D - 0.20, H, local_rot_z=rot_z)
        pdef_bin, _ = builder.create_styled_shape(bin_solids)
        st_bin.Representation = pdef_bin
        builder.assign_to_layer(pdef_bin, "AR-AR-Waste_Bin-P", "Architecture - Dual-Stream Platform Recycling & Waste Bins - Proposed")
        builder.add_cad_metadata(st_bin, "AR-AR-Waste_Bin-P", "AR", "AR", "Waste_Bin", "P", "Pr_40_50_96_68", "Recycling and Litter Bins")
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=station_fac, products=[st_bin])

    pset_fac = ifcopenshell.api.run("pset.add_pset", m, product=station_fac, name="Pset_ManufacturerTypeInformation")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_fac, properties={
        "Manufacturer": "Network Rail Station Services / Small Stations Kit of Parts",
        "ModelReference": "Category F Unstaffed Commuter Station",
    })
    
    filepath = os.path.join(OUTPUT_DIR, filename)
    builder.save(filepath)


# ----------------------------------------------------------------------------------
# 8. Electrical Signalling Discipline: DALW-CCS-RUT-ZZ-M3-ES-0001.ifc
# ----------------------------------------------------------------------------------
def build_signalling_telecoms():
    filename = "DALW-CCS-RUT-ZZ-M3-ES-0001.ifc"
    print(f"\n--- Generating Electrical Signalling & Telecoms Model: {filename} ---")
    builder = IfcRailBuilder("DALW_Signalling_Telecoms_Project")
    m = builder.model
    
    railway = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailway", name="TeesValleyLine")
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=builder.site, products=[railway])
    
    sig_system = m.createIfcRailwayPart(
        GlobalId=ifcopenshell.guid.new(),
        Name="Route_Signalling_and_Telecoms",
        PredefinedType="LINESIDE",
        UsageType="LONGITUDINAL"
    )
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[sig_system])
    
    signal_black_style = builder.get_or_create_style("SignalHeadBlack", (0.10, 0.10, 0.12))
    aws_yellow_style = builder.get_or_create_style("AWSMagnetYellow", (0.95, 0.85, 0.10))
    loc_grey_style = builder.get_or_create_style("LocCaseGrey", (0.65, 0.67, 0.70))
    nr_blue_style = builder.get_or_create_style("SignageNRBlue", (0.08, 0.18, 0.35))
    help_point_orange = builder.get_or_create_style("HelpPointOrange", (0.95, 0.50, 0.10))
    
    # Mainline colour light signals - positioned by distance along the alignment (illustrative
    # positions, not from a signalling plan). UK practice: signals normally stand to the LEFT of
    # the line in the direction of travel. Up = westbound on the south track (left = south);
    # Down = eastbound on the north track (left = north).
    alw_end = max(p["s_end"] for p in AS.stations["ALW"]["platforms"].values())
    signals_data = [
        # name, track, distance along route, description
        ("Signal_DIN_Up_Home", "UP", AS.station_s("DIN") + 167.0, "3-aspect LED colour light signal, Up line, east of Dinsdale (illustrative)"),
        ("Signal_ALW_Dn_Dist", "DOWN", AS.station_s("ALW") - 224.0, "3-aspect LED colour light signal, Down line, approach to Allens West (illustrative)"),
        ("Signal_ALW_Dn_Xing", "DOWN", alw_end + 15.0, "3-aspect LED colour light signal, Down line, east end of Allens West (illustrative)"),
    ]
    SIGNAL_OFFSET = 3.0   # m from track centreline to signal mast (assumed)

    for sig_id, tkey, s_sig, desc in signals_data:
        side = -1.0 if tkey == "UP" else 1.0          # left of travel direction (Up = south track)
        trk = TRACK_UP if tkey == "UP" else TRACK_DOWN
        s_t = track_s(trk, s_sig)
        facing = 0.0 if tkey == "UP" else math.pi      # head faces approaching trains
        approach = 1.0 if tkey == "UP" else -1.0       # Up trains approach from the east (+s)
        sig_mast = builder.make_cylinder_solid(0.12, 5.0, 0.0, 0.0, 0.0)
        sig_head = builder.make_box_solid(0.45, 0.40, 1.30, 0.0, 0.0, 3.8)
        pdef_sig, rep_sig = builder.create_composite_geometry([sig_mast, sig_head])

        sig = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSignal", name=sig_id, predefined_type="VISUAL")
        sig.ObjectType = "COLOUR_LIGHT_SIGNAL"
        sig.Description = desc
        sig.ObjectPlacement = route_placement(builder, s_t, side * SIGNAL_OFFSET, 0.0, facing, alignment=trk)
        sig.Representation = pdef_sig
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_sig, styles=[signal_black_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[sig])
        builder.assign_to_layer(pdef_sig, "SG-SG-Signals-P", "Signalling - Colour Light Signals - Proposed")
        builder.add_cad_metadata(sig, "SG-SG-Signals-P", "SG", "SG", "Signals", "P", "Pr_65_70_80_14", "Colour Light Signals")

        # AWS magnet in the four-foot, 180 m on the approach to the signal, seated on the sleepers
        aws = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSensor", name=f"AWS_{sig_id}", predefined_type="USERDEFINED")
        aws.ObjectType = "AWS_MAGNET"
        aws.ObjectPlacement = route_placement(builder, s_t + approach * 180.0, 0.0, SLEEPER_TOP_DZ, 0.0, alignment=trk)
        pdef_aws, rep_aws = builder.create_box_geometry(0.30, 0.60, 0.15, 0.0, 0.0, 0.0)
        aws.Representation = pdef_aws
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_aws, styles=[aws_yellow_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[aws])
        builder.assign_to_layer(pdef_aws, "SG-SG-AWS_Magnet-P", "Signalling - AWS Magnets - Proposed")
        builder.add_cad_metadata(aws, "SG-SG-AWS_Magnet-P", "SG", "SG", "AWS_Magnet", "P", "Pr_65_70_80_05", "Automatic Warning System (AWS) Magnets")

        # Location case beside the signal, further from the track
        loc = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcDistributionElement", name=f"LocCase_{sig_id}", predefined_type="USERDEFINED")
        loc.ObjectType = "LOCATION_CASE"
        loc.ObjectPlacement = route_placement(builder, s_t - approach * 5.0, side * (SIGNAL_OFFSET + 1.5), 0.0, alignment=trk)
        pdef_loc, rep_loc = builder.create_box_geometry(0.80, 0.60, 1.40, 0.0, 0.0, 0.0)
        loc.Representation = pdef_loc
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_loc, styles=[loc_grey_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[loc])
        builder.assign_to_layer(pdef_loc, "SG-SG-Location_Case-P", "Signalling - Location Cases - Proposed")
        builder.add_cad_metadata(loc, "SG-SG-Location_Case-P", "SG", "SG", "Location_Case", "P", "Pr_65_70_80_48", "Location Cases")

    # Passenger Information Displays (CIS), Help Points, and Grounded Totems on 6m Platforms
    conc_style = builder.get_or_create_style("FoundationConcrete", (0.80, 0.80, 0.80))
    steel_style = builder.get_or_create_style("GalvanizedBaseplate", (0.65, 0.67, 0.70))
    red_logo_style = builder.get_or_create_style("RailRedLogo", (0.85, 0.15, 0.15))
    white_style = builder.get_or_create_style("StationSignWhite", (0.95, 0.95, 0.95))

    # High-Detail Grounded Station Totem Assembly
    totem_solids = []
    # 1. Precast Concrete Foundation Plinth (600 x 400 x 150mm) resting firmly on platform deck
    totem_plinth = builder.make_box_solid(0.60, 0.40, 0.15, 0.0, 0.0, 0.0)
    totem_solids.append((totem_plinth, conc_style))
    # 2. Galvanized Steel Base Flange Plate (450 x 250 x 20mm) with 4 M20 anchor bolts
    totem_baseplate = builder.make_box_solid(0.45, 0.25, 0.02, 0.0, 0.0, 0.15)
    totem_solids.append((totem_baseplate, steel_style))
    for bx, by in [(-0.18, -0.09), (-0.18, 0.09), (0.18, -0.09), (0.18, 0.09)]:
        bolt = builder.make_cylinder_solid(0.015, 0.04, bx, by, 0.17)
        totem_solids.append((bolt, steel_style))
    # 3. Main Network Rail Dark Blue Monolith Pylon Column (400 x 150 x 2.80m)
    totem_pylon = builder.make_box_solid(0.40, 0.15, 2.80, 0.0, 0.0, 0.17)
    totem_solids.append((totem_pylon, nr_blue_style))
    # 4. White Station Identity Sign Fascia Panel (360 x 1200 x 10mm)
    sign_face_f = builder.make_box_solid(0.36, 0.01, 1.20, 0.0, -0.076, 1.40)
    sign_face_b = builder.make_box_solid(0.36, 0.01, 1.20, 0.0, 0.076, 1.40)
    totem_solids.append((sign_face_f, white_style))
    totem_solids.append((sign_face_b, white_style))
    # 5. Illuminated Double-Arrow Rail Header Module at top (400 x 160 x 350mm)
    top_header = builder.make_box_solid(0.40, 0.16, 0.35, 0.0, 0.0, 2.97)
    totem_solids.append((top_header, red_logo_style))
    pdef_tot, _ = builder.create_styled_shape(totem_solids)

    for st_code in ["DIN", "ALW"]:
        # P1 (South, py = -5.55m center / -7.60m rear), P2 (North, py = +5.55m center / +7.60m rear)
        for p_num, plat, rot_z in [(1, "P1", math.pi), (2, "P2", 0.0)]:
            # Passenger Information Displays (CIS) suspended at platform center
            cis = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcAudioVisualAppliance", name=f"{st_code}_CIS_Platform_{p_num}", predefined_type="DISPLAY")
            cis.Description = f"Next Train Passenger Information LED Matrix Display P{p_num}"
            cis.ObjectPlacement = platform_placement(builder, st_code, plat, -6.0, 3.00, PLATFORM_HEIGHT + 2.285, local_rot_z=rot_z)
            pdef_cis, rep_cis = builder.create_box_geometry(1.80, 0.20, 0.50, 0.0, 0.0, 0.25)
            cis.Representation = pdef_cis
            ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_cis, styles=[nr_blue_style])
            ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[cis])
            builder.assign_to_layer(pdef_cis, "TL-TL-CIS_Display-P", "Telecommunications - Customer Information Screens (CIS) - Proposed")
            builder.add_cad_metadata(cis, "TL-TL-CIS_Display-P", "TL", "TL", "CIS_Display", "P", "Pr_70_75_51_22", "Customer Information Screens")
            
            # Help Point at rear walk corridor
            help_pt = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcCommunicationsAppliance", name=f"{st_code}_HelpPoint_P{p_num}", predefined_type="USERDEFINED")
            help_pt.ObjectType = "HELP_POINT"
            help_pt.Description = "Network Rail DDA Passenger Help Point & Information Call Unit"
            help_pt.ObjectPlacement = platform_placement(builder, st_code, plat, -10.0, 5.05, PLATFORM_HEIGHT, local_rot_z=rot_z)
            pdef_hp, rep_hp = builder.create_box_geometry(0.30, 0.25, 1.60, 0.0, 0.0, 0.80)
            help_pt.Representation = pdef_hp
            ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_hp, styles=[help_point_orange])
            ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[help_pt])
            builder.assign_to_layer(pdef_hp, "TL-TL-Help_Point-P", "Telecommunications - Passenger Help & Emergency Call Points - Proposed")
            builder.add_cad_metadata(help_pt, "TL-TL-Help_Point-P", "TL", "TL", "Help_Point", "P", "Pr_70_75_87_35", "Emergency and Passenger Help Points")
            
            # Grounded Station Totem located on level platform concourse at u = -28.0m on concrete foundation plinth
            totem = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSign", name=f"{st_code}_Station_Totem_P{p_num}", predefined_type="PICTORAL")
            totem.ObjectType = "SIGNAGE_TOTEM"
            totem.Description = "Double-sided illuminated Network Rail station identification totem seated on 600x400x150mm concrete plinth"
            totem.ObjectPlacement = platform_placement(builder, st_code, plat, -28.0, 4.85, PLATFORM_HEIGHT, local_rot_z=rot_z)
            totem.Representation = pdef_tot
            ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[totem])
            builder.assign_to_layer(pdef_tot, "TL-TL-Station_Totem-P", "Telecommunications / Wayfinding - Station Identification Totem Signs - Proposed")
            builder.add_cad_metadata(totem, "TL-TL-Station_Totem-P", "TL", "TL", "Station_Totem", "P", "Pr_40_50_76_78", "Station Identity Signage")

    filepath = os.path.join(OUTPUT_DIR, filename)
    builder.save(filepath)


# ----------------------------------------------------------------------------------
# 9. Electrical Power & Lighting Discipline: DALW-CCS-RUT-01-M3-EP-0001.ifc
# ----------------------------------------------------------------------------------
def build_electrical_lighting():
    filename = "DALW-CCS-RUT-01-M3-EP-0001.ifc"
    print(f"\n--- Generating Electrical Power & Lighting Model: {filename} ---")
    builder = IfcRailBuilder("DALW_Electrical_Power_Project")
    m = builder.model
    
    railway = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailway", name="TeesValleyLine")
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=builder.site, products=[railway])
    
    power_system = m.createIfcRailwayPart(
        GlobalId=ifcopenshell.guid.new(),
        Name="Route_Power_and_Lighting",
        PredefinedType="LINESIDE",
        UsageType="LONGITUDINAL"
    )
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[power_system])
    
    column_style = builder.get_or_create_style("LightingColumnGrey", (0.75, 0.76, 0.78))
    luminaire_style = builder.get_or_create_style("TeceoLuminaireAnthracite", (0.22, 0.24, 0.26))
    lens_style = builder.get_or_create_style("TeceoOpticLens", (0.95, 0.95, 0.90), transparency=0.20)
    bolt_style = builder.get_or_create_style("GalvanizedAnchorBolts", (0.60, 0.62, 0.65))
    fp_green_style = builder.get_or_create_style("FeederPillarGreen", (0.15, 0.35, 0.18))
    
    def build_high_lod_lighting_column():
        col_solids = []
        # 1. Base Mounting Flange Plate (350x350x25mm steel plate resting flush on platform)
        base_plate = builder.make_box_solid(0.35, 0.35, 0.025, 0.0, 0.0, 0.0)
        col_solids.append((base_plate, column_style))
        
        # 2. 4 Anchor Bolts with Washers (M24x60mm)
        for bx, by in [(-0.12, -0.12), (-0.12, 0.12), (0.12, -0.12), (0.12, 0.12)]:
            bolt = builder.make_cylinder_solid(0.016, 0.06, bx, by, 0.025)
            col_solids.append((bolt, bolt_style))
            
        # 3. Lower Column Shaft (168mm diameter, 1.50m height)
        col_lower = builder.make_cylinder_solid(0.084, 1.50, 0.0, 0.0, 0.025)
        col_solids.append((col_lower, column_style))
        
        # 4. Flush Weatherproof Cable Termination / Inspection Door Hatch (450x110mm)
        door_hatch = builder.make_box_solid(0.11, 0.02, 0.45, 0.0, -0.08, 0.60)
        col_solids.append((door_hatch, column_style))
        
        # 5. Reducer Transition Collar (168mm -> 114mm)
        col_reducer = builder.make_cylinder_solid(0.070, 0.15, 0.0, 0.0, 1.525)
        col_solids.append((col_reducer, column_style))
        
        # 6. Upper Column Shaft (114mm diameter, 4.325m height up to 6.0m)
        col_upper = builder.make_cylinder_solid(0.057, 4.325, 0.0, 0.0, 1.675)
        col_solids.append((col_upper, column_style))
        
        # 7. Curved Tubular Outreach Bracket Arm extending 0.80m over platform toward track (+Y)
        arm = builder.make_sloped_cylinder_solid(0.030, 0.0, 0.0, 6.00, 0.0, 0.80, 6.25)
        col_solids.append((arm, column_style))

        # 8. Mechanical Mounting Clamp Sleeve (Spigot connection collar directly securing arm to fixture)
        clamp = builder.make_cylinder_solid(0.038, 0.08, 0.0, 0.76, 6.21)
        col_solids.append((clamp, column_style))
        
        # 9. Urbis Schreder Teceo 1 LED Luminaire Body (650x280x115mm) seated firmly on outreach arm
        lum_body = builder.make_box_solid(0.28, 0.65, 0.11, 0.0, 1.05, 6.20)
        col_solids.append((lum_body, luminaire_style))
        
        # 10. Optical Flat Glass Lens / LED Array Module on underside
        lum_lens = builder.make_box_solid(0.22, 0.45, 0.015, 0.0, 1.08, 6.14)
        col_solids.append((lum_lens, lens_style))
        
        # 11. Zhaga / NEMA Photocell Receptacle on canopy top
        photocell = builder.make_cylinder_solid(0.035, 0.03, 0.0, 0.95, 6.26)
        col_solids.append((photocell, luminaire_style))
        
        return col_solids

    col_solids = build_high_lod_lighting_column()
    pdef_col, _ = builder.create_styled_shape(col_solids)
    
    # 6m Galvanized Steel Platform Lighting Columns located at clash-free coordinates:
    # Zero clash with footbridge (u in [-3, 12]), waiting shelters (P1: [-21, -15], P2: [19, 25]),
    # cycle shelter (P1: [-46, -42]), TVM (P1: -34), or station totems (u = -28.0)
    col_layouts = [
        (1, "P1", 0.0, [-49.0, -24.0, -8.0, 18.0, 34.0, 48.0]),
        (2, "P2", math.pi, [-48.0, -32.0, -8.0, 15.0, 32.0, 48.0]),
    ]
    for st_code in ["DIN", "ALW"]:
        for p_num, plat, rot_z, coords in col_layouts:
            for i, col_u in enumerate(coords):
                col = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcLightFixture", name=f"{st_code}_Lighting_Col_P{p_num}_{i+1}", predefined_type="POINTSOURCE")
                col.ObjectType = "PLATFORM_LIGHTING_COLUMN"
                col.Description = "6m Flange-mounted galvanized steel tapered column with outreach bracket arm and Urbis Schreder Teceo 150W LED luminaire per BS EN 12464-2"
                col.ObjectPlacement = platform_placement(builder, st_code, plat, float(col_u), 4.25, PLATFORM_HEIGHT, local_rot_z=rot_z)
                col.Representation = pdef_col
                ifcopenshell.api.run("spatial.assign_container", m, relating_structure=power_system, products=[col])
                builder.assign_to_layer(pdef_col, "EP-EP-Lighting_Column-P", "Electrification & Plant - 6m Tubular Steel Lighting Columns & LED Luminaires - Proposed")
                builder.add_cad_metadata(col, "EP-EP-Lighting_Column-P", "EP", "EP", "Lighting_Column", "P", "Pr_70_70_48_50", "Platform Lighting Columns")
                
                pset = ifcopenshell.api.run("pset.add_pset", m, product=col, name="Pset_LightFixtureTypeCommon")
                ifcopenshell.api.run("pset.edit_pset", m, pset=pset, properties={
                    "Reference": "Urbis Schreder Teceo 1 150W LED",
                    "Status": "NEW",
                    "ColorTemperature": "4000K",
                    "LuminousFlux": 18500.0,
                    "TotalWattage": 150.0,
                    "IPRating": "IP66",
                })
                mat_col = ifcopenshell.api.run("material.add_material", m, name="Galvanized Structural Steel S355")
                ifcopenshell.api.run("material.assign_material", m, products=[col], material=mat_col)

        # Station Main Feeder Pillar (400V 3-Phase Distribution) against rear boundary fence
        fp = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcDistributionBoard", name=f"{st_code}_Main_Feeder_Pillar", predefined_type="USERDEFINED")
        fp.ObjectType = "FEEDER_PILLAR"
        fp.Description = "GRP weatherproof lineside feeder pillar 400V 3-Phase DNO supply intake"
        fp.ObjectPlacement = platform_placement(builder, st_code, "P1", 44.0, 5.25, PLATFORM_HEIGHT)
        pdef_fp, rep_fp = builder.create_box_geometry(1.10, 0.45, 1.40, 0.0, 0.0, 0.70)
        fp.Representation = pdef_fp
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_fp, styles=[fp_green_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=power_system, products=[fp])
        builder.assign_to_layer(pdef_fp, "EP-EP-Feeder_Pillar-P", "Electrification & Plant - 400V 3-Phase Low Voltage Distribution Feeder Pillars - Proposed")
        builder.add_cad_metadata(fp, "EP-EP-Feeder_Pillar-P", "EP", "EP", "Feeder_Pillar", "P", "Pr_60_70_26_28", "Electrical Feeder Pillars")

    filepath = os.path.join(OUTPUT_DIR, filename)
    builder.save(filepath)


# ----------------------------------------------------------------------------------
# 10. Spatial / Geographical Coordination: DALW-CCS-ALL-ZZ-M3-GS-0001.ifc
# ----------------------------------------------------------------------------------
def build_geographical_spatial():
    filename = "DALW-CCS-ALL-ZZ-M3-GS-0001.ifc"
    print(f"\n--- Generating Geographical/Spatial Coordination Model: {filename} ---")
    builder = IfcRailBuilder("DALW_Geographical_Spatial_Master")
    m = builder.model
    
    railway = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailway", name="TeesValleyLine_Corridor")
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=builder.site, products=[railway])
    
    corridor_style = builder.get_or_create_style("CorridorBoundary", (0.20, 0.60, 0.85), transparency=0.85)
    station_style = builder.get_or_create_style("StationZone", (0.20, 0.85, 0.35), transparency=0.75)
    
    # 1. Overall Railway Corridor Spatial Bounding Prism (Curved Swept Corridor Envelope)
    corridor_site = m.createIfcRailwayPart(
        GlobalId=ifcopenshell.guid.new(),
        Name="Master_Railway_Corridor_Bounds",
        PredefinedType="LINESIDE",
        UsageType="LONGITUDINAL"
    )
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[corridor_site])
    
    c_mesh = triangulated_sweep(m, sweep_frames(ROUTE, ROUTE.stations(chord_tol=0.02, max_step=50.0)),
                                rect(-12.0, 12.0, -5.0, 10.0))
    c_pdef, c_rep = tessellated_shape(builder, [c_mesh])

    c_proxy = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcGeographicElement", name="Master_Corridor_Right_Of_Way", predefined_type="USERDEFINED")
    c_proxy.ObjectType = "CORRIDOR_RIGHT_OF_WAY"
    c_proxy.Representation = c_pdef
    c_proxy.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
    ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=c_rep, styles=[corridor_style])
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=corridor_site, products=[c_proxy])
    builder.assign_to_layer(c_pdef, "SU-SU-Corridor_Boundary-P", "Survey - Rail Corridor Boundary Swept Envelope - Proposed")
    builder.add_cad_metadata(c_proxy, "SU-SU-Corridor_Boundary-P", "SU", "SU", "Corridor_Boundary", "P", "Pr_20_90_30_08", "Corridor Envelopes")
    
    # 2. Dinsdale and Allens West Station Precinct Spatial Envelopes
    for st_code, st_name in [("DIN", "Dinsdale"), ("ALW", "Allens_West")]:
        st_site = m.createIfcFacilityPartCommon(
            GlobalId=ifcopenshell.guid.new(),
            Name=f"{st_name}_Precinct_Spatial_Envelope",
            PredefinedType="SUPERSTRUCTURE",
            UsageType="REGION",
            ObjectType="STATION_PRECINCT"
        )
        ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[st_site])
        
        st_proxy = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcGeographicElement", name=f"{st_code}_Precinct_Zone", predefined_type="USERDEFINED")
        st_proxy.ObjectType = "STATION_PRECINCT_BOUNDS"
        st_proxy.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
        ps_ = AS.stations[st_code]["platforms"].values()
        pa, pb = min(p["s_start"] for p in ps_) - 15.0, max(p["s_end"] for p in ps_) + 15.0
        pdef_st, rep_st = tessellated_shape(builder, [route_band(builder, pa, pb, -13.0, 13.0, 0.0, 12.0)])
        st_proxy.Representation = pdef_st
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_st, styles=[station_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=st_site, products=[st_proxy])
        builder.assign_to_layer(pdef_st, "SU-SU-Station_Precinct-P", "Survey - Station Precinct Spatial Envelopes - Proposed")
        builder.add_cad_metadata(st_proxy, "SU-SU-Station_Precinct-P", "SU", "SU", "Station_Precinct", "P", "Pr_20_90_30_76", "Station Precincts")

    filepath = os.path.join(OUTPUT_DIR, filename)
    builder.save(filepath)


# ----------------------------------------------------------------------------------
# 11. Route Boundary Fencing & Level Crossing: DALW-CCS-RUT-00-M3-CV-0001.ifc
# ----------------------------------------------------------------------------------
def build_route_fencing_and_crossing():
    filename = "DALW-CCS-RUT-00-M3-CV-0001.ifc"
    print(f"\n--- Generating Route Boundary Fencing & Level Crossing Model: {filename} ---")
    builder = IfcRailBuilder("DALW_Route_Civil_Fencing_Project")
    m = builder.model

    railway = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailway", name="TeesValleyLine")
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=builder.site, products=[railway])

    fencing_part = m.createIfcRailwayPart(
        GlobalId=ifcopenshell.guid.new(),
        Name="Route_Corridor_Boundary_Fencing",
        PredefinedType="LINESIDE",
        UsageType="LONGITUDINAL"
    )
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[fencing_part])

    crossing_part = m.createIfcRailwayPart(
        GlobalId=ifcopenshell.guid.new(),
        Name="Pedestrian_Level_Crossing",
        PredefinedType="LINESIDE",
        UsageType="REGION"
    )
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[crossing_part])

    palisade_style = builder.get_or_create_style("PalisadeFenceSteelGalv", (0.72, 0.74, 0.76))
    mesh_style = builder.get_or_create_style("WireMeshPPCGreen", (0.12, 0.35, 0.18), transparency=0.25)
    rubber_style = builder.get_or_create_style("RubberCrossingPanel", (0.20, 0.20, 0.22))
    sign_style = builder.get_or_create_style("WarningSignFace", (0.95, 0.95, 0.95))
    sign_post_style = builder.get_or_create_style("SignPostGalv", (0.75, 0.75, 0.78))

    # Pedestrian crossing location. The earlier position (E 435901.0, N 513662.673) was expressed in
    # the old, distorted track frame; it is converted back and projected onto the alignment here.
    _p = (435901.0 - 434583.0) / (441374.0 - 434583.0)
    _cx, _cy = 435901.0 - 9.80 * _p - DINSDALE_E, 513662.673 + 54.26 * _p - DINSDALE_N
    CROSSING_S, _ = ROUTE.h.project(_cx, _cy)
    CROSSING_GAP = 1.5     # m either side of the crossing centre
    FENCE_V = HALF_MAX + 5.50   # boundary fence >= 5.5 m outside each track centreline (assumed)

    # Route fences stop at the station platform envelopes (platform fences take over there)
    exclusions = [(CROSSING_S - CROSSING_GAP, CROSSING_S + CROSSING_GAP)]
    for code in ("DIN", "ALW"):
        ps_ = AS.stations[code]["platforms"].values()
        exclusions.append((min(p["s_start"] for p in ps_) - 2.0, max(p["s_end"] for p in ps_) + 2.0))
    exclusions.sort()
    runs, cur = [], 0.0
    for a_, b_ in exclusions:
        if a_ > cur:
            runs.append((cur, a_))
        cur = max(cur, b_)
    if cur < ROUTE.length:
        runs.append((cur, ROUTE.length))

    def fence_bays(v_off, bay_len, rep_map):
        items, total = [], 0.0
        for ra, rb in runs:
            L = rb - ra
            if L < 1.0:
                continue
            n = max(1, int(round(L / bay_len)))
            for k in range(n):
                sa, sb = ra + L * k / n, ra + L * (k + 1) / n
                xa, ya, za, _ = ROUTE.xyz(sa, v_off)
                xb, yb, zb, _ = ROUTE.xyz(sb, v_off)
                chord = math.hypot(xb - xa, yb - ya)
                ux, uy = (xb - xa) / chord, (yb - ya) / chord
                op = m.createIfcCartesianTransformationOperator3D(
                    m.createIfcDirection((ux, uy, 0.0)), m.createIfcDirection((-uy, ux, 0.0)),
                    m.createIfcCartesianPoint((float(xa), float(ya), float(za))), float(chord / bay_len),
                    m.createIfcDirection((0.0, 0.0, 1.0)))
                items.append(m.createIfcMappedItem(rep_map, op))
                total += chord
        return items, total

    # ==============================================================================
    # 1. SOUTH BOUNDARY: 1.8m Galvanized Steel Palisade Security Fence (BS 1722-12)
    #    Instanced 2.75m bays with RSJ posts, RSA rails, and 17 triple-point 'W' pales
    # ==============================================================================
    pt_origin = m.createIfcCartesianPoint((0.0, 0.0, 0.0))
    axis_z = m.createIfcDirection((0.0, 0.0, 1.0))
    dir_x = m.createIfcDirection((1.0, 0.0, 0.0))
    dir_y = m.createIfcDirection((0.0, 1.0, 0.0))
    ext_z = m.createIfcDirection((0.0, 0.0, 1.0)) # Local +Z extrusion vector
    origin_placement = m.createIfcAxis2Placement3D(pt_origin, axis_z, dir_x)

    palisade_solids = []

    # A. RSJ Post (100x55mm, 1.85m tall) at origin x=0
    prof_rsj = m.createIfcIShapeProfileDef("AREA", "RSJ100x55", None, 0.055, 0.100, 0.005, 0.007, None, None, None)
    solid_rsj = m.createIfcExtrudedAreaSolid(prof_rsj, origin_placement, ext_z, 1.85)
    palisade_solids.append(solid_rsj)

    # B. Top & Bottom RSA Rails (50x50x6mm angle) extruded 2.75m horizontally along global +X
    prof_rail = m.createIfcLShapeProfileDef("AREA", "RSA50x50x6", None, 0.050, 0.050, 0.006, None, None, None)
    
    pos_top_rail = m.createIfcAxis2Placement3D(m.createIfcCartesianPoint((0.0, 0.035, 1.50)), dir_x, dir_y)
    solid_top_rail = m.createIfcExtrudedAreaSolid(prof_rail, pos_top_rail, ext_z, 2.75)
    palisade_solids.append(solid_top_rail)

    pos_bot_rail = m.createIfcAxis2Placement3D(m.createIfcCartesianPoint((0.0, 0.035, 0.30)), dir_x, dir_y)
    solid_bot_rail = m.createIfcExtrudedAreaSolid(prof_rail, pos_bot_rail, ext_z, 2.75)
    palisade_solids.append(solid_bot_rail)

    # C. 17 Corrugated 'W' Pales with Triple-Point Crowns per 2.75m Bay
    pale_pts = [
        m.createIfcCartesianPoint((-0.035, 0.0)),
        m.createIfcCartesianPoint((-0.020, 0.020)),
        m.createIfcCartesianPoint((0.0, 0.005)),
        m.createIfcCartesianPoint((0.020, 0.020)),
        m.createIfcCartesianPoint((0.035, 0.0)),
        m.createIfcCartesianPoint((0.032, -0.003)),
        m.createIfcCartesianPoint((0.019, 0.016)),
        m.createIfcCartesianPoint((0.0, 0.002)),
        m.createIfcCartesianPoint((-0.019, 0.016)),
        m.createIfcCartesianPoint((-0.032, -0.003)),
    ]
    pale_poly = m.createIfcPolyline(pale_pts)
    prof_pale = m.createIfcArbitraryClosedProfileDef("AREA", "Pale_W_Section", pale_poly)
    prof_cap_ctr = m.createIfcRectangleProfileDef("AREA", None, None, 0.018, 0.012)
    prof_cap_side = m.createIfcRectangleProfileDef("AREA", None, None, 0.010, 0.008)

    bay_len = 2.75
    num_pales = 17
    spacing = bay_len / num_pales
    for i in range(num_pales):
        px = (i + 0.5) * spacing
        # Main Pale Body (1.75m high from z=0.05 to z=1.80m)
        pos_pale = m.createIfcAxis2Placement3D(m.createIfcCartesianPoint((float(px), 0.065, 0.05)), axis_z, dir_x)
        solid_pale = m.createIfcExtrudedAreaSolid(prof_pale, pos_pale, ext_z, 1.75)
        palisade_solids.append(solid_pale)

        # Triple Point Central Spear (60mm spike from z=1.80 to 1.86m)
        pos_cap_c = m.createIfcAxis2Placement3D(m.createIfcCartesianPoint((float(px), 0.065, 1.80)), axis_z, dir_x)
        solid_cap_c = m.createIfcExtrudedAreaSolid(prof_cap_ctr, pos_cap_c, ext_z, 0.06)
        palisade_solids.append(solid_cap_c)

        # Triple Point Left & Right Notched Spears (30mm spikes from z=1.80 to 1.83m)
        pos_cap_l = m.createIfcAxis2Placement3D(m.createIfcCartesianPoint((float(px - 0.024), 0.065, 1.80)), axis_z, dir_x)
        solid_cap_l = m.createIfcExtrudedAreaSolid(prof_cap_side, pos_cap_l, ext_z, 0.03)
        palisade_solids.append(solid_cap_l)

        pos_cap_r = m.createIfcAxis2Placement3D(m.createIfcCartesianPoint((float(px + 0.024), 0.065, 1.80)), axis_z, dir_x)
        solid_cap_r = m.createIfcExtrudedAreaSolid(prof_cap_side, pos_cap_r, ext_z, 0.03)
        palisade_solids.append(solid_cap_r)

    rep_palisade_bay = m.createIfcShapeRepresentation(builder.body_context, "Body", "SweptSolid", palisade_solids)
    ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_palisade_bay, styles=[palisade_style])
    rep_map_palisade = m.createIfcRepresentationMap(origin_placement, rep_palisade_bay)

    south_mapped_items, total_south_length = fence_bays(-FENCE_V, 2.75, rep_map_palisade)

    rep_south = m.createIfcShapeRepresentation(builder.body_context, "Body", "MappedRepresentation", south_mapped_items)
    pdef_south = m.createIfcProductDefinitionShape(None, None, [rep_south])

    south_fence = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailing", name="Route_South_Palisade_Fence", predefined_type="USERDEFINED")
    south_fence.ObjectType = "SECURITY_FENCE"
    south_fence.Description = "Network Rail standard 1.8m high galvanized steel palisade boundary security fence per BS 1722-12 with 'W' profile triple-point security pales and RSJ posts along southern route boundary"
    south_fence.Representation = pdef_south
    south_fence.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=fencing_part, products=[south_fence])
    builder.assign_to_layer(pdef_south, "CV-CV-Boundary_Fence-P", "Civil Engineering - 1.8m Steel Palisade Boundary Security Fence - Proposed")
    builder.add_cad_metadata(south_fence, "CV-CV-Boundary_Fence-P", "CV", "CV", "Boundary_Fence", "P", "Pr_30_59_30_60", "Palisade Security Fences")

    # South Fence Carbon Indicators (Mass ~30.5 kg/m, A1-A3 factor 2.35 kg CO2e/kg)
    south_mass_kg = total_south_length * 30.5
    south_a1a3_kg = south_mass_kg * 2.35
    south_a4_kg = south_mass_kg * 0.030
    south_a5_kg = south_mass_kg * 0.020
    south_upfront_kg = south_a1a3_kg + south_a4_kg + south_a5_kg
    south_module_d_kg = -south_mass_kg * 1.05

    pset_south_env = ifcopenshell.api.run("pset.add_pset", m, product=south_fence, name="Pset_EnvironmentalImpactIndicators")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_south_env, properties={
        "Reference": "EPD-BS1722-Steel-Palisade-Galv",
        "LifeCyclePhase": "Cradletosite",
        "GlobalWarmingPotential": round(south_upfront_kg, 2),
        "ClimateChangePerUnit": round(south_upfront_kg, 2),
        "TotalPrimaryEnergyConsumptionPerUnit": round(south_mass_kg * 36.0, 2),
        "DepletionOfAbioticResourcesOzone": 0.015,
        "AcidificationPotential": round(south_mass_kg * 0.0088, 2),
        "EutrophicationPotential": round(south_mass_kg * 0.0012, 2),
        "PhotochemicalOzoneCreation": round(south_mass_kg * 0.0010, 2),
    })

    pset_south_carbon = ifcopenshell.api.run("pset.add_pset", m, product=south_fence, name="CarbonIndex_EmbodiedCarbon")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_south_carbon, properties={
        "CarbonMaterialId": "CI-MET-STEEL-SECTIONS",
        "CarbonMaterialName": "Galvanized Steel Palisade Fencing (BS 1722-12)",
        "MaterialDensity": 7850.0,
        "CalculatedQuantity": round(total_south_length, 2),
        "QuantityUnit": "m",
        "QuantitySource": "AuthorParameter",
        "CalculatedMassKg": round(south_mass_kg, 1),
        "EmbodiedCarbonFactor": 2.350,
        "A1_A3_ProductStage_kgCO2e": round(south_a1a3_kg, 2),
        "A4_Transport_kgCO2e": round(south_a4_kg, 2),
        "A5_Construction_kgCO2e": round(south_a5_kg, 2),
        "TotalUpfrontCarbon_kgCO2e": round(south_upfront_kg, 2),
        "RICSElementCategory": "3.2.1 Fences, Railings and Walls",
        "EC3OpenXpdUuid": "NONE",
        "MaterialSource": "CI_CANONICAL",
        "CalculationTimestamp": "2026-10-01T05:30:00Z",
        "ParentAssemblyId": "ROOT",
        "IsExcludedFromAssessment": False,
    })

    mat_south = ifcopenshell.api.run("material.add_material", m, name="Galvanized Steel Palisade Fencing")
    ifcopenshell.api.run("material.assign_material", m, products=[south_fence], material=mat_south)

    # ==============================================================================
    # 2. NORTH BOUNDARY: 1.8m Green PVC-Coated Steel Wire Mesh Fence (BS 1722-10)
    #    Instanced 3.0m bays with tubular posts, caps, tension wires, and mesh framing
    # ==============================================================================
    mesh_solids = []

    # A. Tubular Steel Post (60mm dia, 1.85m tall) at origin x=0
    prof_tubepost = m.createIfcCircleProfileDef("AREA", "Post60mm", None, 0.030)
    solid_tubepost = m.createIfcExtrudedAreaSolid(prof_tubepost, origin_placement, ext_z, 1.85)
    mesh_solids.append(solid_tubepost)

    # Post Cap (70mm dia, 20mm tall from z=1.85 to 1.87m)
    pos_pcap = m.createIfcAxis2Placement3D(m.createIfcCartesianPoint((0.0, 0.0, 1.85)), axis_z, dir_x)
    prof_pcap = m.createIfcCircleProfileDef("AREA", "PostCap70mm", None, 0.035)
    solid_pcap = m.createIfcExtrudedAreaSolid(prof_pcap, pos_pcap, ext_z, 0.020)
    mesh_solids.append(solid_pcap)

    # B. Top, Mid, & Bottom Tension Straining Wires (4mm dia) extruded 3.0m horizontally along global +X
    prof_wire = m.createIfcCircleProfileDef("AREA", "Wire4mm", None, 0.002)
    for wz in [0.15, 0.90, 1.75]:
        pos_w = m.createIfcAxis2Placement3D(m.createIfcCartesianPoint((0.0, 0.0, wz)), dir_x, dir_y)
        solid_w = m.createIfcExtrudedAreaSolid(prof_wire, pos_w, ext_z, 3.00)
        mesh_solids.append(solid_w)

    # C. Modular Welded Mesh Panel (3.0m wide in X, 15mm thick in Y, from z=0.05 to z=1.80m, height 1.75m)
    pos_mpanel = m.createIfcAxis2Placement3D(m.createIfcCartesianPoint((1.50, 0.0, 0.05)), axis_z, dir_x)
    prof_mpanel = m.createIfcRectangleProfileDef("AREA", "MeshPanel", None, 3.00, 0.015)
    solid_mpanel = m.createIfcExtrudedAreaSolid(prof_mpanel, pos_mpanel, ext_z, 1.75)
    mesh_solids.append(solid_mpanel)

    rep_mesh_bay = m.createIfcShapeRepresentation(builder.body_context, "Body", "SweptSolid", mesh_solids)
    ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_mesh_bay, styles=[mesh_style])
    rep_map_mesh = m.createIfcRepresentationMap(origin_placement, rep_mesh_bay)

    north_mapped_items, total_north_length = fence_bays(+FENCE_V, 3.0, rep_map_mesh)

    rep_north = m.createIfcShapeRepresentation(builder.body_context, "Body", "MappedRepresentation", north_mapped_items)
    pdef_north = m.createIfcProductDefinitionShape(None, None, [rep_north])

    north_fence = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailing", name="Route_North_Wire_Mesh_Fence", predefined_type="USERDEFINED")
    north_fence.ObjectType = "CHAINLINK_MESH_FENCE"
    north_fence.Description = "Network Rail standard 1.8m high green PVC-coated galvanized steel wire mesh boundary fence per BS 1722-10 with tubular steel posts and tension wires along northern route boundary"
    north_fence.Representation = pdef_north
    north_fence.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=fencing_part, products=[north_fence])
    builder.assign_to_layer(pdef_north, "CV-CV-Boundary_Fence-P", "Civil Engineering - 1.8m Green PVC Wire Mesh Boundary Fence - Proposed")
    builder.add_cad_metadata(north_fence, "CV-CV-Boundary_Fence-P", "CV", "CV", "Boundary_Fence", "P", "Pr_30_59_30_14", "Chain Link and Wire Mesh Fencing")

    # North Fence Carbon Indicators (Mass ~9.8 kg/m, A1-A3 factor 2.45 kg CO2e/kg)
    north_mass_kg = total_north_length * 9.8
    north_a1a3_kg = north_mass_kg * 2.45
    north_a4_kg = north_mass_kg * 0.030
    north_a5_kg = north_mass_kg * 0.020
    north_upfront_kg = north_a1a3_kg + north_a4_kg + north_a5_kg
    north_module_d_kg = -north_mass_kg * 0.95

    pset_north_env = ifcopenshell.api.run("pset.add_pset", m, product=north_fence, name="Pset_EnvironmentalImpactIndicators")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_north_env, properties={
        "Reference": "EPD-BS1722-Wire-Mesh-PVC-Coated",
        "LifeCyclePhase": "Cradletosite",
        "GlobalWarmingPotential": round(north_upfront_kg, 2),
        "ClimateChangePerUnit": round(north_upfront_kg, 2),
        "TotalPrimaryEnergyConsumptionPerUnit": round(north_mass_kg * 38.0, 2),
        "DepletionOfAbioticResourcesOzone": 0.005,
        "AcidificationPotential": round(north_mass_kg * 0.0092, 2),
        "EutrophicationPotential": round(north_mass_kg * 0.0013, 2),
        "PhotochemicalOzoneCreation": round(north_mass_kg * 0.0011, 2),
    })

    pset_north_carbon = ifcopenshell.api.run("pset.add_pset", m, product=north_fence, name="CarbonIndex_EmbodiedCarbon")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_north_carbon, properties={
        "CarbonMaterialId": "CI-MET-STEEL-REBAR",
        "CarbonMaterialName": "PVC Coated Steel Wire Mesh Fencing (BS 1722-10)",
        "MaterialDensity": 7850.0,
        "CalculatedQuantity": round(total_north_length, 2),
        "QuantityUnit": "m",
        "QuantitySource": "AuthorParameter",
        "CalculatedMassKg": round(north_mass_kg, 1),
        "EmbodiedCarbonFactor": 2.450,
        "A1_A3_ProductStage_kgCO2e": round(north_a1a3_kg, 2),
        "A4_Transport_kgCO2e": round(north_a4_kg, 2),
        "A5_Construction_kgCO2e": round(north_a5_kg, 2),
        "TotalUpfrontCarbon_kgCO2e": round(north_upfront_kg, 2),
        "RICSElementCategory": "3.2.1 Fences, Railings and Walls",
        "EC3OpenXpdUuid": "NONE",
        "MaterialSource": "CI_CANONICAL",
        "CalculationTimestamp": "2026-10-01T05:30:00Z",
        "ParentAssemblyId": "ROOT",
        "IsExcludedFromAssessment": False,
    })

    mat_north = ifcopenshell.api.run("material.add_material", m, name="Green PVC Coated Steel Wire Mesh")
    ifcopenshell.api.run("material.assign_material", m, products=[north_fence], material=mat_north)

    # ==============================================================================
    # 3. PEDESTRIAN LEVEL CROSSING (position projected onto the route alignment)
    # ==============================================================================
    cross_mx, cross_my, cross_z, cross_bearing = ROUTE.xyz(CROSSING_S)

    cx_tx = math.cos(cross_bearing)
    cx_ty = math.sin(cross_bearing)
    cx_nx = -math.sin(cross_bearing)
    cx_ny = math.cos(cross_bearing)

    # A. South Stile & Kissing Gate Assembly (at South boundary fence line, 7.50m from track centerline)
    stile_solids = build_stile_geometry(builder)
    pdef_stile, _ = builder.create_styled_shape(stile_solids)

    south_stile = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailing", name="Pedestrian_Crossing_South_Timber_Stile", predefined_type="USERDEFINED")
    south_stile.ObjectType = "PEDESTRIAN_STILE_GATE"
    south_stile.Description = "Network Rail standard treated timber pedestrian footpath crossing stile and kissing wicket gate assembly per BS 5709 with anti-slip rubber threshold on south boundary approach"
    south_stile.ObjectPlacement = builder.make_placement(
        cross_mx - (FENCE_V + 0.30) * cx_nx,
        cross_my - (FENCE_V + 0.30) * cx_ny,
        cross_z,
        rot_z=cross_bearing + math.pi
    )
    south_stile.Representation = pdef_stile
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=crossing_part, products=[south_stile])
    builder.assign_to_layer(pdef_stile, "CV-CV-Level_Crossing-P", "Civil Engineering - Pedestrian Footpath Stile & Crossing Gate - Proposed")
    builder.add_cad_metadata(south_stile, "CV-CV-Level_Crossing-P", "CV", "CV", "Level_Crossing", "P", "Pr_30_59_30_45", "Kissing Gates and Stiles")

    pset_sstile_env = ifcopenshell.api.run("pset.add_pset", m, product=south_stile, name="Pset_EnvironmentalImpactIndicators")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_sstile_env, properties={
        "Reference": "EPD-BS5709-FSC-Timber-Stile",
        "LifeCyclePhase": "Cradletosite",
        "GlobalWarmingPotential": 38.25,
        "ClimateChangePerUnit": 38.25,
        "TotalPrimaryEnergyConsumptionPerUnit": 580.0,
        "DepletionOfAbioticResourcesOzone": 0.0000012,
        "AcidificationPotential": 0.14,
        "EutrophicationPotential": 0.035,
        "PhotochemicalOzoneCreation": 0.022,
    })

    pset_sstile_carb = ifcopenshell.api.run("pset.add_pset", m, product=south_stile, name="CarbonIndex_EmbodiedCarbon")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_sstile_carb, properties={
        "CarbonMaterialId": "CI-TIMB-CLT-5PLY",
        "CarbonMaterialName": "Treated Softwood Timber Stile / Kissing Gate (BS 5709)",
        "MaterialDensity": 480.0,
        "CalculatedQuantity": 1.0,
        "QuantityUnit": "item",
        "QuantitySource": "AuthorParameter",
        "CalculatedMassKg": 85.0,
        "EmbodiedCarbonFactor": 0.450,
        "A1_A3_ProductStage_kgCO2e": 38.25,
        "A4_Transport_kgCO2e": 2.38,
        "A5_Construction_kgCO2e": 1.28,
        "TotalUpfrontCarbon_kgCO2e": 41.91,
        "RICSElementCategory": "3.2.1 Fences, Railings and Walls",
        "EC3OpenXpdUuid": "NONE",
        "MaterialSource": "CI_CANONICAL",
        "CalculationTimestamp": "2026-10-01T05:30:00Z",
        "ParentAssemblyId": "ROOT",
        "IsExcludedFromAssessment": False,
    })

    mat_timber = ifcopenshell.api.run("material.add_material", m, name="Treated Softwood Timber")
    ifcopenshell.api.run("material.assign_material", m, products=[south_stile], material=mat_timber)

    # B. North Stile & Kissing Gate Assembly (at North boundary fence line, 7.50m from track centerline)
    north_stile = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailing", name="Pedestrian_Crossing_North_Timber_Stile", predefined_type="USERDEFINED")
    north_stile.ObjectType = "PEDESTRIAN_STILE_GATE"
    north_stile.Description = "Network Rail standard treated timber pedestrian footpath crossing stile and kissing wicket gate assembly per BS 5709 with anti-slip rubber threshold on north boundary approach"
    north_stile.ObjectPlacement = builder.make_placement(
        cross_mx + (FENCE_V + 0.30) * cx_nx,
        cross_my + (FENCE_V + 0.30) * cx_ny,
        cross_z,
        rot_z=cross_bearing
    )
    north_stile.Representation = pdef_stile
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=crossing_part, products=[north_stile])
    builder.assign_to_layer(pdef_stile, "CV-CV-Level_Crossing-P", "Civil Engineering - Pedestrian Footpath Stile & Crossing Gate - Proposed")
    builder.add_cad_metadata(north_stile, "CV-CV-Level_Crossing-P", "CV", "CV", "Level_Crossing", "P", "Pr_30_59_30_45", "Kissing Gates and Stiles")

    pset_nstile_env = ifcopenshell.api.run("pset.add_pset", m, product=north_stile, name="Pset_EnvironmentalImpactIndicators")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_nstile_env, properties={
        "Reference": "EPD-BS5709-FSC-Timber-Stile",
        "LifeCyclePhase": "Cradletosite",
        "GlobalWarmingPotential": 38.25,
        "ClimateChangePerUnit": 38.25,
        "TotalPrimaryEnergyConsumptionPerUnit": 580.0,
        "DepletionOfAbioticResourcesOzone": 0.0000012,
        "AcidificationPotential": 0.14,
        "EutrophicationPotential": 0.035,
        "PhotochemicalOzoneCreation": 0.022,
    })

    pset_nstile_carb = ifcopenshell.api.run("pset.add_pset", m, product=north_stile, name="CarbonIndex_EmbodiedCarbon")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_nstile_carb, properties={
        "CarbonMaterialId": "CI-TIMB-CLT-5PLY",
        "CarbonMaterialName": "Treated Softwood Timber Stile / Kissing Gate (BS 5709)",
        "MaterialDensity": 480.0,
        "CalculatedQuantity": 1.0,
        "QuantityUnit": "item",
        "QuantitySource": "AuthorParameter",
        "CalculatedMassKg": 85.0,
        "EmbodiedCarbonFactor": 0.450,
        "A1_A3_ProductStage_kgCO2e": 38.25,
        "A4_Transport_kgCO2e": 2.38,
        "A5_Construction_kgCO2e": 1.28,
        "TotalUpfrontCarbon_kgCO2e": 41.91,
        "RICSElementCategory": "3.2.1 Fences, Railings and Walls",
        "EC3OpenXpdUuid": "NONE",
        "MaterialSource": "CI_CANONICAL",
        "CalculationTimestamp": "2026-10-01T05:30:00Z",
        "ParentAssemblyId": "ROOT",
        "IsExcludedFromAssessment": False,
    })

    ifcopenshell.api.run("material.assign_material", m, products=[north_stile], material=mat_timber)

    # C. Pedestrian Track Crossing Surface (Strail Recycled Rubber Deck Panels spanning 15.0m across both tracks)
    crossing_deck_solid = builder.make_box_solid(2.40, 2.0 * FENCE_V, 0.16, 0.0, 0.0, -0.16)
    pdef_deck, rep_deck = builder.create_styled_shape([(crossing_deck_solid, rubber_style)])

    cross_deck = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSlab", name="Pedestrian_Crossing_Rubber_Deck", predefined_type="USERDEFINED")
    cross_deck.ObjectType = "LEVEL_CROSSING_SURFACE"
    cross_deck.Description = "Strail modular heavy-duty vulcanised recycled rubber pedestrian level crossing deck panels with diamond anti-slip surface and flangeway rail grooves across Up and Down main lines"
    cross_deck.ObjectPlacement = builder.make_placement(cross_mx, cross_my, cross_z, rot_z=cross_bearing)
    cross_deck.Representation = pdef_deck
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=crossing_part, products=[cross_deck])
    builder.assign_to_layer(pdef_deck, "CV-CV-Level_Crossing-P", "Civil Engineering - Modular Rubber Level Crossing Surface - Proposed")
    builder.add_cad_metadata(cross_deck, "CV-CV-Level_Crossing-P", "CV", "CV", "Level_Crossing", "P", "Pr_20_85_64_45", "Level Crossing Panels and Surfaces")

    deck_mass_kg = 2.40 * 15.00 * 0.16 * 1150.0  # ~662.4 kg
    deck_upfront_kg = deck_mass_kg * 1.850

    pset_deck_env = ifcopenshell.api.run("pset.add_pset", m, product=cross_deck, name="Pset_EnvironmentalImpactIndicators")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_deck_env, properties={
        "Reference": "EPD-Strail-Vulcanised-Rubber-Crossing",
        "LifeCyclePhase": "Cradletosite",
        "GlobalWarmingPotential": round(deck_upfront_kg, 2),
        "ClimateChangePerUnit": round(deck_upfront_kg, 2),
        "TotalPrimaryEnergyConsumptionPerUnit": round(deck_mass_kg * 29.5, 2),
        "DepletionOfAbioticResourcesOzone": 0.000045,
        "AcidificationPotential": round(deck_mass_kg * 0.008, 2),
        "EutrophicationPotential": round(deck_mass_kg * 0.0012, 2),
        "PhotochemicalOzoneCreation": round(deck_mass_kg * 0.0009, 2),
    })

    pset_deck_carb = ifcopenshell.api.run("pset.add_pset", m, product=cross_deck, name="CarbonIndex_EmbodiedCarbon")
    ifcopenshell.api.run("pset.edit_pset", m, pset=pset_deck_carb, properties={
        "CarbonMaterialId": "CI-POLY-RUBBER",
        "CarbonMaterialName": "Strail Heavy Duty Vulcanised Recycled Rubber Crossing Panels",
        "MaterialDensity": 1150.0,
        "CalculatedQuantity": 5.76,
        "QuantityUnit": "m3",
        "QuantitySource": "AuthorParameter",
        "CalculatedMassKg": round(deck_mass_kg, 1),
        "EmbodiedCarbonFactor": 1.850,
        "A1_A3_ProductStage_kgCO2e": round(deck_mass_kg * 1.850, 2),
        "A4_Transport_kgCO2e": round(deck_mass_kg * 0.030, 2),
        "A5_Construction_kgCO2e": round(deck_mass_kg * 0.020, 2),
        "TotalUpfrontCarbon_kgCO2e": round(deck_upfront_kg, 2),
        "RICSElementCategory": "1.2.2 Pedestrian Crossings",
        "EC3OpenXpdUuid": "NONE",
        "MaterialSource": "CI_CANONICAL",
        "CalculationTimestamp": "2026-10-01T05:30:00Z",
        "ParentAssemblyId": "ROOT",
        "IsExcludedFromAssessment": False,
    })

    mat_rubber = ifcopenshell.api.run("material.add_material", m, name="Recycled Vulcanised Rubber (Strail)")
    ifcopenshell.api.run("material.assign_material", m, products=[cross_deck], material=mat_rubber)

    # D. Pedestrian Crossing Warning Signs (3-Tier Stacked: Blue Info, White STOP LOOK LISTEN, White Directional)
    sign_blue_style = builder.get_or_create_style("SignFaceBlue", (0.08, 0.25, 0.60))
    sign_white_style = builder.get_or_create_style("SignFaceWhite", (0.95, 0.95, 0.96))
    sign_border_style = builder.get_or_create_style("SignBorderDark", (0.15, 0.15, 0.18))

    def build_warning_sign_geometry():
        styled = []
        # 1. Galvanized Tubular Post (76mm dia x 2.40m) & Weather Cap
        s_post = builder.make_cylinder_solid(0.038, 2.38, 0.0, 0.0, 0.0)
        s_cap = builder.make_cylinder_solid(0.042, 0.020, 0.0, 0.0, 2.38)
        styled.append((s_post, sign_post_style))
        styled.append((s_cap, sign_post_style))

        # 2. Mounting Clips behind plates
        clip_top = builder.make_box_solid(0.08, 0.02, 0.04, 0.0, 0.035, 2.10)
        clip_mid = builder.make_box_solid(0.08, 0.02, 0.04, 0.0, 0.035, 1.65)
        clip_bot = builder.make_box_solid(0.08, 0.02, 0.04, 0.0, 0.035, 1.15)
        styled.append((clip_top, sign_post_style))
        styled.append((clip_mid, sign_post_style))
        styled.append((clip_bot, sign_post_style))

        # 3. Top Signplate: Blue Network Rail Pedestrian Crossing Header (0.48m x 0.32m at z=1.95m)
        plate_top_back = builder.make_box_solid(0.48, 0.008, 0.32, 0.0, 0.045, 1.95)
        plate_top_face = builder.make_box_solid(0.44, 0.006, 0.28, 0.0, 0.050, 1.97)
        styled.append((plate_top_back, sign_border_style))
        styled.append((plate_top_face, sign_blue_style))

        # 4. Middle Signplate: White 'STOP LOOK LISTEN / Directions for Crossing' (0.52m x 0.44m at z=1.45m)
        plate_mid_back = builder.make_box_solid(0.52, 0.008, 0.44, 0.0, 0.045, 1.45)
        plate_mid_face = builder.make_box_solid(0.48, 0.006, 0.40, 0.0, 0.050, 1.47)
        styled.append((plate_mid_back, sign_border_style))
        styled.append((plate_mid_face, sign_white_style))

        # 5. Bottom Signplate: White Directional Warning / 'Dogs on Leads' (0.48m x 0.36m at z=1.00m)
        plate_bot_back = builder.make_box_solid(0.48, 0.008, 0.36, 0.0, 0.045, 1.00)
        plate_bot_face = builder.make_box_solid(0.44, 0.006, 0.32, 0.0, 0.050, 1.02)
        styled.append((plate_bot_back, sign_border_style))
        styled.append((plate_bot_face, sign_white_style))

        return styled

    sign_solids = build_warning_sign_geometry()
    pdef_sign, _ = builder.create_styled_shape(sign_solids)

    # South Warning Sign (Faces OUTWARDS towards South oncoming pedestrians walking up to the railway)
    sign_south = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSign", name="Pedestrian_Crossing_South_Warning_Sign", predefined_type="WARNING")
    sign_south.ObjectType = "WARNING_SIGN"
    sign_south.Description = "Network Rail standard 3-tier lineside pedestrian crossing warning sign assembly (Blue Information Header, STOP LOOK LISTEN Directions, Caution Arrow) on 2.4m post per NR/L2/SIG/30018"
    sign_south.ObjectPlacement = builder.make_placement(
        cross_mx - (FENCE_V + 1.30) * cx_nx + 1.20 * cx_tx,
        cross_my - (FENCE_V + 1.30) * cx_ny + 1.20 * cx_ty,
        cross_z,
        rot_z=cross_bearing + math.pi
    )
    sign_south.Representation = pdef_sign
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=crossing_part, products=[sign_south])
    builder.assign_to_layer(pdef_sign, "TL-TL-Signage-P", "Telecoms / Wayfinding - Pedestrian Crossing Warning Signs - Proposed")
    builder.add_cad_metadata(sign_south, "TL-TL-Signage-P", "TL", "TL", "Signage", "P", "Pr_40_50_76_78", "Safety Warning Signs")

    # North Warning Sign (Faces OUTWARDS towards North oncoming pedestrians walking up to the railway)
    sign_north = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSign", name="Pedestrian_Crossing_North_Warning_Sign", predefined_type="WARNING")
    sign_north.ObjectType = "WARNING_SIGN"
    sign_north.Description = "Network Rail standard 3-tier lineside pedestrian crossing warning sign assembly (Blue Information Header, STOP LOOK LISTEN Directions, Caution Arrow) on 2.4m post per NR/L2/SIG/30018"
    sign_north.ObjectPlacement = builder.make_placement(
        cross_mx + (FENCE_V + 1.30) * cx_nx - 1.20 * cx_tx,
        cross_my + (FENCE_V + 1.30) * cx_ny - 1.20 * cx_ty,
        cross_z,
        rot_z=cross_bearing
    )
    sign_north.Representation = pdef_sign
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=crossing_part, products=[sign_north])
    builder.assign_to_layer(pdef_sign, "TL-TL-Signage-P", "Telecoms / Wayfinding - Pedestrian Crossing Warning Signs - Proposed")
    builder.add_cad_metadata(sign_north, "TL-TL-Signage-P", "TL", "TL", "Signage", "P", "Pr_40_50_76_78", "Safety Warning Signs")

    for sign in [sign_south, sign_north]:
        pset_s_env = ifcopenshell.api.run("pset.add_pset", m, product=sign, name="Pset_EnvironmentalImpactIndicators")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_s_env, properties={
            "Reference": "EPD-Signage-Post-Aluminum",
            "LifeCyclePhase": "Cradletosite",
            "GlobalWarmingPotential": 62.9,
            "ClimateChangePerUnit": 62.9,
            "TotalPrimaryEnergyConsumptionPerUnit": 980.0,
        })
        pset_s_carb = ifcopenshell.api.run("pset.add_pset", m, product=sign, name="CarbonIndex_EmbodiedCarbon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_s_carb, properties={
            "CarbonMaterialId": "CI-MET-STEEL-SECTIONS",
            "CarbonMaterialName": "Reflective Aluminum Signplate on Galvanized Steel Post",
            "MaterialDensity": 7850.0,
            "CalculatedQuantity": 1.0,
            "QuantityUnit": "item",
            "QuantitySource": "AuthorParameter",
            "CalculatedMassKg": 18.5,
            "EmbodiedCarbonFactor": 3.400,
            "A1_A3_ProductStage_kgCO2e": 58.20,
            "A4_Transport_kgCO2e": 2.80,
            "A5_Construction_kgCO2e": 1.90,
            "TotalUpfrontCarbon_kgCO2e": 62.90,
            "RICSElementCategory": "3.3.1 Road and Railway Signage",
            "EC3OpenXpdUuid": "NONE",
            "MaterialSource": "CI_CANONICAL",
            "CalculationTimestamp": "2026-10-01T05:30:00Z",
            "ParentAssemblyId": "ROOT",
            "IsExcludedFromAssessment": False,
        })

    filepath = os.path.join(OUTPUT_DIR, filename)
    builder.save(filepath)
    print(f"Total South Palisade Length: {total_south_length:.1f} m, Mass: {south_mass_kg/1000:.2f} tonnes, Upfront GWP: {south_upfront_kg/1000:.2f} tCO2e")
    print(f"Total North Wire Mesh Length: {total_north_length:.1f} m, Mass: {north_mass_kg/1000:.2f} tonnes, Upfront GWP: {north_upfront_kg/1000:.2f} tCO2e")
    total_fence_upfront_t = (south_upfront_kg + north_upfront_kg + 41.91*2 + 912.0 + 62.9*2) / 1000.0
    print(f"Total Route Fencing & Crossing Upfront Embodied Carbon: {total_fence_upfront_t:.2f} tonnes CO2e")


# ----------------------------------------------------------------------------------
# Main Execution Orchestration
# ----------------------------------------------------------------------------------
def generate_complete_dataset():
    print("================================================================================")
    print("Generating Complete High-Detail ISO 19650 IFC 4.3 Multi-Discipline Rail Dataset")
    print(f"Target Directory: {OUTPUT_DIR}")
    print(f"Origin Anchor: Dinsdale BNG (E: {DINSDALE_E}, N: {DINSDALE_N}, Z: {DINSDALE_Z})")
    c_g, s_g = math.cos(GRID_CONV_RAD), math.sin(GRID_CONV_RAD)
    for code in ("DIN", "ALW"):
        x, y, z, b = station_frame(code, 0.0, 0.0)
        e_bng = DINSDALE_E + c_g * x - s_g * y
        n_bng = DINSDALE_N + s_g * x + c_g * y
        print(f"Station {code}: s={AS.station_s(code):.1f} m, BNG E {e_bng:.1f} N {n_bng:.1f}, "
              f"rail level {z + DINSDALE_Z:.2f} m ODN (estimated), bearing {math.degrees(b):.2f} deg from true east")
    print("================================================================================")
    
    # 1. Track Mainline (Curved Route)
    build_track_model()
    
    # 2 & 5. Civil Platforms (High-Detail Copers, Tactiles, Palisade Fence)
    build_civil_platforms("DIN", "Dinsdale")
    build_civil_platforms("ALW", "Allens_West")
    
    # 3 & 6. Structural Footbridges (High-Detail Warren Truss per NR-GN-CIV-200-07)
    build_structural_footbridge("DIN", "Dinsdale", bridge_x=0.0)
    build_structural_footbridge("ALW", "Allens_West", bridge_x=0.0)
    
    # 4 & 7. Architectural Amenities (High-Detail Shelters, TVM, Benches, Cycle Shelter, Waste Bins)
    build_architectural_amenities("DIN", "Dinsdale")
    build_architectural_amenities("ALW", "Allens_West")
    
    # 8. Electrical Signalling & Telecoms
    build_signalling_telecoms()
    
    # 9. Electrical Power & Lighting
    build_electrical_lighting()
    
    # 10. Spatial / Geographical Master Coordination
    build_geographical_spatial()
    
    # 11. Route Boundary Fencing & Pedestrian Level Crossing (Civil Discipline)
    build_route_fencing_and_crossing()

    print("\n================================================================================")
    print("All 11 containers written. Check the ifcopenshell.validate lines above, then run qa_alignment_checks.py")
    print("================================================================================")


if __name__ == "__main__":
    generate_complete_dataset()