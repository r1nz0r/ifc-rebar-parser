"""Integration tests for IFC semantics beyond the command-line demo."""
import unittest

from fixtures import Fixture
from rebar_extract import extract, inspect_file


class ProfileTest(unittest.TestCase):
    def make_bar(self, f, name=None, nominal=None):
        axis = f.line((0, 0, 0), (100, 0, 0))
        return f.bar([f.rep([f.sweep(axis)])], name=name, nominal=nominal)

    def assign_type(self, f, bar, name, diameter):
        label = f.e("IfcPropertySingleValue", "AssemblyMark", None, f.e("IfcLabel", "Тип А"), None)
        pset = f.e("IfcPropertySet", f.guid(), None, "Pset_Test", None, [label])
        typ = f.e("IfcReinforcingBarType", GlobalId=f.guid(), Name=name, PredefinedType="MAIN",
                  NominalDiameter=diameter, HasPropertySets=[pset])
        f.e("IfcRelDefinesByType", f.guid(), None, None, None, [bar], typ)
        return typ

    def test_type_metadata_fallback_and_type_property_inventory(self):
        f = Fixture()
        bar = self.make_bar(f)
        self.assign_type(f, bar, "Type fallback", 16.)
        report = extract(f.model, "synthetic")
        result, = report["bars"]
        self.assertEqual(report["status"], "complete")
        self.assertEqual((result["name"], result["name_source"]), ("Type fallback", "type.Name"))
        self.assertEqual((result["nominal_diameter_mm"], result["diameter_source"]),
                         (16., "type.NominalDiameter"))
        self.assertIn("Pset_Test.AssemblyMark", inspect_file(f.model, list_properties=True)["property_names"])
        explicit = extract(f.model, "synthetic", name_prop=("Pset_Test", "AssemblyMark"))["bars"][0]
        self.assertEqual((explicit["name"], explicit["name_source"]),
                         ("Тип А", "type:Pset_Test.AssemblyMark"))

    def test_type_occurrence_diameter_conflict_preserves_both_sources(self):
        f = Fixture()
        bar = self.make_bar(f, "Occurrence name", 14.)
        self.assign_type(f, bar, "Type fallback", 16.)
        report = extract(f.model, "synthetic")
        result, = report["bars"]
        self.assertEqual(result["name"], "Occurrence name")
        self.assertIsNone(result["nominal_diameter_mm"])
        self.assertEqual(report["status"], "partial")
        self.assertIn("DIAMETER_CONFLICT", result["issues"])
        self.assertEqual(report["sources"][0]["diameter_candidates_mm"],
                         {"occurrence.NominalDiameter": 14., "type.NominalDiameter": 16.})

    def test_explicit_metre_pset_diameter_in_mm_project(self):
        f = Fixture()
        bar = self.make_bar(f, "With Pset unit")
        metre = f.e("IfcSIUnit", None, "LENGTHUNIT", None, "METRE")
        field = f.e("IfcPropertySingleValue", "D", None, f.e("IfcLengthMeasure", 0.016), metre)
        pset = f.e("IfcPropertySet", f.guid(), None, "Pset_Demo", None, [field])
        f.e("IfcRelDefinesByProperties", f.guid(), None, None, None, [bar], pset)
        report = extract(f.model, "synthetic", diameter_prop=("Pset_Demo", "D"))
        result, = report["bars"]
        self.assertEqual(report["status"], "complete")
        self.assertEqual((result["nominal_diameter_mm"], result["diameter_source"]),
                         (16., "occurrence:Pset_Demo.D"))
        self.assertEqual(result["axis"]["segments"][0]["b"], (100., 0., 0.))

    def test_nested_maps_compose_then_product_placement_applies(self):
        f = Fixture()
        solid = f.sweep(f.line((0, 0, 0), (10, 0, 0)))
        inner_source = f.e("IfcRepresentationMap", f.axis((1, 0, 0)), f.rep([solid]))
        inner_target = f.e("IfcCartesianTransformationOperator3D", None, None, f.point((10, 0, 0)),
                           1., None)
        inner = f.e("IfcMappedItem", inner_source, inner_target)
        outer_source = f.e("IfcRepresentationMap", f.axis((0, 2, 0)),
                           f.rep([inner], rep_type="MappedRepresentation"))
        outer_target = f.e("IfcCartesianTransformationOperator3D", f.direction((0, 1, 0)),
                           f.direction((-1, 0, 0)), f.point((10, 0, 0)), 1., None)
        outer = f.e("IfcMappedItem", outer_source, outer_target)
        f.bar([f.rep([outer], rep_type="MappedRepresentation")], at=(100, 0, 0))
        report = extract(f.model, "synthetic")
        self.assertEqual(report["status"], "complete")
        bar, = report["bars"]
        seg, = bar["axis"]["segments"]
        self.assertEqual((seg["a"], seg["b"]), ((108., 11., 0.), (108., 21., 0.)))

    def test_brep_fallback_only_for_explicit_axis(self):
        f = Fixture()
        vertices = [f.point(coordinates) for coordinates in
                    ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1))]
        faces = []
        for corners in ((0, 2, 1), (0, 3, 2), (0, 1, 3), (1, 2, 3)):
            loop = f.e("IfcPolyLoop", [vertices[index] for index in corners])
            bound = f.e("IfcFaceOuterBound", loop, True)
            faces.append(f.e("IfcFace", [bound]))
        brep = f.e("IfcFacetedBrep", f.e("IfcClosedShell", faces))
        body = f.rep([brep], rep_type="Brep")
        f.bar([body, f.rep([f.line((0, 0, 0), (100, 0, 0))], "Axis", "Curve3D")], "Exact axis")
        omitted = f.bar([body], "No axis")
        report = extract(f.model, "synthetic")
        self.assertEqual(report["status"], "partial")
        bar, = report["bars"]
        self.assertEqual(bar["name"], "Exact axis")
        self.assertEqual(bar["axis"]["segments"][0]["b"], (100., 0., 0.))
        group, = report["unresolved_groups"]
        self.assertEqual(group["source_step"], omitted.id())
        self.assertEqual(group["reason"], "AXIS_NOT_EXPORTED")


if __name__ == "__main__":
    unittest.main()
