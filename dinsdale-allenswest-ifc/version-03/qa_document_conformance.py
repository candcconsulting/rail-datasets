"""Compare generated IFC files against DALW-CCS-ALL-ZZ-DO-GS-0001.md (container register,
level / Uniclass matrix 5.2, entity matrix 3)."""
import glob, os, re, collections
import ifcopenshell
import ifcopenshell.util.element as ue

import sys
HERE = r"e:\Datasets\Rail\Dinsdale_AllensWest"
SRC = sys.argv[1] if len(sys.argv) > 1 else HERE
doc = open(os.path.join(HERE, "DALW-CCS-ALL-ZZ-DO-GS-0001.md"), encoding="utf-8").read()

# Container register
doc_files = set(re.findall(r"`(DALW-CCS-[A-Z]{3}-[0-9Z]{2}-M3-[A-Z]{2}-\d{4}\.ifc)`", doc))
gen_files = {os.path.basename(p) for p in glob.glob(os.path.join(SRC, "DALW-*.ifc"))}
print("Files in doc not generated:", sorted(doc_files - gen_files))
print("Files generated not in doc:", sorted(gen_files - doc_files))

# Level matrix 5.2: | `IfcX` | desc | `LEVEL` | ... | `Uniclass` | title |
rows = re.findall(r"^\| `(Ifc\w+)`[^|]*\| ([^|]+)\| `([^`]+)` \|.*?\| (?:`(\w+)`|—) \| ([^|]+)\|$", doc, re.M)
doc_levels = collections.defaultdict(set)
for cls, desc, lvl, uc, ut in rows:
    doc_levels[lvl].add((cls, uc, ut.strip()))
print(f"\nDoc level rows: {len(rows)}, distinct levels {len(doc_levels)}")

used = collections.defaultdict(set)   # level -> {(class, uniclass, file)}
for p in sorted(glob.glob(os.path.join(SRC, "DALW-*.ifc"))):
    m = ifcopenshell.open(p)
    fn = os.path.basename(p)
    for e in m.by_type("IfcObjectDefinition"):
        ps = ue.get_psets(e).get("Pset_NetworkRail_CADSymbology")
        if ps:
            used[ps.get("NR_CAD_Level")].add((e.is_a(), ps.get("Uniclass2015_Code"), fn[9:]))
    for la in m.by_type("IfcPresentationLayerAssignment"):
        used.setdefault(la.Name, set())

print("\n=== Levels used in IFC but NOT in document ===")
for lvl in sorted(set(used) - set(doc_levels)):
    print(" ", lvl, sorted({(c, u) for c, u, f in used[lvl]})[:4])
print("\n=== Levels in document but NOT used ===")
for lvl in sorted(set(doc_levels) - set(used)):
    print(" ", lvl, sorted(doc_levels[lvl]))
print("\n=== Class / Uniclass mismatches on shared levels ===")
for lvl in sorted(set(used) & set(doc_levels)):
    dc = {(c, u) for c, u, t in doc_levels[lvl]}
    for c, u, f in sorted(used[lvl]):
        c_inst = c[:-4] if c.endswith("Type") else c   # type objects carry the instance's level
        if (c_inst, u) not in dc and not (u is None and any(dcu == "" for _, dcu in dc)):
            print(f"  {lvl}: IFC has {c} {u} ({f}); doc has {sorted(dc)}")

