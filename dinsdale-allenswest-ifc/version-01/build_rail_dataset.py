"""
build_rail_dataset.py
---------------------
High-Fidelity Automated Generator for the ISO 19650 IFC 4.3 Multi-Discipline Rail Dataset
Corridor: Dinsdale Station to Allens West Station (Tees Valley Line)

Conforms to:
- buildingSMART International Railway Room (IFC4X3_ADD2 / ISO 16739-1:2024)
- Network Rail NR-GN-CIV-100-02 (Station Design: Platforms, Copers, Tactile Paving)
- Network Rail Design Manual for Medium to Small Stations (Kit of Parts: Shelters, Furniture, TVM)
- Network Rail NR-GN-CIV-200-07 (Footbridges: Clearances, Parapets, Stairs)
- ISO 19650-2 Information Container Naming: [Project]-[Originator]-[Volume]-[Level]-[Type]-[Role]-[Number]
  Originator: CCS (C&C Solutions)
  Roles: TR (Track), CV (Civil), ST (Structural), AR (Architectural), ES (Electrical Signalling), EP (Electrical Power), GS (Geographical/Spatial)

Georeferencing & World Coordinate System (EPSG:27700 British National Grid / ODN):
- Unified Project Coordinate System (PCS) shared across ALL 10 discipline containers.
- Master PCS Origin: Dinsdale Station Center (BNG E 434583.0, N 513428.0, Elevation 45.0m AOD).
- Common Orientation: Grid North / East (+X = East, +Y = North).
- Dinsdale Local Track Heading: 8.48° (Grid Azimuth 81.52°, 0.1479 rad)
- Allens West Station Center: BNG E 441374.0, N 514544.0, Elevation 25.0m AOD (PCS: dx=+6791.0m, dy=+1116.0m, dz=-20.0m).
- Allens West Local Track Heading: 10.24° (Grid Azimuth 79.76°, 0.1788 rad)
- Explicit SI Units: LENGTHUNIT is strictly METRE (1:1 scaling), plus POWERUNIT (WATT), ILLUMINANCEUNIT (LUX), etc.
"""

import os
import sys
import math
import json
import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.georeference
import ifcopenshell.api.style
import ifcopenshell.api.pset
import ifcopenshell.validate
import ifcopenshell.guid

# Add components directory to sys.path to import presentation-grade parametric geometry builders
COMPONENTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "components")
if COMPONENTS_DIR not in sys.path:
    sys.path.append(COMPONENTS_DIR)

from generate_detailed_components import (
    build_shelter_geometry,
    build_footbridge_geometry,
    build_bench_geometry,
    build_tvm_geometry,
    build_cycle_shelter_geometry,
    build_waste_bin_geometry,
    build_stile_geometry
)

OUTPUT_DIR = r"e:\Datasets\Rail"

# Exact BNG Georeferencing Constants (Official Ordnance Survey OSTN15 / EPSG:27700)
# Calibrated for Cesium 3D Global Terrain (+8m at Dinsdale, +13m at Allens West)
DINSDALE_E = 434583.0
DINSDALE_N = 513428.0
DINSDALE_Z = 55.20 # Real-world survey elevation matching Cesium DEM / OS 3D Terrain (55.20m AOD)
DINSDALE_BEARING_RAD = math.radians(8.10) # 8.10° from East (0.1413 rad)

ALLENS_WEST_E = 441383.8
ALLENS_WEST_N = 514489.7
ALLENS_WEST_Z = 41.00 # Real-world survey elevation matching Cesium DEM / OS 3D Terrain (41.00m AOD)
ALLENS_WEST_BEARING_RAD = math.radians(8.93) # 8.93° from East (0.1559 rad)

CORRIDOR_DELTA_Z = DINSDALE_Z - ALLENS_WEST_Z # 14.20m smooth falling gradient (1 in 503 / 0.20%)


# Load exact curved track geometry points (generated with pyproj OSTN15)
with open(os.path.join(OUTPUT_DIR, "exact_track_centerlines.json"), encoding="utf-8") as f:
    TRACK_DATA = json.load(f)

LINE1_PTS = TRACK_DATA["line1"] # Up Line (Northern track, Up to Darlington)
LINE2_PTS = TRACK_DATA["line2"] # Down Line (Southern track, Down to Saltburn)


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

        # 3. 3D Geometric Contexts
        self.context = ifcopenshell.api.run("context.add_context", self.model, context_type="Model")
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
                "XAxisAbscissa": 1.0, # Grid East = +X
                "XAxisOrdinate": 0.0, # Grid North = +Y
                "Scale": 1.0,
            }
        )

        # 5. Master Spatial Hierarchy: IfcProject -> IfcSite (with RefLatitude, RefLongitude, RefElevation)
        self.site = ifcopenshell.api.run("root.create_entity", self.model, ifc_class="IfcSite", name="TeesValleyLine_Corridor_Site")
        self.site.Description = "Tees Valley Line Rail Corridor Georeferenced Site (OSGB36 / BNG EPSG:27700)"
        self.site.RefLatitude = (54, 30, 53, 928000)
        self.site.RefLongitude = (-1, 28, 1, 668000)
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
            print(f"Validation warnings/errors ({err_count}):", logger.statements[:5])
        else:
            print("Validation PASSED (0 errors, 100% schema compliant)")


def station_local_to_global_placement(builder, station_code, lx, ly, lz, local_rot_z=0.0):
    """
    Transforms station-local coordinates (lx along track, ly lateral to track, lz vertical)
    into the shared corridor Project Coordinate System (PCS) anchored at Dinsdale.
    Ensures 100% accurate alignment with the curved railway track and spatial corridor bounds.
    """
    if station_code == "DIN":
        cx = 0.0
        cy = 0.0
        cz = 0.0
        theta = DINSDALE_BEARING_RAD
    elif station_code == "ALW":
        cx = ALLENS_WEST_E - DINSDALE_E # +6791.0 m
        cy = ALLENS_WEST_N - DINSDALE_N # +1116.0 m
        cz = ALLENS_WEST_Z - DINSDALE_Z # -20.0 m
        theta = ALLENS_WEST_BEARING_RAD
    else:
        cx, cy, cz, theta = 0.0, 0.0, 0.0, 0.0
        
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    gx = cx + lx * cos_t - ly * sin_t
    gy = cy + lx * sin_t + ly * cos_t
    gz = cz + lz
    tot_rot = theta + local_rot_z
    return builder.make_placement(gx, gy, gz, rot_z=tot_rot)


