import unittest

import ifcopenshell as ifc
import ifcopenshell.geom
import numpy as np

from rebar_transform import TransformError, apply, axis_matrix, mapped_matrix, product_matrix


class PlacementTest(unittest.TestCase):
    def setUp(self):
        self.model = ifc.file(schema="IFC4")
        self.create = self.model.create_entity

    def axis(self, point, x=None, z=None):
        def direction(values):
            return self.create("IfcDirection", values) if values else None
        return self.create("IfcAxis2Placement3D", self.pt(*point), direction(z), direction(x))

    def pt(self, *coords):
        return self.create("IfcCartesianPoint", tuple(map(float, coords)))

    def direction(self, *coords):
        return self.create("IfcDirection", tuple(map(float, coords)))

    def context(self, axis):
        return self.create("IfcGeometricRepresentationContext", None, "Model", 3, 1e-8, axis, None)

    def test_nested_local_and_nonidentity_context(self):
        # The WCS supplies the basis, not an additional transform of the
        # coordinates reported in that basis.
        context = self.context(self.axis((20, 30, 0), (0., 1., 0.)))
        parent = self.create("IfcLocalPlacement", None, self.axis((10, 0, 0), (0., 1., 0.)))
        child = self.create("IfcLocalPlacement", parent, self.axis((2, 0, 1)))
        bar = self.create("IfcReinforcingBar", ObjectPlacement=child)
        self.assertEqual(apply(product_matrix(bar, context), (3, 0, 0)), (10, 5, 1))

    def test_nonorthogonal_ref_is_projected(self):
        axis = self.axis((0, 0, 0), (0., 2., 3.))
        self.assertEqual(apply(axis_matrix(axis), (2, 0, 0)), (0, 2, 0))

    def test_invalid_axis_ref(self):
        with self.assertRaises(TransformError):
            axis_matrix(self.axis((0, 0, 0), (0., 0., 1.)))

    def create_mapped_bar(self, scale=1.0, mirror=False):
        context = self.context(self.axis((20, 30, 0), (0., 1., 0.)))
        # IFC and IfcOpenShell geometry outputs here are both metres.
        unit = self.create("IfcSIUnit", None, "LENGTHUNIT", None, "METRE")
        self.create("IfcProject", GlobalId=ifc.guid.new(), RepresentationContexts=[context],
                    UnitsInContext=self.create("IfcUnitAssignment", [unit]))
        line = self.create("IfcPolyline", [self.pt(0, 0, 0), self.pt(4, 0, 0)])
        solid = self.create("IfcSweptDiskSolid", line, 0.2, None, None, None)
        source_rep = self.create("IfcShapeRepresentation", context, "Body", "AdvancedSweptSolid", [solid])
        source = self.create("IfcRepresentationMap", self.axis((1, 2, 0), (0., 1., 0.)), source_rep)
        axis2 = self.direction(-1 if mirror else 1, 0, 0)
        target = self.create("IfcCartesianTransformationOperator3D", self.direction(0, -1, 0),
                             axis2, self.pt(10, 10, 0), scale, None)
        item = self.create("IfcMappedItem", source, target)
        body = self.create("IfcShapeRepresentation", context, "Body", "MappedRepresentation", [item])
        placement = self.create("IfcLocalPlacement", None, self.axis((3, 3, 0)))
        bar = self.create("IfcReinforcingBar", GlobalId=ifc.guid.new(), ObjectPlacement=placement,
                          Representation=self.create("IfcProductDefinitionShape", None, None, [body]),
                          NominalDiameter=0.4)
        return bar, context, item

    def test_nonidentity_mapping_matches_independent_native_kernel(self):
        # Schema discussion and intent: https://forums.buildingsmart.org/t/2965
        # Use the measured 0.8.5 OCCT convention (target @ origin), not its inverse.
        bar, context, item = self.create_mapped_bar()
        matrix = product_matrix(bar, context) @ mapped_matrix(item)
        self.assertEqual(apply(matrix, (0, 0, 0)), (15, 12, 0))
        self.assertEqual(apply(matrix, (4, 0, 0)), (19, 12, 0))

        settings = ifcopenshell.geom.settings()
        settings.set("use-world-coords", True)
        shape = ifcopenshell.geom.create_shape(settings, bar)
        vertices = np.asarray(shape.geometry.verts).reshape(-1, 3)
        low, high = vertices.min(axis=0), vertices.max(axis=0)
        np.testing.assert_allclose((low + high) / 2, apply(matrix, (2, 0, 0)), atol=0.001)
        np.testing.assert_allclose((low[0], high[0]), (15, 19), atol=1e-9)

    def test_nonrigid_maps_fail(self):
        for options in ({"scale": 2.0}, {"mirror": True}):
            with self.subTest(**options):
                _, _, item = self.create_mapped_bar(**options)
                with self.assertRaises(TransformError):
                    mapped_matrix(item)


if __name__ == "__main__":
    unittest.main()
