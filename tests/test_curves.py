"""Numerical tests for supported curve geometries; all fixtures are invented."""
import math
import unittest

import ifcopenshell

from rebar_curves import CurveError, ambiguous_unit_trim, axis_length_mm, segments, swept_segments


class CurveTests(unittest.TestCase):
    def setUp(self):
        self.model = ifcopenshell.file(schema="IFC4")

    def c(self, name, *args):
        return self.model.create_entity(name, *args)

    def point(self, x, y, z=0.0):
        return self.c("IfcCartesianPoint", (float(x), float(y), float(z)))

    def polyline(self, *xyz):
        return self.c("IfcPolyline", tuple(self.point(*p) for p in xyz))

    def sweep(self, curve, a=None, b=None):
        return self.c("IfcSweptDiskSolid", curve, 2.0, None, a, b)

    def indexed(self, *runs):
        coords = ((0., 0., 0.), (1., 0., 0.), (2., 1., 0.), (3., 0., 0.))
        return self.c("IfcIndexedPolyCurve",
                      self.c("IfcCartesianPointList3D", coords),
                      tuple(self.c(kind, indices) for kind, indices in runs),
                      False)

    def circle(self):
        return self.c("IfcCircle",
                      self.c("IfcAxis2Placement3D", self.point(0, 0), None, None), 10.)

    def trim(self, basis, a, b, same=True):
        return self.c("IfcTrimmedCurve", basis, (a,), (b,), same, "UNSPECIFIED")

    def test_ifc2x3_polyline_explicit_limits(self):
        self.model = ifcopenshell.file(schema="IFC2X3")
        curve = self.polyline((0, 0), (10, 0), (10, 20))
        self.assertEqual(swept_segments(self.sweep(curve, 0., 2.)),
                         segments(curve))
        self.assertEqual(swept_segments(self.sweep(curve, 0.5, 1.5)),
                         [[(5., 0., 0.), (10., 0., 0.)], [(10., 0., 0.), (10., 10., 0.)]])
        with self.assertRaisesRegex(CurveError, "trim interval"):
            swept_segments(self.sweep(curve, 0., 2.1))

    def test_unit_trim_exporter_ambiguity(self):
        one = self.polyline((0, 0), (10, 0))
        bent = self.polyline((0, 0), (10, 0), (10, 20))
        self.assertFalse(ambiguous_unit_trim(self.sweep(one, 0., 1.)))
        self.assertTrue(ambiguous_unit_trim(self.sweep(bent, 0., 1.)))
        self.assertFalse(ambiguous_unit_trim(self.sweep(bent, 0., 2.)))
        self.assertFalse(ambiguous_unit_trim(self.sweep(bent)))
        self.assertEqual(swept_segments(self.sweep(bent, 0., 1.)), segments(one))

    def test_arc_length_respects_through_point_and_supports_major_arc(self):
        a, b = self.point(10, 0), self.point(0, 10)
        unit = segments(self.trim(self.circle(), a, b))
        major = segments(self.trim(self.circle(), a, b, False))
        self.assertAlmostEqual(axis_length_mm(unit), 5 * math.pi)
        self.assertAlmostEqual(axis_length_mm(major), 15 * math.pi)
        self.assertAlmostEqual(axis_length_mm(major + [[(0., 10., 0.), (3., 14., 0.)]]),
                               15 * math.pi + 5)

    def test_indexed_arc_keeps_control_point(self):
        curve = self.indexed(("IfcLineIndex", (1, 2)), ("IfcArcIndex", (2, 3, 4)))
        path = swept_segments(self.sweep(curve))
        self.assertEqual(path, [[(0., 0., 0.), (1., 0., 0.)],
                                [(1., 0., 0.), (2., 1., 0.), (3., 0., 0.)]])
        with self.assertRaisesRegex(CurveError, "unknown parameter"):
            swept_segments(self.sweep(curve, 0., 1.))

    def test_invalid_indices_and_discontinuity(self):
        for run, message in [(("IfcArcIndex", (3, 2, 4)), "do not join"),
                             (("IfcArcIndex", (2, 3, 5)), "invalid curve point index")]:
            with self.subTest(run=run), self.assertRaisesRegex(CurveError, message):
                segments(self.indexed(("IfcLineIndex", (1, 2)), run))
        with self.assertRaisesRegex(CurveError, "coincident"):
            segments(self.polyline((0, 0), (0, 0)))

    def test_composite_same_sense_reverses_child_polyline(self):
        first = self.c("IfcCompositeCurveSegment", "CONTINUOUS", True,
                       self.polyline((0, 0), (10, 0)))
        second = self.c("IfcCompositeCurveSegment", "DISCONTINUOUS", False,
                        self.polyline((10, 20), (10, 10), (10, 0)))
        curve = self.c("IfcCompositeCurve", (first, second), False)
        self.assertEqual(swept_segments(self.sweep(curve, 1.5, 2.5)),
                         [[(10., 5., 0.), (10., 10., 0.)], [(10., 10., 0.), (10., 15., 0.)]])

    def test_circle_cartesian_trim_major_cw_arc(self):
        curve = self.trim(self.circle(), self.point(10, 0), self.point(0, 10), False)
        arc, = segments(curve)
        self.assertAlmostEqual(arc[1][0], -2 ** 0.5 * 5)
        self.assertAlmostEqual(arc[1][1], -2 ** 0.5 * 5)
        with self.assertRaisesRegex(CurveError, "unknown parameter"):
            swept_segments(self.sweep(curve, 0., 1.))

    def test_circle_parameter_trim_and_part_sweep_with_degree_model(self):
        curve = self.trim(self.circle(), self.c("IfcParameterValue", 0.),
                          self.c("IfcParameterValue", 90.))
        with self.assertRaisesRegex(CurveError, "known IFC plane-angle unit"):
            segments(curve)
        arc, = swept_segments(self.sweep(curve, 0., 45.), math.pi / 180)
        self.assertAlmostEqual(arc[1][0], 10 * math.cos(math.pi / 8))
        self.assertAlmostEqual(arc[2][1], 10 * math.sin(math.pi / 4))

    def test_reject_unsupported_fillet(self):
        curve = self.polyline((0, 0), (10, 0), (10, 20))
        solid = self.c("IfcSweptDiskSolidPolygonal", curve, 2., None, None, None, 4.)
        with self.assertRaisesRegex(CurveError, "fillet"):
            swept_segments(solid)

    def test_ifc_line_parameterization(self):
        vector = self.c("IfcVector", self.c("IfcDirection", (1., 0., 0.)), 2.0)
        line = self.c("IfcLine", self.point(10, 5, 1), vector)
        self.assertEqual(swept_segments(self.sweep(line, -2., 3.)),
                         [[(6., 5., 1.), (16., 5., 1.)]])
        bounded = self.trim(line, self.point(16, 5, 1), self.point(10, 5, 1), False)
        self.assertEqual(segments(bounded), [[(16., 5., 1.), (10., 5., 1.)]])


if __name__ == "__main__":
    unittest.main()
