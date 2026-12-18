import unittest

import ifcopenshell

from rebar_curves import CurveError
from rebar_extrusion import circular_extrusion


class ExtrusionTests(unittest.TestCase):
    def setUp(self):
        self.model = ifcopenshell.file(schema="IFC4")

    def c(self, name, *args):
        return self.model.create_entity(name, *args)

    def extrusion(self, profile=None, position=None, direction=(0., 0., 2.)):
        if profile is None:
            profile = self.c("IfcCircleProfileDef", "AREA", None, None, 2.)
        return self.c("IfcExtrudedAreaSolid", profile, position,
                      self.c("IfcDirection", direction), 12.)

    def test_default_placements_and_negative_nonunit_direction(self):
        item = self.extrusion(direction=(0., 0., -5.))
        path, diameter = circular_extrusion(item)
        self.assertEqual(path, [[(0., 0., 0.), (0., 0., -12.)]])
        self.assertEqual(diameter, 4)

    def test_offset_profile_then_rotated_solid(self):
        circle_pos = self.c("IfcAxis2Placement2D",
                            self.c("IfcCartesianPoint", (5., 7.)),
                            self.c("IfcDirection", (0., 1.)))
        profile = self.c("IfcCircleProfileDef", "AREA", None, circle_pos, 2.)
        solid_pos = self.c("IfcAxis2Placement3D",
                           self.c("IfcCartesianPoint", (30., 0., 40.)),
                           self.c("IfcDirection", (1., 0., 0.)),
                           self.c("IfcDirection", (0., 1., 0.)))
        self.assertEqual(circular_extrusion(self.extrusion(profile, solid_pos)),
                         ([[(30., 5., 47.), (42., 5., 47.)]], 4.))

    def test_rejects_oblique(self):
        with self.assertRaisesRegex(CurveError, "oblique"):
            circular_extrusion(self.extrusion(direction=(1., 0., 1.)))

    def test_rejects_hollow_and_rectangular_profile(self):
        for profile in (self.c("IfcRectangleProfileDef", "AREA", None, None, 2., 2.),
                        self.c("IfcCircleHollowProfileDef", "AREA", None, None, 2., .2)):
            with self.subTest(profile=profile), self.assertRaisesRegex(CurveError, "solid circular"):
                circular_extrusion(self.extrusion(profile))


if __name__ == "__main__":
    unittest.main()