# ----------------------------------------------------------------------------------
# 1. Track Discipline: DALW-CCS-RUT-00-M3-TR-0001.ifc (Real Curved Route)
# ----------------------------------------------------------------------------------
def build_track_model():
    filename = "DALW-CCS-RUT-00-M3-TR-0001.ifc"
    print(f"\n--- Generating Track Model: {filename} ---")
    builder = IfcRailBuilder("DALW_Track_Mainline")
    m = builder.model
    
    railway = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailway", name="TeesValleyLine")
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=builder.site, products=[railway])
    
    plain_track = m.createIfcRailwayPart(
        GlobalId=ifcopenshell.guid.new(),
        Name="Up_and_Down_Main_Lines",
        PredefinedType="PLAINTRACK",
        UsageType="LONGITUDINAL"
    )
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[plain_track])
    
    steel_style = builder.get_or_create_style("RailSteel", (0.55, 0.58, 0.62))
    sleeper_style = builder.get_or_create_style("ConcreteSleeper", (0.75, 0.73, 0.70))
    ballast_style = builder.get_or_create_style("BallastBed", (0.42, 0.40, 0.38))
    
    def generate_curved_rails(track_pts, rail_name_prefix, side_offset, desc):
        solids = []
        for i in range(len(track_pts) - 1):
            p0 = track_pts[i]
            p1 = track_pts[i+1]
            dx = p1[0] - p0[0]
            dy = p1[1] - p0[1]
            seg_len = math.hypot(dx, dy)
            if seg_len < 0.1:
                continue
            angle = math.atan2(dy, dx)
            nx = -math.sin(angle)
            ny = math.cos(angle)
            
            mx = (p0[0] + p1[0])/2.0 - DINSDALE_E + side_offset * nx
            my = (p0[1] + p1[1])/2.0 - DINSDALE_N + side_offset * ny
            
            progress = max(0.0, min(1.0, ((p0[0] + p1[0])/2.0 - DINSDALE_E) / (ALLENS_WEST_E - DINSDALE_E)))
            mz = -progress * CORRIDOR_DELTA_Z # 47.2m ODN down to 28.0m ODN
            
            pt = m.createIfcCartesianPoint((float(mx), float(my), float(mz)))
            axis = m.createIfcDirection((0.0, 0.0, 1.0))
            ref_dir = m.createIfcDirection((math.cos(angle), math.sin(angle), 0.0))
            pos = m.createIfcAxis2Placement3D(pt, axis, ref_dir)
            profile = m.createIfcRectangleProfileDef("AREA", None, None, float(seg_len), 0.07)
            solid = m.createIfcExtrudedAreaSolid(profile, pos, axis, 0.15)
            solids.append(solid)
            
        rep = m.createIfcShapeRepresentation(builder.body_context, "Body", "SweptSolid", solids)
        pdef = m.createIfcProductDefinitionShape(None, None, [rep])
        rail = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRail", name=rail_name_prefix, predefined_type="RAIL")
        rail.Description = desc
        rail.Representation = pdef
        rail.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep, styles=[steel_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=plain_track, products=[rail])
        builder.assign_to_layer(pdef, "TR-TR-Rail-P", "Track Discipline - Running Rails UIC 60 / 56E1 - Proposed")
        builder.add_cad_metadata(rail, "TR-TR-Rail-P", "TR", "TR", "Rail", "P", "Pr_20_85_71_71", "Rails")
        
        pset = ifcopenshell.api.run("pset.add_pset", m, product=rail, name="Pset_RailCommon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset, properties={
            "RailProfileType": "UIC 60 / 56E1",
            "NominalRailMass": 60.2,
            "SteelGrade": "R260",
            "TrackGauge": 1435,
        })
        return rail

    # Up Line (Line 1): Left and Right rails (±0.7175m from surveyed centerline)
    generate_curved_rails(LINE1_PTS, "Up_Line_Left_Rail", -0.7175, "Up Main Left Running Rail UIC 60")
    generate_curved_rails(LINE1_PTS, "Up_Line_Right_Rail", 0.7175, "Up Main Right Running Rail UIC 60")
    
    # Down Line (Line 2): Left and Right rails
    generate_curved_rails(LINE2_PTS, "Down_Line_Left_Rail", -0.7175, "Down Main Left Running Rail UIC 60")
    generate_curved_rails(LINE2_PTS, "Down_Line_Right_Rail", 0.7175, "Down Main Right Running Rail UIC 60")
    
    # Sleepers: standard G44 concrete monobloc sleepers
    sleeper_pdef, sleeper_rep = builder.create_box_geometry(0.28, 2.6, 0.20, 0.0, 0.0, -0.10)
    ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=sleeper_rep, styles=[sleeper_style])
    builder.assign_to_layer(sleeper_pdef, "TR-TR-Sleepers-P", "Track Discipline - Concrete Monobloc Sleepers G44 - Proposed")
    
    def generate_curved_sleepers(track_pts, track_name):
        for i in range(len(track_pts) - 1):
            p0 = track_pts[i]
            p1 = track_pts[i+1]
            dx = p1[0] - p0[0]
            dy = p1[1] - p0[1]
            seg_len = math.hypot(dx, dy)
            if seg_len < 0.1:
                continue
            angle = math.atan2(dy, dx)
            
            is_station_zone = (p0[0] < 434750 or p0[0] > 441200)
            step = 0.65 if is_station_zone else 25.0
            
            num_steps = max(1, int(seg_len / step))
            for s in range(num_steps):
                t = (s + 0.5) / num_steps
                sx = p0[0] + t * dx - DINSDALE_E
                sy = p0[1] + t * dy - DINSDALE_N
                progress = max(0.0, min(1.0, (p0[0] + t * dx - DINSDALE_E) / (ALLENS_WEST_E - DINSDALE_E)))
                sz = -progress * CORRIDOR_DELTA_Z - 0.15
                
                sleeper = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcTrackElement", name=f"Sleeper_{track_name}_{i}_{s}", predefined_type="SLEEPER")
                sleeper.ObjectPlacement = builder.make_placement(sx, sy, sz, rot_z=angle)
                sleeper.Representation = sleeper_pdef
                ifcopenshell.api.run("spatial.assign_container", m, relating_structure=plain_track, products=[sleeper])
                builder.add_cad_metadata(sleeper, "TR-TR-Sleepers-P", "TR", "TR", "Sleepers", "P", "Pr_20_85_71_79", "Railway Sleepers")

    generate_curved_sleepers(LINE1_PTS, "Up")
    generate_curved_sleepers(LINE2_PTS, "Dn")

    # Ballast Bed along the curve
    ballast_solids = []
    for i in range(len(LINE1_PTS) - 1):
        p0 = LINE1_PTS[i]
        p1 = LINE1_PTS[i+1]
        dx = p1[0] - p0[0]
        dy = p1[1] - p0[1]
        seg_len = math.hypot(dx, dy)
        if seg_len < 0.1:
            continue
        angle = math.atan2(dy, dx)
        mx = (p0[0] + p1[0])/2.0 - DINSDALE_E
        my = (p0[1] + p1[1])/2.0 - DINSDALE_N
        progress = max(0.0, min(1.0, ((p0[0] + p1[0])/2.0 - DINSDALE_E) / (ALLENS_WEST_E - DINSDALE_E)))
        mz = -progress * CORRIDOR_DELTA_Z - 0.35
        
        pt = m.createIfcCartesianPoint((float(mx), float(my), float(mz)))
        axis = m.createIfcDirection((0.0, 0.0, 1.0))
        ref_dir = m.createIfcDirection((math.cos(angle), math.sin(angle), 0.0))
        pos = m.createIfcAxis2Placement3D(pt, axis, ref_dir)
        profile = m.createIfcRectangleProfileDef("AREA", None, None, float(seg_len), 8.5)
        solid = m.createIfcExtrudedAreaSolid(profile, pos, axis, 0.30)
        ballast_solids.append(solid)
        
    b_rep = m.createIfcShapeRepresentation(builder.body_context, "Body", "SweptSolid", ballast_solids)
    b_pdef = m.createIfcProductDefinitionShape(None, None, [b_rep])
    ballast = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcCourse", name="Ballast_Bed_Mainline", predefined_type="USERDEFINED")
    ballast.ObjectType = "BALLAST_BED"
    ballast.Representation = b_pdef
    ballast.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
    ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=b_rep, styles=[ballast_style])
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=plain_track, products=[ballast])
    builder.assign_to_layer(b_pdef, "TR-TR-Ballast-P", "Track Discipline - Crushed Granite Ballast Bed Formation - Proposed")
    builder.add_cad_metadata(ballast, "TR-TR-Ballast-P", "TR", "TR", "Ballast", "P", "Pr_20_85_71_08", "Railway Ballast")

    filepath = os.path.join(OUTPUT_DIR, filename)
    builder.save(filepath)


