"""Offline viewer tests. GUI-only tests skip on parser-only machines."""
import importlib.util
import json
import math
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from rebar_view_data import description, load_document, paths_for, polyline, tube_faces
except ImportError:
    np = None

def bar(i, name="ASTX", status="complete", ctx=2):
    return {"id": f"bar-{i}", "name": name, "frame_context": ctx, "source_step": i+10,
            "status": status, "nominal_diameter_mm": 12 if name == "ASBX" else 16,
            "issues": [] if status == "complete" else ["TEST_ONLY"],
            "axis": {"kind":"exact","length_mm":100, "segments":[
                {"kind":"line","a":[10*i,0,0],"b":[10*i,100,0]}]}}

def fixture():
    return {"format_version": 1, "bars": [bar(0),bar(1,"ASBX"),bar(2,status="partial"),bar(3,ctx=3)],
            "frame":{"unit":"mm"}, "summary":{"unresolved_groups": 1,"partial_bars": 1}}

@unittest.skipIf(np is None, "NumPy is not installed")
class DataTests(unittest.TestCase):
    def test_major_arc_visits_via_in_order(self):
        points=polyline({"kind":"arc","a":[1,0,7],"via":[-1,0,7],"b":[0,1,7]})
        np.testing.assert_allclose(np.linalg.norm(points[:,:2],axis=1),1)
        self.assertTrue(np.all(points[:,2]==7))
        self.assertLess(float(points[:,1].min()), -.99)
        self.assertTrue(np.any(np.all(np.isclose(points,[-1,0,7]), axis=1)))
        self.assertAlmostEqual(np.linalg.norm(np.diff(points,axis=0),axis=1).sum(),1.5*math.pi, places=2)

    def test_empty_geometry_not_fabricated(self):
        self.assertEqual(paths_for({"axis": None}), [])
        self.assertEqual(paths_for({"axis":{"segments":[{"kind":"arc","a":[0]*3,"via":[1]*3,"b":[2]*3}]}}),[])
        self.assertEqual(tube_faces([], 12),[])

    def test_preview_uses_radius_not_diameter(self):
        b=bar(1)
        fs=np.asarray(tube_faces(paths_for(b),16,sides=16))
        self.assertAlmostEqual(fs[:,:,0].max()-fs[:,:,0].min(),16)
        self.assertIn("100 мм",description(b))
        self.assertFalse(tube_faces(paths_for(b),None))

    def test_invalid_doc_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"x.json"; p.write_text(json.dumps({"format_version":1,"bars":[],"frame":{"unit":"m"}}))
            with self.assertRaisesRegex(ValueError,"mm"): load_document(p)


@unittest.skipUnless((importlib.util.find_spec("PySide6") or importlib.util.find_spec("PyQt5"))
                     and np is not None and importlib.util.find_spec("matplotlib"), "Qt/Matplotlib not installed")
class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
        import rebar_viewer as gui
        cls.g=gui;cls.app=gui.W.QApplication.instance() or gui.W.QApplication([])

    def wait(self):
        deadline=time.monotonic()+15
        while self.w.job is not None and time.monotonic()<deadline:
            self.app.processEvents();time.sleep(.01)
        self.assertIsNone(self.w.job);self.app.processEvents()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"арматура.json"
        self.path.write_text(json.dumps(fixture()),encoding="utf-8")
        self.w=self.g.Window();self.w.show();self.w.load(self.path);self.wait()
        self.addCleanup(self.w.close)

    def test_batched_overview_selection_diameter_context(self):
        self.assertEqual(len(self.w.canvas.base),2);self.assertEqual(self.w.model.rows,[0,1,2])
        self.assertFalse(self.w.export_sel.isEnabled())
        self.w.name.setText("asbx");self.w.filter();self.assertEqual(self.w.model.rows,[1])
        self.w.table.selectRow(0);self.app.processEvents();self.assertEqual(self.w.selected(),[1])
        self.assertIn("12 мм", self.w.detail.toPlainText());self.assertEqual(len(self.w.canvas.selected),2)
        self.assertTrue(self.w.export_sel.isEnabled())
        self.w.name.clear();self.w.dia.setCurrentIndex(self.w.dia.findData(16));self.w.filter()
        self.assertEqual(self.w.model.rows,[0,2])
        self.w.ctx.setCurrentIndex(self.w.ctx.findData(3));self.assertEqual(self.w.model.rows,[3])
        self.w.name.setText("Not there");self.w.filter()
        self.assertFalse(self.w.export_rows.isEnabled());self.assertEqual(self.w.canvas.base,[])

    def test_export_passes_filtered_original_ids(self):
        from types import SimpleNamespace
        calls=[]
        backend=SimpleNamespace(export_step=lambda d,p,selected_indices,force: calls.append((selected_indices,Path(p),force)) or
                                {"exported":1,"skipped":0,"issues":[],"unresolved_groups":0})
        self.w.name.setText("ASBX");self.w.filter();self.w.table.selectRow(0)
        dest=Path(self.tmp.name)/"гиб.stp"
        with patch.dict("sys.modules",{"rebar_step":backend}),\
             patch.object(self.g.W.QFileDialog,"getSaveFileName",return_value=(str(dest),"")),\
             patch.object(self.g.W.QMessageBox,"information") as msg:
            self.w.export_sel.click();self.wait();self.assertTrue(msg.called)
        self.assertEqual(calls,[([1],dest,False)])

if __name__=="__main__":
    unittest.main()
