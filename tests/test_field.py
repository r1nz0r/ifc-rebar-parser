"""Analytic fixtures only: 1000-mm control strip, raw axis geometry, no IFC/GUI."""
import math
import unittest

from rebar_field import compute_field


def line(a, b):
    return {"kind": "line", "a": a, "b": b}


def bar(i, *segments, diameter=16, ctx=3):
    return dict(id=str(i), status="complete", issues=[], nominal_diameter_mm=diameter,
                frame_context=ctx, name="ASTX", axis=dict(kind="exact", segments=list(segments)))


def run(*bars, **kwargs):
    opts = dict(context=3, z_min=-1, z_max=1)
    opts.update(kwargs)
    doc = dict(format_version=1, bars=list(bars), frame={"name": "ifc_engineering", "unit": "mm"})
    return compute_field(doc, **opts)


class FieldTests(unittest.TestCase):
    ref = math.pi * 16**2 / 4 / 200 * 10

    def test_uniform_meter_and_reversed(self):
        bars = [bar(i, line([0, i*200+100, 0], [2000, i*200+100, 0])) for i in range(5)]
        bars[0]["axis"]["segments"][0] = line([2000, 100, 0], [0, 100, 0])
        r = run(*bars)
        self.assertEqual(r["shape"], [1, 2])
        for v in r["values"][0]:
            self.assertAlmostEqual(v, self.ref)
        self.assertEqual(r["diagnostics"]["bars_contributing"], 5)

    def test_clipping_roi_ends_and_missing_cells(self):
        r = run(bar(1, line([-100, 25, 0], [1300, 25, 0])), bounds=(0, 0, 3000, 1000))
        v = r["values"][0]
        self.assertAlmostEqual(v[0], self.ref/5)
        self.assertAlmostEqual(v[1], self.ref/5 * .3)
        self.assertIsNone(v[2])

    def test_shared_upper_boundary_halfopen(self):
        a = bar(1, line([0, 1000, 0], [1000, 1000, 0]))
        b = bar(2, line([0, 2000, 0], [1000, 2000, 0]))
        r = run(a, b, bounds=(0, 0, 1000, 2000))
        self.assertEqual(r["values"][0], [None])
        self.assertAlmostEqual(r["values"][1][0], self.ref/5)
        self.assertEqual(r["diagnostics"]["segments_outside_bounds"], 1)

    def test_rotation_and_translation(self):
        theta = math.radians(33)
        def rotate(x, y):
            return [x*math.cos(theta) - y*math.sin(theta), x*math.sin(theta) + y*math.cos(theta), 2]
        bars = [bar(i, line(rotate(13000, -7000+200*i), rotate(14000, -7000+200*i))) for i in range(5)]
        v = run(*bars, z_min=2, z_max=3, angle_deg=33, tolerance_deg=0)
        self.assertEqual(v["shape"], [1,1])
        self.assertEqual(v["origin"], [13000,-7000])
        self.assertAlmostEqual(v["values"][0][0], self.ref)

    def test_rotated_boundary_far_from_origin(self):
        cs, sn = math.cos(math.pi/4), math.sin(math.pi/4)
        offsets = [(0., 1), (-.0001, 0), (.0001, 1)]
        for u0, v0 in [(2e8, 6e7), (6e9, 6e7), (-6e9, -6e7)]:
            def rotate(u, v):
                return [u*cs-v*sn, u*sn+v*cs, 0.]
            for offset, row in offsets:
                with self.subTest(origin=(u0,v0), offset=offset):
                    a, b = rotate(u0, v0+1000+offset), rotate(u0+3000, v0+1000+offset)
                    r = run(bar(1,line(a,b)), angle_deg=45, tolerance_deg=0,
                            bounds=(u0,v0,u0+3000,v0+2000))
                    self.assertEqual(r["values"][1-row], [None]*3)
                    for value in r["values"][row]:
                        self.assertAlmostEqual(value, self.ref/5)
                    auto = run(bar(1,line(b,a)), angle_deg=45, tolerance_deg=0)
                    self.assertEqual(auto["origin"], [u0, v0+1000*row])
                    self.assertEqual(auto["shape"], [1,3])

    def test_slight_angle_uses_projected_length_and_cell_crossing(self):
        # Crosses the y=0 boundary exactly halfway. Each cell gets 500 mm.
        a = bar(1, line([0, -5, 0], [1000, 5, 0]))
        r = run(a, tolerance_deg=1)
        self.assertEqual(r["shape"], [2,1])
        for row in r["values"]:
            self.assertAlmostEqual(row[0], self.ref/10)
        with self.assertRaises(ValueError):
            run(a, tolerance_deg=.1)

    def test_layer_bounds_name_and_context(self):
        a, b, c, d = [bar(i, line([0, 0, h], [1000, 0, h]), ctx=ctx)
                      for i, h, ctx in [(1,-1,3), (2,1,3), (3,0,9), (4,0,3)]]
        d["name"] = "ASBX"
        r = run(a, b, c, d, name="ASTX")
        self.assertAlmostEqual(r["values"][0][0], self.ref/5)
        self.assertEqual(r["diagnostics"]["segments_outside_band"], 1)
        self.assertEqual(r["diagnostics"]["bars_other_context"], 1)
        self.assertEqual(r["diagnostics"]["bars_other_name"], 1)

    def test_all_wall_planes_directions(self):
        for plane, a, b, direction, normal in (
            ("XZ", [0, 5, 0], [0, 5, 1000], "V", "Y"),
            ("YZ", [5, 0, 0], [5, 1000, 0], "U", "X"),
        ):
            r = run(bar(1, line(a, b)), plane=plane, direction=direction, z_min=5, z_max=6)
            self.assertEqual(r["normal_axis"], normal)
            self.assertAlmostEqual(r["values"][0][0], self.ref/5)

    def test_partial_unresolved_bad_diameter_bad_axis_do_not_fill(self):
        s = line([0, 0, 0], [1000, 0, 0])
        partial, dia, invalid, axis = [bar(i, s) for i in range(4)]
        partial["status"] = "partial"
        dia["nominal_diameter_mm"] = None
        dia["geometry_diameter_mm"] = 16
        invalid["axis"]["segments"] = [s, {"kind":"line","a":[10,0],"b":[20,0]}]
        axis["axis"]["kind"] = "approximate"
        diag = run(partial, dia, invalid, axis, bar(10,s))["diagnostics"]
        for key in ["bars_partial", "bars_bad_diameter", "bars_invalid_geometry", "bars_bad_axis", "bars_contributing"]:
            self.assertEqual(diag[key], 1)
        with self.assertRaises(ValueError): run(partial)

    def test_curve_skips_only_curve_normal_legs_skipped(self):
        s = line([0, 0, 0], [1000, 0, 0])
        arc = dict(kind="arc", a=[1000,0,0], via=[1010,10,0], b=[1020,0,0])
        tilt = line([1020,0,0], [1050,0,.2])
        r = run(bar("b", s, arc, tilt))
        self.assertEqual(r["diagnostics"]["segments_contributing"], 1)
        self.assertEqual(r["diagnostics"]["segments_curved"], 1)
        self.assertEqual(r["diagnostics"]["segments_nonplanar"], 1)

    def test_no_accidental_double_count_in_bar_real_laps_count(self):
        a = line([0, 100, 0], [1000, 100, 0])
        overlap = line([1000, 100, 0], [500, 100, 0])
        r = run(bar(1, a, overlap), bar(2,a), bar(3,overlap), bar(8,a),bar(8,a))
        self.assertAlmostEqual(r["values"][0][0], self.ref/5*1.5)
        self.assertEqual(r["diagnostics"]["bars_self_overlap"], 1)
        self.assertEqual(r["diagnostics"]["bars_ambiguous_id"], 2)

    def test_split_bar_preserves_material_and_boundary_adjacent(self):
        a = line([0,100,0],[500,100,0])
        b = line([500,100,0],[1000,100,0])
        r = run(bar(1,a,b))
        self.assertAlmostEqual(r["values"][0][0], self.ref/5)
        self.assertEqual(r["diagnostics"]["segments_contributing"], 2)

    def test_source_unit_version_and_context_validation(self):
        with self.assertRaises(ValueError): compute_field({"format_version":True}, context=3,z_min=0,z_max=1)
        for frame in ({}, {"name":"ifc_engineering", "unit":"m"}, {"name":"unknown","unit":"mm"}):
            with self.assertRaises(ValueError):
                compute_field(dict(format_version=1, frame=frame, bars=[]),context=3,z_min=0,z_max=1)
        with self.assertRaises(ValueError): run(context=True)

    def test_no_region_no_valid_bands_invalid_params_and_limits(self):
        s = bar(1,line([0,0,0],[1000,0,0]))
        for options in ({"z_min":2,"z_max":1}, {"z_min":float("nan")},
                        {"name":"different"}, {"context":4}, {"bounds":(0,0,1234,1000)},
                        {"bounds":(2000,0,3000,1000)}, {"cell_mm":0}, {"tolerance_deg":45},
                        {"plane":"ZX"}, {"direction":"Z"}, {"bounds":(0,0,10**9,10**9)},
                        {"bounds":(0,0,1e30,1e30)}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                run(s, **options)


if __name__ == "__main__":
    unittest.main()
