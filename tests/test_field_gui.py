"""Offscreen desktop entry point: real JSON, Qt controls, map and exports."""
import csv
import importlib.util
import json
import math
import os
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch


@unittest.skipUnless((importlib.util.find_spec("PySide6") or importlib.util.find_spec("PyQt5"))
                     and importlib.util.find_spec("numpy") and importlib.util.find_spec("matplotlib"), "Qt/Matplotlib absent")
class FieldUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
        import rebar_viewer as gui
        cls.g=gui; cls.app=gui.W.QApplication.instance() or gui.W.QApplication([])

    def wait(self,obj):
        stop=time.monotonic()+15
        while obj.job is not None and time.monotonic()<stop:
            self.app.processEvents();time.sleep(.01)
        self.app.processEvents();self.assertIsNone(obj.job)

    def test_from_real_window_to_map_csv_png(self):
        def bar(i,x,y,z,end,ctx=3):
            return dict(id=str(i),name="B",status="complete",frame_context=ctx,nominal_diameter_mm=16,
                        axis=dict(kind="exact",length_mm=1000,segments=[dict(kind="line",a=[x,y,z],b=end)]))
        doc=dict(format_version=1,frame=dict(name="ifc_engineering",unit="mm"),
            bars=[bar(1,0,100,0,[1000,100,0]),bar(2,2000,1100,0,[3000,1100,0]),
                  bar(3,100,0,0,[100,1000,0]),bar(4,0,100,150,[1000,100,150]),
                  bar(5,0,100,0,[1000,100,0],4)],summary={"unresolved_groups":2})
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"Тест арматуры.json";p.write_text(json.dumps(doc),encoding="utf-8")
            w=self.g.Window();w.show()
            try:
                self.assertFalse(w.field_btn.isEnabled()); w.load(p); self.wait(w)
                w.field_btn.click();self.app.processEvents();d=w.field_dialog
                self.assertTrue(d.isVisible());self.assertEqual(d.context,3)
                self.assertEqual(d.z_low.text(),""); self.assertFalse(d.csv_btn.isEnabled())
                d.build_btn.click();self.assertIsNone(d.result);self.assertIn("граница",d.notice.text())
                d.z_low.setText("-0,5");d.z_high.setText("0,5");d.build_btn.click();self.wait(d)
                r=d.result;self.assertEqual(r["shape"],[2,3]);self.assertEqual(r["diagnostics"]["bars_contributing"],2)
                self.assertAlmostEqual(r["values"][0][0],math.pi*16**2/400)
                self.assertIsNone(r["values"][0][1]);self.assertEqual(d.canvas.figure.axes[0].images[0].get_interpolation(),"nearest")
                self.assertIn("в файле: 2",d.notice.text())
                d.canvas._hover(SimpleNamespace(inaxes=d.canvas.figure.axes[0],xdata=300,ydata=300))
                self.assertIn("2.0106",d.cursor_value.text())
                d.canvas._hover(SimpleNamespace(inaxes=d.canvas.figure.axes[0],xdata=1300,ydata=300))
                self.assertIn("Нет учтённых данных",d.cursor_value.text())
                for ext,button in (("png",d.png_btn),("csv",d.csv_btn)):
                    dst=Path(t)/("результат."+ext)
                    with patch.object(self.g.W.QFileDialog,"getSaveFileName",return_value=(str(dst),"")):
                        button.click();self.wait(d);self.assertTrue(dst.is_file())
                    if ext=="png":self.assertEqual(dst.read_bytes()[:8],b"\x89PNG\r\n\x1a\n")
                    else:
                        with dst.open(encoding="utf-8-sig",newline="") as stream:
                            entries=list(csv.DictReader(stream,delimiter=";"))
                        self.assertEqual(len(entries),6)
                        self.assertEqual(entries[1]["As_cm2_per_m"],"");self.assertEqual(entries[1]["has_data"],"0")
                        self.assertEqual(entries[0]["direction_uv"],"U");self.assertEqual(entries[0]["band_max_excl_mm"],"0.5")
                d.direction.setCurrentIndex(1);self.assertFalse(d.csv_btn.isEnabled())
                d.build_btn.click();self.wait(d);self.assertEqual(d.result["diagnostics"]["bars_contributing"],1)
                d.plane.setCurrentIndex(1);self.assertEqual(d.z_low.text(),"");self.assertEqual(d.band_label.text(),"Слой по Y")
                self.assertEqual(d.direction.itemText(1),"Z");self.assertIsNone(d.result)
                d.reject();self.app.processEvents();self.assertIsNone(w.field_dialog)
            finally: w.close();self.app.processEvents()

if __name__=="__main__":
    unittest.main()