# ----------------------------------------------------------------------------------
# 2 & 5. Civil Platforms (High-Detail BIM Geometry: Copers, Tactiles, Fence)
# ----------------------------------------------------------------------------------
def build_civil_platforms(station_code, station_name, plat_length=100.0):
    filename = f"DALW-CCS-{station_code}-01-M3-CV-0001.ifc"
    print(f"\n--- Generating High-Detail Civil Platforms Model: {filename} ---")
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
    
    # Network Rail Platform Standards (NR-GN-CIV-100-02):
    # Height: 915mm above top of rail, 730mm gauge face clearance.
    # In station-local coordinates (u=along track, v=lateral to track):
    # Platform 1 (South): Coping edge at v = -2.55m, deck extends towards -v (South)
    # Platform 2 (North): Coping edge at v = +2.55m, deck extends towards +v (North)
    platforms_def = [
        ("Platform_1", -2.55, math.pi, "Platform 1 (Down Line / Middlesbrough & Saltburn)"),
        ("Platform_2", 2.55, 0.0, "Platform 2 (Up Line / Darlington & Bishop Auckland)"),
    ]
    
    coper_style = builder.get_or_create_style("PrecastCopingStone", (0.88, 0.88, 0.86))
    tactile_style = builder.get_or_create_style("TactilePavingBuff", (0.95, 0.82, 0.35))
    tarmac_style = builder.get_or_create_style("PlatformTarmac", (0.28, 0.29, 0.31))
    subbase_style = builder.get_or_create_style("ReinforcedConcreteSubbase", (0.68, 0.70, 0.72))
    brick_style = builder.get_or_create_style("EngineeringBrick", (0.45, 0.28, 0.22))
    white_style = builder.get_or_create_style("SafetyWhiteLine", (0.95, 0.95, 0.95))
    yellow_style = builder.get_or_create_style("SafetyYellowLine", (0.98, 0.85, 0.10))
    fence_style = builder.get_or_create_style("PalisadeFenceSteel", (0.15, 0.28, 0.18))
    conc_style = builder.get_or_create_style("PlatformConcrete", (0.80, 0.80, 0.80))

    platforms_def = [
        ("Platform_1", -2.55, math.pi, "Platform 1 (Down Line / Middlesbrough & Saltburn)"),
        ("Platform_2", 2.55, 0.0, "Platform 2 (Up Line / Darlington & Bishop Auckland)"),
    ]

    for p_name, coper_edge_y, rot_z, desc in platforms_def:
        plat_part = m.createIfcFacilityPartCommon(
            GlobalId=ifcopenshell.guid.new(),
            Name=f"{station_code}_{p_name}",
            PredefinedType="SUPERSTRUCTURE",
            UsageType="LATERAL",
            ObjectType="PLATFORM"
        )
        ifcopenshell.api.run("aggregate.assign_object", m, relating_object=station_part, products=[plat_part])
        
        def get_plat_place():
            return station_local_to_global_placement(builder, station_code, 0.0, coper_edge_y, 0.0, local_rot_z=rot_z)
        
        plat_products = []
        
        # 1. Precast Cantilevered Coping Stones (914mm deep x 100mm thick) -> IfcSlab
        coper_solid = builder.make_box_solid(plat_length, 0.914, 0.10, 0.0, 0.457, 0.815)
        pdef_coper, _ = builder.create_styled_shape([(coper_solid, coper_style)])
        coper_ent = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSlab", name=f"{station_code}_{p_name}_Coping_Stones", predefined_type="USERDEFINED")
        coper_ent.ObjectType = "PLATFORM_COPER"
        coper_ent.Description = f"{desc} - 914mm precast concrete cantilever coping stones with diamond-etched slip-resistant surface per NR-GN-CIV-100-02"
        coper_ent.ObjectPlacement = get_plat_place()
        coper_ent.Representation = pdef_coper
        builder.assign_to_layer(pdef_coper, "CV-CV-Platform_Copers-P", "Civil Engineering - Precast Concrete Cantilever Copings - Proposed")
        builder.add_cad_metadata(coper_ent, "CV-CV-Platform_Copers-P", "CV", "CV", "Platform_Copers", "P", "Pr_20_85_64_65", "Platform Copings")
        pset_coper = ifcopenshell.api.run("pset.add_pset", m, product=coper_ent, name="Pset_SlabCommon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_coper, properties={
            "Reference": "Network Rail Standard Platform Coper",
            "Material": "Precast Concrete (Coper)",
            "CoperDepth": 0.914,
            "CoperThickness": 0.100,
            "NominalLength": float(plat_length),
        })
        mat_coper = ifcopenshell.api.run("material.add_material", m, name="Precast Concrete (Coper)")
        ifcopenshell.api.run("material.assign_material", m, products=[coper_ent], material=mat_coper)
        plat_products.append(coper_ent)

        # 2. Tactile Warning Surface (400mm buff blister strip) -> IfcCovering
        tactile_solid = builder.make_box_solid(plat_length, 0.400, 0.015, 0.0, 0.930, 0.915)
        pdef_tactile, _ = builder.create_styled_shape([(tactile_solid, tactile_style)])
        tactile_ent = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcCovering", name=f"{station_code}_{p_name}_Tactile_Paving", predefined_type="FLOORING")
        tactile_ent.ObjectType = "TACTILE_PAVING"
        tactile_ent.Description = f"{desc} - 400mm buff raised blister tactile hazard warning paving strip per DDA / PRM-TSI"
        tactile_ent.ObjectPlacement = get_plat_place()
        tactile_ent.Representation = pdef_tactile
        builder.assign_to_layer(pdef_tactile, "CV-CV-Tactile_Paving-P", "Civil Engineering - Blister Tactile Hazard Warning Paving - Proposed")
        builder.add_cad_metadata(tactile_ent, "CV-CV-Tactile_Paving-P", "CV", "CV", "Tactile_Paving", "P", "Pr_25_71_90_86", "Tactile Paving Units")
        pset_tactile = ifcopenshell.api.run("pset.add_pset", m, product=tactile_ent, name="Pset_CoveringCommon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_tactile, properties={
            "Reference": "Tactile Hazard Warning Paving",
            "Material": "Buff Tactile Paving (Blister)",
            "TotalThickness": 0.015,
        })
        mat_tactile = ifcopenshell.api.run("material.add_material", m, name="Buff Tactile Paving (Blister)")
        ifcopenshell.api.run("material.assign_material", m, products=[tactile_ent], material=mat_tactile)
        plat_products.append(tactile_ent)

        # 3. Safety White Platform Edge Line -> IfcCovering
        white_solid = builder.make_box_solid(plat_length, 0.100, 0.005, 0.0, 0.700, 0.915)
        pdef_white, _ = builder.create_styled_shape([(white_solid, white_style)])
        white_ent = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcCovering", name=f"{station_code}_{p_name}_Safety_White_Line", predefined_type="MEMBRANE")
        white_ent.ObjectType = "SAFETY_MARKING"
        white_ent.Description = "100mm retroreflective safety white platform edge line painted 700mm from platform edge"
        white_ent.ObjectPlacement = get_plat_place()
        white_ent.Representation = pdef_white
        builder.assign_to_layer(pdef_white, "CV-CV-Safety_Marking-P", "Civil Engineering - Platform Safety White Edge Line Marking - Proposed")
        builder.add_cad_metadata(white_ent, "CV-CV-Safety_Marking-P", "CV", "CV", "Safety_Marking", "P", "Pr_25_71_52_66", "Pavement Markings")
        pset_white = ifcopenshell.api.run("pset.add_pset", m, product=white_ent, name="Pset_CoveringCommon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_white, properties={
            "Reference": "Safety White Edge Marking",
            "Material": "Safety White Thermoplastic Marking",
        })
        mat_white = ifcopenshell.api.run("material.add_material", m, name="Safety White Thermoplastic Marking")
        ifcopenshell.api.run("material.assign_material", m, products=[white_ent], material=mat_white)
        plat_products.append(white_ent)

        # 4. Safety Yellow Caution Line -> IfcCovering
        yellow_solid = builder.make_box_solid(plat_length, 0.100, 0.005, 0.0, 1.200, 0.915)
        pdef_yellow, _ = builder.create_styled_shape([(yellow_solid, yellow_style)])
        yellow_ent = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcCovering", name=f"{station_code}_{p_name}_Safety_Yellow_Line", predefined_type="MEMBRANE")
        yellow_ent.ObjectType = "SAFETY_MARKING"
        yellow_ent.Description = "100mm safety warning yellow caution line painted 1200mm from platform edge"
        yellow_ent.ObjectPlacement = get_plat_place()
        yellow_ent.Representation = pdef_yellow
        builder.assign_to_layer(pdef_yellow, "CV-CV-Safety_Marking-P", "Civil Engineering - Platform Safety Yellow Caution Line Marking - Proposed")
        builder.add_cad_metadata(yellow_ent, "CV-CV-Safety_Marking-P", "CV", "CV", "Safety_Marking", "P", "Pr_25_71_52_66", "Pavement Markings")
        pset_yellow = ifcopenshell.api.run("pset.add_pset", m, product=yellow_ent, name="Pset_CoveringCommon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_yellow, properties={
            "Reference": "Safety Yellow Caution Marking",
            "Material": "Safety Yellow Thermoplastic Marking",
        })
        mat_yellow = ifcopenshell.api.run("material.add_material", m, name="Safety Yellow Thermoplastic Marking")
        ifcopenshell.api.run("material.assign_material", m, products=[yellow_ent], material=mat_yellow)
        plat_products.append(yellow_ent)

        # 5. Main Platform Pavement (5.086m wide Tarmacadam Surface) -> IfcSlab
        tarmac_solid = builder.make_box_solid(plat_length, 5.086, 0.10, 0.0, 3.457, 0.815)
        pdef_tarmac, _ = builder.create_styled_shape([(tarmac_solid, tarmac_style)])
        deck_ent = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSlab", name=f"{station_code}_{p_name}_Tarmac_Deck", predefined_type="FLOOR")
        deck_ent.ObjectType = "PLATFORM_DECK"
        deck_ent.Description = f"{desc} - 5.086m wide dense bitumen macadam wearing course laid to 1:40 crossfall away from track"
        deck_ent.ObjectPlacement = get_plat_place()
        deck_ent.Representation = pdef_tarmac
        builder.assign_to_layer(pdef_tarmac, "CV-CV-Platform_Deck-P", "Civil Engineering - Dense Bitumen Macadam Deck Wearing Surface - Proposed")
        builder.add_cad_metadata(deck_ent, "CV-CV-Platform_Deck-P", "CV", "CV", "Platform_Deck", "P", "Pr_25_71_52_05", "Bituminous Paving")
        pset_deck = ifcopenshell.api.run("pset.add_pset", m, product=deck_ent, name="Pset_SlabCommon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_deck, properties={
            "Reference": "Platform Bituminous Deck",
            "Material": "Tarmacadam Surface Course (AC 10 Close Surf)",
            "NominalLength": float(plat_length),
            "PlatformWidth": 6.000,
        })
        mat_tarmac = ifcopenshell.api.run("material.add_material", m, name="Tarmacadam Surface Course (AC 10 Close Surf)")
        ifcopenshell.api.run("material.assign_material", m, products=[deck_ent], material=mat_tarmac)
        plat_products.append(deck_ent)

        # 6. Structural Sub-base Slab (5.90m wide) -> IfcSlab
        subbase_solid = builder.make_box_solid(plat_length, 5.90, 0.40, 0.0, 3.000, 0.415)
        pdef_subbase, _ = builder.create_styled_shape([(subbase_solid, subbase_style)])
        subbase_ent = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSlab", name=f"{station_code}_{p_name}_Subbase_Slab", predefined_type="BASESLAB")
        subbase_ent.ObjectType = "STRUCTURAL_SUBBASE"
        subbase_ent.Description = "In-situ reinforced concrete sub-base slab C32/40 on compacted granular fill (5.90m width)"
        subbase_ent.ObjectPlacement = get_plat_place()
        subbase_ent.Representation = pdef_subbase
        builder.assign_to_layer(pdef_subbase, "CV-CV-Foundation-P", "Civil Engineering - Reinforced Concrete C32/40 Sub-Base Slab - Proposed")
        builder.add_cad_metadata(subbase_ent, "CV-CV-Foundation-P", "CV", "CV", "Foundation", "P", "Pr_20_85_64_80", "Platform Foundations")
        pset_subbase = ifcopenshell.api.run("pset.add_pset", m, product=subbase_ent, name="Pset_SlabCommon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_subbase, properties={
            "Reference": "Reinforced Concrete Sub-Base",
            "Material": "Reinforced Concrete C32/40",
            "Thickness": 0.40,
            "Width": 5.90,
        })
        mat_subbase = ifcopenshell.api.run("material.add_material", m, name="Reinforced Concrete C32/40")
        ifcopenshell.api.run("material.assign_material", m, products=[subbase_ent], material=mat_subbase)
        plat_products.append(subbase_ent)

        # 7. Engineering Brick Riser Wall beneath coping cantilever -> IfcWall
        riser_solids = []
        riser_wall = builder.make_box_solid(plat_length, 0.35, 0.815, 0.0, 0.225, 0.0)
        riser_solids.append((riser_wall, brick_style))
        num_piers = int(plat_length / 3.0)
        for i in range(num_piers):
            px = -plat_length/2.0 + (i + 0.5) * 3.0
            pier = builder.make_box_solid(0.45, 0.45, 0.815, px, 0.225, 0.0)
            riser_solids.append((pier, brick_style))
        pdef_riser, _ = builder.create_styled_shape(riser_solids)
        riser_ent = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcWall", name=f"{station_code}_{p_name}_Riser_Wall", predefined_type="SOLIDWALL")
        riser_ent.ObjectType = "RISER_WALL"
        riser_ent.Description = "Class A engineering brick riser wall with projecting structural piers every 3.0m"
        riser_ent.ObjectPlacement = get_plat_place()
        riser_ent.Representation = pdef_riser
        builder.assign_to_layer(pdef_riser, "CV-CV-Platform_Wall-P", "Civil Engineering - Class A Engineering Brickwork Riser Wall & Piers - Proposed")
        builder.add_cad_metadata(riser_ent, "CV-CV-Platform_Wall-P", "CV", "CV", "Platform_Wall", "P", "Pr_20_93_52_54", "Masonry Wall Units")
        pset_riser = ifcopenshell.api.run("pset.add_pset", m, product=riser_ent, name="Pset_WallCommon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_riser, properties={
            "Reference": "Class A Engineering Brickwork",
            "Material": "Class A Engineering Brickwork",
            "NominalHeight": 0.815,
            "NominalWidth": 0.35,
        })
        mat_brick = ifcopenshell.api.run("material.add_material", m, name="Class A Engineering Brickwork")
        ifcopenshell.api.run("material.assign_material", m, products=[riser_ent], material=mat_brick)
        plat_products.append(riser_ent)

        # 8. Rear Boundary Palisade Security Fence (along y = 6.00m) with 2.5m Passenger Gateway Portal -> IfcRailing
        fence_solids = []
        # West Run: from -plat_length/2.0 to u = 0.50m
        w_start = -plat_length / 2.0
        w_end = 0.50
        w_len = w_end - w_start
        w_center = (w_start + w_end) / 2.0
        fence_solids.append((builder.make_box_solid(w_len, 0.05, 0.05, w_center, 6.00, 2.65), fence_style))
        fence_solids.append((builder.make_box_solid(w_len, 0.05, 0.05, w_center, 6.00, 1.15), fence_style))
        fence_solids.append((builder.make_box_solid(w_len, 0.02, 1.70, w_center, 6.00, 1.00), fence_style))
        num_w_posts = max(1, int(w_len / 2.50))
        for i in range(num_w_posts + 1):
            px = w_start + min(i * 2.50, w_len)
            fence_solids.append((builder.make_box_solid(0.10, 0.10, 1.90, px, 6.00, 0.915), fence_style))

        # East Run: from u = 3.00m to +plat_length/2.0
        e_start = 3.00
        e_end = plat_length / 2.0
        e_len = e_end - e_start
        e_center = (e_start + e_end) / 2.0
        fence_solids.append((builder.make_box_solid(e_len, 0.05, 0.05, e_center, 6.00, 2.65), fence_style))
        fence_solids.append((builder.make_box_solid(e_len, 0.05, 0.05, e_center, 6.00, 1.15), fence_style))
        fence_solids.append((builder.make_box_solid(e_len, 0.02, 1.70, e_center, 6.00, 1.00), fence_style))
        num_e_posts = max(1, int(e_len / 2.50))
        for i in range(num_e_posts + 1):
            px = e_start + min(i * 2.50, e_len)
            fence_solids.append((builder.make_box_solid(0.10, 0.10, 1.90, px, 6.00, 0.915), fence_style))

        # 2.5m Pedestrian Gateway Portal Framing (Entrance between approach/car park and footbridge stairs)
        fence_solids.append((builder.make_box_solid(0.14, 0.14, 2.40, 0.50, 6.00, 0.915), fence_style))
        fence_solids.append((builder.make_box_solid(0.14, 0.14, 2.40, 3.00, 6.00, 0.915), fence_style))
        gate_header = builder.make_box_solid(2.64, 0.06, 0.15, 1.75, 6.00, 3.20)
        fence_solids.append((gate_header, fence_style))

        pdef_fence, _ = builder.create_styled_shape(fence_solids)
        fence_ent = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailing", name=f"{station_code}_{p_name}_Palisade_Fence", predefined_type="FENCE")
        fence_ent.ObjectType = "SECURITY_FENCE"
        fence_ent.Description = "1.8m galvanized and green PPC steel palisade boundary fence with 2.5m passenger entrance gateway portal per BS 1722-12"
        fence_ent.ObjectPlacement = get_plat_place()
        fence_ent.Representation = pdef_fence
        builder.assign_to_layer(pdef_fence, "CV-CV-Boundary_Fence-P", "Civil Engineering - 1.8m Palisade Security Boundary Fence & Gateway - Proposed")
        builder.add_cad_metadata(fence_ent, "CV-CV-Boundary_Fence-P", "CV", "CV", "Boundary_Fence", "P", "Pr_25_71_30_60", "Palisade Fencing")
        pset_fence = ifcopenshell.api.run("pset.add_pset", m, product=fence_ent, name="Pset_RailingCommon")
        ifcopenshell.api.run("pset.edit_pset", m, pset=pset_fence, properties={
            "Reference": "Network Rail Palisade Boundary Fence with Passenger Gateway",
            "Material": "Galvanized / PPC Green Steel",
            "Height": 1.80,
            "GatewayWidth": 2.50,
        })
        mat_fence = ifcopenshell.api.run("material.add_material", m, name="Galvanized PPC Green Steel")
        ifcopenshell.api.run("material.assign_material", m, products=[fence_ent], material=mat_fence)
        plat_products.append(fence_ent)

        # 9. DDA Access Ramps (West end & East end) widened to 6.00m -> IfcRamp
        for end_name, ramp_u in [("West", -plat_length/2.0 - 6.0), ("East", plat_length/2.0 + 6.0)]:
            ramp = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRamp", name=f"{station_code}_{p_name}_Access_Ramp_{end_name}", predefined_type="STRAIGHT_RUN_RAMP")
            ramp.ObjectType = "DDA_ACCESS_RAMP"
            ramp.Description = f"DDA compliant reinforced concrete platform end access ramp {end_name} (6.0m wide)"
            ramp_center_y = -5.55 if rot_z == math.pi else 5.55
            ramp.ObjectPlacement = station_local_to_global_placement(builder, station_code, ramp_u, ramp_center_y, 0.0)
            pdef_r, rep_r = builder.create_box_geometry(12.0, 6.00, 0.915 / 2.0, 0.0, 0.0, 0.915 / 4.0)
            ramp.Representation = pdef_r
            ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_r, styles=[conc_style])
            builder.assign_to_layer(pdef_r, "CV-CV-Access_Ramp-P", "Civil Engineering - 1:12 DDA Platform End Access Ramps - Proposed")
            builder.add_cad_metadata(ramp, "CV-CV-Access_Ramp-P", "CV", "CV", "Access_Ramp", "P", "Pr_20_85_64_70", "Platform Access Ramps")
            pset_ramp = ifcopenshell.api.run("pset.add_pset", m, product=ramp, name="Pset_RampCommon")
            ifcopenshell.api.run("pset.edit_pset", m, pset=pset_ramp, properties={
                "Reference": "DDA Platform Access Ramp",
                "Material": "Reinforced Concrete (Ramp)",
                "Slope": "1:12",
                "Width": 6.00,
            })
            mat_ramp = ifcopenshell.api.run("material.add_material", m, name="Reinforced Concrete (Ramp)")
            ifcopenshell.api.run("material.assign_material", m, products=[ramp], material=mat_ramp)
            plat_products.append(ramp)

        # Assign all platform products to platform spatial container in ONE batch call
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=plat_part, products=plat_products)

    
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
    
    # Station Platform Backline offsets (6.0m platform: coping at +-2.55m, palisade fence at +-8.55m):
    # Amenities are centered in the rear half of the platform (v = +-7.15m), clear of the yellow line at +-3.75m.
    p1_v = -7.15
    p2_v = 7.15
    p1_fence_v = -7.80
    p2_fence_v = 7.80

    # 1. High-Detail Passenger Waiting Shelters (Austin Mohawk Glazed Barrel-Vault Canopy)
    # Clear of footbridge trestle (u in [-3, 12]) and set well back from yellow line
    for s_name, sx, sy, rot_z, desc in [
        (f"{station_code}_P1_Waiting_Shelter", -18.0, p1_v, math.pi, "Platform 1 Modular Glazed Passenger Waiting Shelter"),
        (f"{station_code}_P2_Waiting_Shelter", 22.0, p2_v, 0.0, "Platform 2 Modular Glazed Passenger Waiting Shelter"),
    ]:
        shelter_solids = build_shelter_geometry(builder)
        shelter = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcBuildingElementProxy", name=s_name, predefined_type="USERDEFINED")
        shelter.ObjectType = "PASSENGER_SHELTER"
        shelter.Description = f"{desc} with 6 HSS columns, curved polycarbonate canopy, 10mm glass, manifestation, integrated teak bench and timetable case"
        shelter.ObjectPlacement = station_local_to_global_placement(builder, station_code, sx, sy, 0.915, local_rot_z=rot_z)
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
    tvm.ObjectType = "TICKET_VENDING_MACHINE"
    tvm.Description = "Network Rail standard self-service TVM kiosk with weather canopy, 19in daylight touchscreen, card reader, collection bowl and illuminated sign"
    tvm.ObjectPlacement = station_local_to_global_placement(builder, station_code, -34.0, p1_v - 0.35, 0.915, local_rot_z=math.pi)
    pdef_tvm, _ = builder.create_styled_shape(tvm_solids)
    tvm.Representation = pdef_tvm
    builder.assign_to_layer(pdef_tvm, "AR-EP-Ticket_Machine-P", "Architecture / E&P - Passenger Ticket Vending Machine Kiosks - Proposed")
    builder.add_cad_metadata(tvm, "AR-EP-Ticket_Machine-P", "AR", "EP", "Ticket_Machine", "P", "Pr_40_70_86_87", "Ticket Vending Machines")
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
    for b_name, bx, by, rot_z in [
        (f"{station_code}_Bench_P1_West", -8.0, p1_fence_v, 0.0),
        (f"{station_code}_Bench_P1_East", 22.0, p1_fence_v, 0.0),
        (f"{station_code}_Bench_P1_FarEast", 38.0, p1_fence_v, 0.0),
        (f"{station_code}_Bench_P2_FarWest", -36.0, p2_fence_v, math.pi),
        (f"{station_code}_Bench_P2_West", -20.0, p2_fence_v, math.pi),
        (f"{station_code}_Bench_P2_East", 36.0, p2_fence_v, math.pi),
    ]:
        bench_solids = build_bench_geometry(builder)
        bench = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcFurnishingElement", name=b_name, predefined_type="USERDEFINED")
        bench.ObjectType = "BENCH"
        bench.Description = "Network Rail standard 3-seater ergonomic hardwood teak and powder coated dark blue steel platform bench (facing track against rear fence)"
        bench.ObjectPlacement = station_local_to_global_placement(builder, station_code, bx, by, 0.915, local_rot_z=rot_z)
        pdef_b, _ = builder.create_styled_shape(bench_solids)
        bench.Representation = pdef_b
        builder.assign_to_layer(pdef_b, "AR-AR-Station_Seating-P", "Architecture - Network Rail Standard Platform Benches - Proposed")
        builder.add_cad_metadata(bench, "AR-AR-Station_Seating-P", "AR", "AR", "Station_Seating", "P", "Pr_40_30_76_76", "Station Seating")
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=station_fac, products=[bench])

    # 4. High-Detail Sheffield Cycle Shelter (Curved Arch Portal Frame with 4 Toast Racks)
    cycle_solids = build_cycle_shelter_geometry(builder)
    cycle_shelter = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcBuildingElementProxy", name=f"{station_code}_Cycle_Shelter", predefined_type="USERDEFINED")
    cycle_shelter.ObjectType = "CYCLE_SHELTER"
    cycle_shelter.Description = "Modular curved arch galvanized steel cycle parking shelter with UV-resistant polycarbonate roof and 4 stainless steel Sheffield toast racks"
    cycle_shelter.ObjectPlacement = station_local_to_global_placement(builder, station_code, -44.0, p1_v, 0.915, local_rot_z=math.pi)
    pdef_cs, _ = builder.create_styled_shape(cycle_solids)
    cycle_shelter.Representation = pdef_cs
    builder.assign_to_layer(pdef_cs, "AR-AR-Cycle_Shelter-P", "Architecture - Sheffield Modular Curved Cycle Shelters & Stands - Proposed")
    builder.add_cad_metadata(cycle_shelter, "AR-AR-Cycle_Shelter-P", "AR", "AR", "Cycle_Shelter", "P", "Pr_40_50_07_18", "Cycle Shelters")
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=station_fac, products=[cycle_shelter])

    # 5. High-Detail Dual-Stream Station Recycling & Waste Bins
    for bin_name, bin_x, bin_y, rot_z in [
        (f"{station_code}_Bin_P1", -5.0, p1_fence_v + 0.20, 0.0),
        (f"{station_code}_Bin_P2", 5.0, p2_fence_v - 0.20, math.pi),
    ]:
        bin_solids = build_waste_bin_geometry(builder)
        st_bin = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcFurnishingElement", name=bin_name, predefined_type="USERDEFINED")
        st_bin.ObjectType = "WASTE_BIN"
        st_bin.Description = "Network Rail approved fire-resistant dual-stream stainless steel platform recycling and waste bin station"
        st_bin.ObjectPlacement = station_local_to_global_placement(builder, station_code, bin_x, bin_y, 0.915, local_rot_z=rot_z)
        pdef_bin, _ = builder.create_styled_shape(bin_solids)
        st_bin.Representation = pdef_bin
        builder.assign_to_layer(pdef_bin, "AR-AR-Waste_Bin-P", "Architecture - Dual-Stream Platform Recycling & Waste Bins - Proposed")
        builder.add_cad_metadata(st_bin, "AR-AR-Waste_Bin-P", "AR", "AR", "Waste_Bin", "P", "Pr_40_30_96_98", "Waste and Recycling Bins")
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
    
    # Mainline 3-Aspect LED Signals along corridor
    signals_data = [
        ("Signal_DIN_Up_Home", 434750.0 - DINSDALE_E, 513455.0 - DINSDALE_N, "3-Aspect LED Color Light Signal (Dinsdale Up)"),
        ("Signal_ALW_Dn_Dist", 441159.5 - DINSDALE_E, 514447.6 - DINSDALE_N, "3-Aspect LED Color Light Signal (Allens West Down Outer)"),
        ("Signal_ALW_Up_Xing", 441419.8 - DINSDALE_E, 514500.7 - DINSDALE_N, "3-Aspect LED Signal protecting Durham Lane Level Crossing"),
    ]

    
    for sig_id, sx, sy, desc in signals_data:
        prog = max(0.0, min(1.0, sx / (ALLENS_WEST_E - DINSDALE_E)))
        sz = -prog * CORRIDOR_DELTA_Z
        sig_mast = builder.make_cylinder_solid(0.12, 5.0, 0.0, 0.0, 2.5)
        sig_head = builder.make_box_solid(0.45, 0.40, 1.30, 0.0, 0.0, 4.8)
        pdef_sig, rep_sig = builder.create_composite_geometry([sig_mast, sig_head])
        
        sig = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSignal", name=sig_id, predefined_type="USERDEFINED")
        sig.ObjectType = "COLOUR_LIGHT_SIGNAL"
        sig.Description = desc
        sig.ObjectPlacement = builder.make_placement(sx, sy, sz)
        sig.Representation = pdef_sig
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_sig, styles=[signal_black_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[sig])
        builder.assign_to_layer(pdef_sig, "SG-SG-Signals-P", "Signalling - 3-Aspect LED Colour Light Signals & Masts - Proposed")
        builder.add_cad_metadata(sig, "SG-SG-Signals-P", "SG", "SG", "Signals", "P", "Pr_65_70_80_14", "Colour Light Signals")
        
        # AWS Permanent Inductor Magnet 180m on approach to signal
        aws = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcTrackElement", name=f"AWS_{sig_id}", predefined_type="USERDEFINED")
        aws.ObjectType = "AWS_MAGNET"
        aws.ObjectPlacement = builder.make_placement(sx - 180.0, sy - 1.5, sz)
        pdef_aws, rep_aws = builder.create_box_geometry(0.30, 0.60, 0.15, 0.0, 0.0, 0.075)
        aws.Representation = pdef_aws
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_aws, styles=[aws_yellow_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[aws])
        builder.assign_to_layer(pdef_aws, "SG-SG-AWS_Magnet-P", "Signalling - Automatic Warning System (AWS) Magnets - Proposed")
        builder.add_cad_metadata(aws, "SG-SG-AWS_Magnet-P", "SG", "SG", "AWS_Magnet", "P", "Pr_65_70_80_05", "Automatic Warning System Equipment")
        
        # Location Case (Lineside Equipment Cabinet)
        loc = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcDistributionElement", name=f"LocCase_{sig_id}", predefined_type="USERDEFINED")
        loc.ObjectType = "LOC_CASE"
        loc.ObjectPlacement = builder.make_placement(sx + 5.0, sy + 1.2, sz)
        pdef_loc, rep_loc = builder.create_box_geometry(0.80, 0.60, 1.40, 0.0, 0.0, 0.70)
        loc.Representation = pdef_loc
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_loc, styles=[loc_grey_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[loc])
        builder.assign_to_layer(pdef_loc, "SG-SG-Location_Case-P", "Signalling - Trackside Apparatus Location Cases & Plinths - Proposed")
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
        for p_num, py_center, py_rear, rot_z in [(1, -5.55, -7.60, math.pi), (2, 5.55, 7.60, 0.0)]:
            # Passenger Information Displays (CIS) suspended at platform center
            cis = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcAudioVisualAppliance", name=f"{st_code}_CIS_Platform_{p_num}", predefined_type="DISPLAY")
            cis.Description = f"Next Train Passenger Information LED Matrix Display P{p_num}"
            cis.ObjectPlacement = station_local_to_global_placement(builder, st_code, 0.0, py_center, 3.20, local_rot_z=rot_z)
            pdef_cis, rep_cis = builder.create_box_geometry(1.80, 0.20, 0.50, 0.0, 0.0, 0.25)
            cis.Representation = pdef_cis
            ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_cis, styles=[nr_blue_style])
            ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[cis])
            builder.assign_to_layer(pdef_cis, "TL-TL-CIS_Display-P", "Telecommunications - Customer Information Screens (CIS) - Proposed")
            builder.add_cad_metadata(cis, "TL-TL-CIS_Display-P", "TL", "TL", "CIS_Display", "P", "Pr_75_50_32_22", "Customer Information Screens")
            
            # Help Point at rear walk corridor
            help_pt = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcCommunicationsAppliance", name=f"{st_code}_HelpPoint_P{p_num}", predefined_type="USERDEFINED")
            help_pt.ObjectType = "EMERGENCY_HELP_POINT"
            help_pt.Description = "Network Rail DDA Passenger Help Point & Information Call Unit"
            help_pt.ObjectPlacement = station_local_to_global_placement(builder, st_code, -10.0, py_rear, 0.915, local_rot_z=rot_z)
            pdef_hp, rep_hp = builder.create_box_geometry(0.30, 0.25, 1.60, 0.0, 0.0, 0.80)
            help_pt.Representation = pdef_hp
            ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_hp, styles=[help_point_orange])
            ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[help_pt])
            builder.assign_to_layer(pdef_hp, "TL-TL-Help_Point-P", "Telecommunications - Passenger Help & Emergency Call Points - Proposed")
            builder.add_cad_metadata(help_pt, "TL-TL-Help_Point-P", "TL", "TL", "Help_Point", "P", "Pr_75_50_32_35", "Emergency Help Points")
            
            # Grounded Station Totem located on level platform concourse at u = -28.0m on concrete foundation plinth
            totem = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcBuildingElementProxy", name=f"{st_code}_Station_Totem_P{p_num}", predefined_type="USERDEFINED")
            totem.ObjectType = "SIGNAGE_TOTEM"
            totem.Description = "Double-sided illuminated Network Rail station identification totem seated on 600x400x150mm concrete plinth"
            totem.ObjectPlacement = station_local_to_global_placement(builder, st_code, -28.0, py_rear - (0.20 if rot_z == math.pi else -0.20), 0.915, local_rot_z=rot_z)
            totem.Representation = pdef_tot
            ifcopenshell.api.run("spatial.assign_container", m, relating_structure=sig_system, products=[totem])
            builder.assign_to_layer(pdef_tot, "TL-TL-Station_Totem-P", "Telecommunications / Wayfinding - Station Identification Totem Signs - Proposed")
            builder.add_cad_metadata(totem, "TL-TL-Station_Totem-P", "TL", "TL", "Station_Totem", "P", "Pr_40_70_78_82", "Station Identity Totems")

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
        (1, -6.80, 0.0, [-49.0, -24.0, -8.0, 18.0, 34.0, 48.0]),
        (2, 6.80, math.pi, [-48.0, -32.0, -8.0, 15.0, 32.0, 48.0]),
    ]
    for st_code in ["DIN", "ALW"]:
        for p_num, py, rot_z, coords in col_layouts:
            for i, col_u in enumerate(coords):
                col = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcLightFixture", name=f"{st_code}_Lighting_Col_P{p_num}_{i+1}", predefined_type="POINTSOURCE")
                col.ObjectType = "PLATFORM_LIGHTING_COLUMN"
                col.Description = "6m Flange-mounted galvanized steel tapered column with outreach bracket arm and Urbis Schreder Teceo 150W LED luminaire per BS EN 12464-2"
                col.ObjectPlacement = station_local_to_global_placement(builder, st_code, float(col_u), py, 0.915, local_rot_z=rot_z)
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
        fp = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcElectricDistributionBoard", name=f"{st_code}_Main_Feeder_Pillar", predefined_type="FEEDERSPREADER")
        fp.Description = "GRP weatherproof lineside feeder pillar 400V 3-Phase DNO supply intake"
        fp.ObjectPlacement = station_local_to_global_placement(builder, st_code, -48.0, -7.80, 0.915)
        pdef_fp, rep_fp = builder.create_box_geometry(1.10, 0.45, 1.40, 0.0, 0.0, 0.70)
        fp.Representation = pdef_fp
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_fp, styles=[fp_green_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=power_system, products=[fp])
        builder.assign_to_layer(pdef_fp, "EP-EP-Feeder_Pillar-P", "Electrification & Plant - 400V 3-Phase Low Voltage Distribution Feeder Pillars - Proposed")
        builder.add_cad_metadata(fp, "EP-EP-Feeder_Pillar-P", "EP", "EP", "Feeder_Pillar", "P", "Pr_60_70_23_30", "Distribution Feeder Pillars")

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
    
    corridor_solids = []
    for i in range(len(LINE1_PTS) - 1):
        p0 = LINE1_PTS[i]
        p1 = LINE1_PTS[i+1]
        dx = p1[0] - p0[0]
        dy = p1[1] - p0[1]
        seg_len = math.hypot(dx, dy)
        if seg_len < 0.1:
            continue
        angle = math.atan2(dy, dx)
        mx = (p0[0] + p1[0])/2.0 - DINSDALE_E
        my = (p0[1] + p1[1])/2.0 - DINSDALE_N
        progress = max(0.0, min(1.0, ((p0[0] + p1[0])/2.0 - DINSDALE_E) / (ALLENS_WEST_E - DINSDALE_E)))
        mz = -progress * CORRIDOR_DELTA_Z - 5.0
        
        pt = m.createIfcCartesianPoint((float(mx), float(my), float(mz)))
        axis = m.createIfcDirection((0.0, 0.0, 1.0))
        ref_dir = m.createIfcDirection((math.cos(angle), math.sin(angle), 0.0))
        pos = m.createIfcAxis2Placement3D(pt, axis, ref_dir)
        profile = m.createIfcRectangleProfileDef("AREA", None, None, float(seg_len), 24.0)
        solid = m.createIfcExtrudedAreaSolid(profile, pos, axis, 15.0)
        corridor_solids.append(solid)
        
    c_rep = m.createIfcShapeRepresentation(builder.body_context, "Body", "SweptSolid", corridor_solids)
    c_pdef = m.createIfcProductDefinitionShape(None, None, [c_rep])
    
    c_proxy = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcGeographicElement", name="Master_Corridor_Right_Of_Way", predefined_type="USERDEFINED")
    c_proxy.ObjectType = "CORRIDOR_RIGHT_OF_WAY"
    c_proxy.Representation = c_pdef
    c_proxy.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
    ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=c_rep, styles=[corridor_style])
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=corridor_site, products=[c_proxy])
    builder.assign_to_layer(c_pdef, "MD-MD-Corridor_Boundary-P", "Multi-Discipline - Master Rail Corridor Boundary Swept Envelope - Proposed")
    builder.add_cad_metadata(c_proxy, "MD-MD-Corridor_Boundary-P", "MD", "MD", "Corridor_Boundary", "P", "En_90_90_70_68", "Railway Corridor Rights of Way")
    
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
        st_proxy.ObjectPlacement = station_local_to_global_placement(builder, st_code, 0.0, 0.0, 0.0)
        pdef_st, rep_st = builder.create_box_geometry(140.0, 26.0, 12.0, 0.0, 0.0, 6.0)
        st_proxy.Representation = pdef_st
        ifcopenshell.api.run("style.assign_representation_styles", m, shape_representation=rep_st, styles=[station_style])
        ifcopenshell.api.run("spatial.assign_container", m, relating_structure=st_site, products=[st_proxy])
        builder.assign_to_layer(pdef_st, "MD-MD-Station_Precinct-P", "Multi-Discipline - Station Precinct Spatial Bounding Envelopes - Proposed")
        builder.add_cad_metadata(st_proxy, "MD-MD-Station_Precinct-P", "MD", "MD", "Station_Precinct", "P", "En_90_90_70_80", "Railway Station Precincts")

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
        Name="Pedestrian_Level_Crossing_Chainage_1379",
        PredefinedType="LINESIDE",
        UsageType="REGION"
    )
    ifcopenshell.api.run("aggregate.assign_object", m, relating_object=railway, products=[crossing_part])

    palisade_style = builder.get_or_create_style("PalisadeFenceSteelGalv", (0.72, 0.74, 0.76))
    mesh_style = builder.get_or_create_style("WireMeshPPCGreen", (0.12, 0.35, 0.18), transparency=0.25)
    rubber_style = builder.get_or_create_style("RubberCrossingPanel", (0.20, 0.20, 0.22))
    sign_style = builder.get_or_create_style("WarningSignFace", (0.95, 0.95, 0.95))
    sign_post_style = builder.get_or_create_style("SignPostGalv", (0.75, 0.75, 0.78))

    # Pedestrian Crossing Location (surveyed track centerline BNG: E 435901.0, N 513662.673)
    CROSSING_E = 435901.0
    CROSSING_N = 513662.673

    def split_track_segments_for_fence(pts, crossing_e, gap_half_width=1.5):
        segments = []
        x_min = crossing_e - gap_half_width
        x_max = crossing_e + gap_half_width
        for i in range(len(pts) - 1):
            p0 = pts[i]
            p1 = pts[i+1]
            x0, y0 = p0[0], p0[1]
            x1, y1 = p1[0], p1[1]
            seg_xmin = min(x0, x1)
            seg_xmax = max(x0, x1)
            if seg_xmax < x_min or seg_xmin > x_max:
                segments.append((p0, p1))
            elif seg_xmin >= x_min and seg_xmax <= x_max:
                continue
            else:
                dx = x1 - x0
                dy = y1 - y0
                if x0 < x_min:
                    t_in = (x_min - x0) / dx
                    p_in = (x_min, y0 + t_in * dy)
                    segments.append((p0, p_in))
                if x1 > x_max:
                    t_out = (x_max - x0) / dx
                    p_out = (x_max, y0 + t_out * dy)
                    segments.append((p_out, p1))
        return segments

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

    south_mapped_items = []
    total_south_length = 0.0

    south_segments = split_track_segments_for_fence(LINE2_PTS, CROSSING_E, 1.5)
    for p0, p1 in south_segments:
        dx = p1[0] - p0[0]
        dy = p1[1] - p0[1]
        seg_len = math.hypot(dx, dy)
        if seg_len < 0.1:
            continue
        angle = math.atan2(dy, dx)
        nx = -math.sin(angle)
        ny = math.cos(angle)

        smx = (p0[0] + p1[0]) / 2.0
        smy = (p0[1] + p1[1]) / 2.0
        if smx < DINSDALE_E + 65.0 or smx > ALLENS_WEST_E - 70.0:
            continue

        progress_0 = max(0.0, min(1.0, (p0[0] - DINSDALE_E) / (ALLENS_WEST_E - DINSDALE_E)))
        progress_1 = max(0.0, min(1.0, (p1[0] - DINSDALE_E) / (ALLENS_WEST_E - DINSDALE_E)))
        z0 = -progress_0 * CORRIDOR_DELTA_Z
        z1 = -progress_1 * CORRIDOR_DELTA_Z

        num_bays = max(1, int(round(seg_len / 2.75)))
        bay_step = seg_len / num_bays
        scale_factor = bay_step / 2.75

        u_dir = (math.cos(angle), math.sin(angle), 0.0)
        v_dir = (-math.sin(angle), math.cos(angle), 0.0)
        w_dir = (0.0, 0.0, 1.0)

        for nb in range(num_bays):
            frac = nb / num_bays
            bx = (p0[0] + frac * dx) - DINSDALE_E - 5.50 * nx
            by = (p0[1] + frac * dy) - DINSDALE_N - 5.50 * ny
            bz = z0 + frac * (z1 - z0)

            origin_pt = m.createIfcCartesianPoint((float(bx), float(by), float(bz)))
            axis1 = m.createIfcDirection(u_dir)
            axis2 = m.createIfcDirection(v_dir)
            axis3 = m.createIfcDirection(w_dir)
            trans = m.createIfcCartesianTransformationOperator3D(axis1, axis2, origin_pt, float(scale_factor), axis3)
            mapped_item = m.createIfcMappedItem(rep_map_palisade, trans)
            south_mapped_items.append(mapped_item)

        total_south_length += seg_len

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

    north_mapped_items = []
    total_north_length = 0.0

    north_segments = split_track_segments_for_fence(LINE1_PTS, CROSSING_E, 1.5)
    for p0, p1 in north_segments:
        dx = p1[0] - p0[0]
        dy = p1[1] - p0[1]
        seg_len = math.hypot(dx, dy)
        if seg_len < 0.1:
            continue
        angle = math.atan2(dy, dx)
        nx = -math.sin(angle)
        ny = math.cos(angle)

        smx = (p0[0] + p1[0]) / 2.0
        smy = (p0[1] + p1[1]) / 2.0
        if smx < DINSDALE_E + 65.0 or smx > ALLENS_WEST_E - 70.0:
            continue

        progress_0 = max(0.0, min(1.0, (p0[0] - DINSDALE_E) / (ALLENS_WEST_E - DINSDALE_E)))
        progress_1 = max(0.0, min(1.0, (p1[0] - DINSDALE_E) / (ALLENS_WEST_E - DINSDALE_E)))
        z0 = -progress_0 * CORRIDOR_DELTA_Z
        z1 = -progress_1 * CORRIDOR_DELTA_Z

        num_bays = max(1, int(round(seg_len / 3.0)))
        bay_step = seg_len / num_bays
        scale_factor = bay_step / 3.0

        u_dir = (math.cos(angle), math.sin(angle), 0.0)
        v_dir = (-math.sin(angle), math.cos(angle), 0.0)
        w_dir = (0.0, 0.0, 1.0)

        for nb in range(num_bays):
            frac = nb / num_bays
            bx = (p0[0] + frac * dx) - DINSDALE_E + 5.50 * nx
            by = (p0[1] + frac * dy) - DINSDALE_N + 5.50 * ny
            bz = z0 + frac * (z1 - z0)

            origin_pt = m.createIfcCartesianPoint((float(bx), float(by), float(bz)))
            axis1 = m.createIfcDirection(u_dir)
            axis2 = m.createIfcDirection(v_dir)
            axis3 = m.createIfcDirection(w_dir)
            trans = m.createIfcCartesianTransformationOperator3D(axis1, axis2, origin_pt, float(scale_factor), axis3)
            mapped_item = m.createIfcMappedItem(rep_map_mesh, trans)
            north_mapped_items.append(mapped_item)

        total_north_length += seg_len

    rep_north = m.createIfcShapeRepresentation(builder.body_context, "Body", "MappedRepresentation", north_mapped_items)
    pdef_north = m.createIfcProductDefinitionShape(None, None, [rep_north])

    north_fence = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcRailing", name="Route_North_Wire_Mesh_Fence", predefined_type="USERDEFINED")
    north_fence.ObjectType = "CHAINLINK_MESH_FENCE"
    north_fence.Description = "Network Rail standard 1.8m high green PVC-coated galvanized steel wire mesh boundary fence per BS 1722-10 with tubular steel posts and tension wires along northern route boundary"
    north_fence.Representation = pdef_north
    north_fence.ObjectPlacement = builder.make_placement(0.0, 0.0, 0.0)
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=fencing_part, products=[north_fence])
    builder.assign_to_layer(pdef_north, "CV-CV-Boundary_Fence-P", "Civil Engineering - 1.8m Green PVC Wire Mesh Boundary Fence - Proposed")
    builder.add_cad_metadata(north_fence, "CV-CV-Boundary_Fence-P", "CV", "CV", "Boundary_Fence", "P", "Pr_30_59_30_97", "Wire Mesh and Chain Link Fences")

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
    # 3. PEDESTRIAN LEVEL CROSSING (Chainage ~1379m, BNG E: 435901.0, N: 513662.673)
    # ==============================================================================
    cross_progress = (CROSSING_E - DINSDALE_E) / (ALLENS_WEST_E - DINSDALE_E)
    cross_z = -cross_progress * CORRIDOR_DELTA_Z
    cross_mx = CROSSING_E - DINSDALE_E  # 1318.000m
    cross_my = CROSSING_N - DINSDALE_N  # 234.673m
    cross_bearing = math.radians(3.645)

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
        cross_mx - 7.503 * cx_nx,
        cross_my - 7.503 * cx_ny,
        cross_z,
        rot_z=cross_bearing + math.pi
    )
    south_stile.Representation = pdef_stile
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=crossing_part, products=[south_stile])
    builder.assign_to_layer(pdef_stile, "CV-CV-Boundary_Fence-P", "Civil Engineering - Pedestrian Footpath Stile & Crossing Gate - Proposed")
    builder.add_cad_metadata(south_stile, "CV-CV-Boundary_Fence-P", "CV", "CV", "Boundary_Fence", "P", "Pr_30_59_33_80", "Stiles, Kissing Gates and Field Gates")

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
        cross_mx + 7.503 * cx_nx,
        cross_my + 7.503 * cx_ny,
        cross_z,
        rot_z=cross_bearing
    )
    north_stile.Representation = pdef_stile
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=crossing_part, products=[north_stile])
    builder.assign_to_layer(pdef_stile, "CV-CV-Boundary_Fence-P", "Civil Engineering - Pedestrian Footpath Stile & Crossing Gate - Proposed")
    builder.add_cad_metadata(north_stile, "CV-CV-Boundary_Fence-P", "CV", "CV", "Boundary_Fence", "P", "Pr_30_59_33_80", "Stiles, Kissing Gates and Field Gates")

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
    crossing_deck_solid = builder.make_box_solid(2.40, 15.00, 0.16, 0.0, 0.0, -0.08)
    pdef_deck, rep_deck = builder.create_styled_shape([(crossing_deck_solid, rubber_style)])

    cross_deck = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSlab", name="Pedestrian_Crossing_Rubber_Deck", predefined_type="USERDEFINED")
    cross_deck.ObjectType = "LEVEL_CROSSING_SURFACE"
    cross_deck.Description = "Strail modular heavy-duty vulcanised recycled rubber pedestrian level crossing deck panels with diamond anti-slip surface and flangeway rail grooves across Up and Down main lines"
    cross_deck.ObjectPlacement = builder.make_placement(cross_mx, cross_my, cross_z, rot_z=cross_bearing)
    cross_deck.Representation = pdef_deck
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=crossing_part, products=[cross_deck])
    builder.assign_to_layer(pdef_deck, "CV-CV-Level_Crossing-P", "Civil Engineering - Modular Rubber Level Crossing Surface - Proposed")
    builder.add_cad_metadata(cross_deck, "CV-CV-Level_Crossing-P", "CV", "CV", "Level_Crossing", "P", "Pr_20_85_47_45", "Level Crossing Surface Systems")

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
        cross_mx - 8.50 * cx_nx + 1.20 * cx_tx,
        cross_my - 8.50 * cx_ny + 1.20 * cx_ty,
        cross_z,
        rot_z=cross_bearing + math.pi
    )
    sign_south.Representation = pdef_sign
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=crossing_part, products=[sign_south])
    builder.assign_to_layer(pdef_sign, "CV-CV-Boundary_Fence-P", "Civil Engineering - Pedestrian Warning Signs - Proposed")
    builder.add_cad_metadata(sign_south, "CV-CV-Boundary_Fence-P", "CV", "CV", "Boundary_Fence", "P", "Pr_40_70_82_74", "Road and Railway Signage")

    # North Warning Sign (Faces OUTWARDS towards North oncoming pedestrians walking up to the railway)
    sign_north = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSign", name="Pedestrian_Crossing_North_Warning_Sign", predefined_type="WARNING")
    sign_north.ObjectType = "WARNING_SIGN"
    sign_north.Description = "Network Rail standard 3-tier lineside pedestrian crossing warning sign assembly (Blue Information Header, STOP LOOK LISTEN Directions, Caution Arrow) on 2.4m post per NR/L2/SIG/30018"
    sign_north.ObjectPlacement = builder.make_placement(
        cross_mx + 8.50 * cx_nx - 1.20 * cx_tx,
        cross_my + 8.50 * cx_ny - 1.20 * cx_ty,
        cross_z,
        rot_z=cross_bearing
    )
    sign_north.Representation = pdef_sign
    ifcopenshell.api.run("spatial.assign_container", m, relating_structure=crossing_part, products=[sign_north])
    builder.assign_to_layer(pdef_sign, "CV-CV-Boundary_Fence-P", "Civil Engineering - Pedestrian Warning Signs - Proposed")
    builder.add_cad_metadata(sign_north, "CV-CV-Boundary_Fence-P", "CV", "CV", "Boundary_Fence", "P", "Pr_40_70_82_74", "Road and Railway Signage")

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
    print(f"Allens West Anchor: BNG (E: {ALLENS_WEST_E}, N: {ALLENS_WEST_N}, Z: {ALLENS_WEST_Z})")
    print("================================================================================")
    
    # 1. Track Mainline (Curved Route)
    build_track_model()
    
    # 2 & 5. Civil Platforms (High-Detail Copers, Tactiles, Palisade Fence)
    build_civil_platforms("DIN", "Dinsdale", plat_length=100.0)
    build_civil_platforms("ALW", "Allens_West", plat_length=110.0)
    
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
    print("All 11 ISO 19650 IFC 4.3 Multi-Discipline Models Generated and Validated Successfully!")
    print("================================================================================")


if __name__ == "__main__":
    generate_complete_dataset()