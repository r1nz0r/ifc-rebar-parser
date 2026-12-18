import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fixtures import Fixture


PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "rebar_ifc.py"
DEMO = PROJECT / "examples" / "demo.ifc"


class ParserCLI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.output = self.directory / "result с пробелами.json"
        self.input = self.directory / "input с пробелами.ifc"

    def run_cli(self, command, source, *extra):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), command, str(source), *extra],
                              env={**os.environ,"PYTHONUTF8":"1"}, encoding="utf-8", capture_output=True, check=False)

    def extract(self, path, *extra, status=0):
        proc = self.run_cli("extract", path, "-o", str(self.output), *extra)
        self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
        return json.loads(self.output.read_text(encoding="utf-8"))

    def fixture_bar(self, f, **kw):
        line = f.line((0, 0, 0), (1, 0, 0))
        return f.bar([f.rep([f.sweep(line, kw.get("nominal") or 16.)])], **kw)

    def test_demo_transform_arcs_counts_ru_and_no_axis_duplicates(self):
        report = self.extract(DEMO)
        self.assertEqual(report["source"]["ifc_schema"], "IFC4")
        self.assertEqual(report["summary"]["bar_objects"], 4)
        self.assertEqual(report["summary"]["bars"], 6)
        self.assertEqual(len({record["id"] for record in report["bars"]}), 6)
        bars = report["bars"]
        straight, = [b for b in bars if b["name"] == "ASTX"]
        self.assertEqual(straight["nominal_diameter_mm"], 16)
        self.assertEqual(straight["axis"]["segments"][0]["b"], [100, 0, 0])
        bent, = [b for b in bars if b["name"] == "ASBX"]
        segs = bent["axis"]["segments"]
        self.assertEqual([seg["kind"] for seg in segs], ["line", "arc", "line"])
        self.assertAlmostEqual(segs[1]["via"][0], 1114.1421356237, places=7)
        self.assertEqual(segs[1]["b"], [1120, 20, 0])
        group = [b for b in bars if b["name"] == "ASTX-group"]
        self.assertCountEqual([b["axis"]["segments"][0]["a"] for b in group],
                              [[10, 500, 0], [10, 550, 0], [10, 600, 0]])
        rotated, = [b for b in bars if b["name"] == "АСТХ‑поворот"]
        self.assertEqual(rotated["axis"]["segments"][0]["b"], [0, 100, 100])

    def test_explicit_name_property_and_inventory(self):
        f = Fixture()
        bar = self.fixture_bar(f, name="Фолбэк")
        f.add_label(bar, "Ось №17")
        f.write(self.input)
        report = self.extract(self.input, "--name-pset-property", "Pset_Synthetic.BarMark")
        self.assertEqual(report["bars"][0]["name"], "Ось №17")
        proc = self.run_cli("inspect", self.input, "--list-properties")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Pset_Synthetic", proc.stdout)
        self.assertIn("BarMark", proc.stdout)
        self.assertNotIn("Ось №17", proc.stdout)
        self.assertNotIn(str(self.input), proc.stdout)

    def test_same_geometry_for_separate_occurrences_not_deduplicated(self):
        f = Fixture()
        rod = f.sweep(f.line((0, 0, 0), (100, 0, 0)))
        rep = f.rep([rod])
        f.bar([rep])
        f.bar([rep])
        f.write(self.input)
        report = self.extract(self.input)
        self.assertEqual(report["summary"]["bars"], 2)
        a, b = report["bars"]
        self.assertEqual(a["axis"]["segments"], b["axis"]["segments"])
        self.assertNotEqual(a["id"], b["id"])

    def test_multiple_unmapped_sweeps_not_invented_as_group(self):
        f = Fixture()
        f.bar([f.rep([
            f.sweep(f.line((0, 0, 0), (10, 0, 0))),
            f.sweep(f.line((0, 10, 0), (10, 10, 0))),
        ])])
        self.fixture_bar(f, name="Поддержан")
        f.write(self.input)
        report = self.extract(self.input, status=2)
        self.assertEqual(report["summary"]["bar_objects"], 2)
        self.assertEqual(report["summary"]["bars"], 1)
        self.assertTrue(report["unresolved_groups"])
        self.assertTrue(report["diagnostics"])

    def test_rebar_group_count_without_explicit_images_is_not_expanded(self):
        f = Fixture()
        bar = self.fixture_bar(f)
        prop = f.e("IfcPropertySingleValue", "NUMBER_OF_BARS_IN_GROUP", None,
                   f.e("IfcInteger", 3), None)
        pset = f.e("IfcPropertySet", f.guid(), None, "Pset_TeklaTest", None, [prop])
        f.e("IfcRelDefinesByProperties", f.guid(), None, None, None, [bar], pset)
        f.write(self.input)
        report = self.extract(self.input, status=2)
        self.assertEqual(report["summary"]["bars"], 0)
        self.assertEqual(report["unresolved_groups"][0]["reported_count"], 3)
        self.assertIn("GROUP_COUNT_MISMATCH", [d["code"] for d in report["diagnostics"]])

    def test_missing_nominal_keeps_good_axis_but_partial(self):
        f = Fixture()
        self.fixture_bar(f, nominal=None)
        f.write(self.input)
        report = self.extract(self.input, status=2)
        self.assertEqual(report["summary"]["bars"], 1)
        self.assertIsNone(report["bars"][0]["nominal_diameter_mm"])
        self.assertTrue(report["diagnostics"])

    def test_invalid_units_and_blank_input_fail_without_output(self):
        f = Fixture(units=False)
        self.fixture_bar(f)
        f.write(self.input)
        proc = self.run_cli("extract", self.input, "-o", str(self.output))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertFalse(self.output.exists())
        self.input.write_bytes(b"")
        proc = self.run_cli("extract", self.input, "-o", str(self.output))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertFalse(self.output.exists())

    def test_metre_units_and_force(self):
        f = Fixture(metres=True)
        self.fixture_bar(f, nominal=0.024)
        f.write(self.input)
        self.output.write_text("original", encoding="utf-8")
        proc = self.run_cli("extract", self.input, "-o", str(self.output))
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "original")
        report = self.extract(self.input, "--force")
        bar, = report["bars"]
        self.assertEqual(bar["nominal_diameter_mm"], 24)
        self.assertEqual(bar["axis"]["segments"][0]["b"], [1000, 0, 0])

    def test_ifc2x3_owner_history_and_utf8(self):
        f = Fixture(schema="IFC2X3")
        self.fixture_bar(f, name="Арматура АСБХ")
        f.write(self.input)
        report = self.extract(self.input)
        self.assertEqual(report["source"]["ifc_schema"], "IFC2X3")
        self.assertEqual(report["bars"][0]["name"], "Арматура АСБХ")


if __name__ == "__main__":
    unittest.main()
