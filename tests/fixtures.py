"""Generate only invented test geometry; no real building/project data."""
import sys
from pathlib import Path

import ifcopenshell as ifc


class Fixture:
    def __init__(self, schema="IFC4", metres=False, units=True):
        self.model = ifc.file(schema=schema)
        self.e = self.model.create_entity
        self.seq = 0
        self.owner = None
        if schema == "IFC2X3":
            org = self.e("IfcOrganization", Name="Synthetic Test Organization")
            person = self.e("IfcPerson", FamilyName="Synthetic")
            editor = self.e("IfcPersonAndOrganization", person, org, None)
            app = self.e("IfcApplication", org, "1.0", "Fixture generator", "TEST")
            self.owner = self.e("IfcOwnerHistory", editor, app, None, "ADDED", None, None, None, 0)
        self.context = self.e("IfcGeometricRepresentationContext", None, "Model", 3, 1e-8,
                              self.axis(), None)
        measure_units = None
        if units:
            unit = self.e("IfcSIUnit", None, "LENGTHUNIT", None if metres else "MILLI", "METRE")
            measure_units = self.e("IfcUnitAssignment", [unit])
        self.project = self.e("IfcProject", GlobalId=self.guid(), Name="Synthetic fixture",
                              OwnerHistory=self.owner, RepresentationContexts=[self.context],
                              UnitsInContext=measure_units)

    def guid(self):
        self.seq += 1
        return ifc.guid.compress(f"{self.seq:032x}")

    def point(self, coordinates):
        return self.e("IfcCartesianPoint", tuple(map(float, coordinates)))

    def direction(self, coordinates):
        return self.e("IfcDirection", tuple(map(float, coordinates)))

    def axis(self, coordinates=(0, 0, 0), x=None):
        return self.e("IfcAxis2Placement3D", self.point(coordinates), None,
                      self.direction(x) if x else None)

    def line(self, a, b):
        return self.e("IfcPolyline", [self.point(a), self.point(b)])

    def indexed_bend(self):
        coords = self.e("IfcCartesianPointList3D", [
            (0., 0., 0.), (100., 0., 0.), (114.14213562373095, 5.85786437626905, 0.),
            (120., 20., 0.), (120., 100., 0.),
        ])
        return self.e("IfcIndexedPolyCurve", coords, [
            self.e("IfcLineIndex", [1, 2]), self.e("IfcArcIndex", [2, 3, 4]),
            self.e("IfcLineIndex", [4, 5]),
        ], False)

    def sweep(self, curve, nominal=16.0):
        measures = (0., 1.) if self.model.schema == "IFC2X3" else (None, None)
        return self.e("IfcSweptDiskSolid", curve, nominal / 2, None, *measures)

    def rep(self, items, identifier="Body", rep_type="AdvancedSweptSolid"):
        return self.e("IfcShapeRepresentation", self.context, identifier, rep_type, items)

    def bar(self, reps, name="ASTX", nominal=16., at=(0, 0, 0), x=None):
        place = self.e("IfcLocalPlacement", None, self.axis(at, x))
        shape = self.e("IfcProductDefinitionShape", None, None, reps)
        fields = {}
        if self.model.schema == "IFC2X3":
            fields.update(BarRole="MAIN", CrossSectionArea=3.141592653589793 * (nominal / 2) ** 2)
        return self.e("IfcReinforcingBar", GlobalId=self.guid(), OwnerHistory=self.owner,
                      Name=name, ObjectPlacement=place, Representation=shape,
                      NominalDiameter=nominal, **fields)

    def add_label(self, bar, label, pset="Pset_Synthetic", prop="BarMark"):
        member = self.e("IfcPropertySingleValue", prop, None, self.e("IfcLabel", label), None)
        props = self.e("IfcPropertySet", self.guid(), self.owner, pset, None, [member])
        self.e("IfcRelDefinesByProperties", self.guid(), self.owner, None, None, [bar], props)

    def write(self, path):
        self.model.header.file_name.name = "synthetic.ifc"
        self.model.header.file_name.time_stamp = "2000-01-01T00:00:00Z"
        self.model.header.file_name.author = ("Synthetic fixture",)
        self.model.header.file_name.organization = ("Synthetic fixture",)
        self.model.header.file_name.authorization = ""
        self.model.write(str(path))


def demo(path):
    f = Fixture()
    straight = f.line((0, 0, 0), (100, 0, 0))
    f.bar([f.rep([f.sweep(straight)]), f.rep([straight], "Axis", "Curve3D")])
    f.bar([f.rep([f.sweep(f.indexed_bend(), 20.)])], "ASBX", 20., at=(1000, 0, 0))
    source = f.e("IfcRepresentationMap", f.axis((10, 0, 0)), f.rep([f.sweep(straight)]))
    group = []
    for y in (0, 50, 100):
        target = f.e("IfcCartesianTransformationOperator3D", None, None, f.point((0, y, 0)),
                     1.0, None)
        group.append(f.e("IfcMappedItem", source, target))
    f.bar([f.rep(group, rep_type="MappedRepresentation")], "ASTX-group", at=(0, 500, 0))
    last = f.bar([f.rep([f.sweep(straight)])], "АСТХ‑поворот", at=(0, 0, 100), x=(0, 1, 0))
    f.add_label(last, "Ось №17")
    f.write(path)


if __name__ == "__main__":
    demo(Path(sys.argv[1]))
