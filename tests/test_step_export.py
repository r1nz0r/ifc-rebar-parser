"""Public synthetic QA for the standalone solid exporter; optional OCCT round-trip tests."""
import json
import math
from pathlib import Path
import tempfile
import unittest
from copy import deepcopy

from rebar_step import export_step, main
from rebar_sweep import span

def line(a,b): return {'kind':'line','a':a,'b':b}
def arc(a,v,b): return {'kind':'arc','a':a,'via':v,'b':b}
def bar(parts,name="Тест «A/B»",diam=10,length=None,ctx=3):
    return {'id':'#42/0:7','name':name,'nominal_diameter_mm':diam,'geometry_diameter_mm':diam,
            'frame_context':ctx,'status':'complete','issues':[],
            'axis':{'kind':'exact','segments':parts,
                    'length_mm':length if length is not None else sum(span(s,.00001).length for s in parts)}}

def doc(*bars):
    w=[[1.,0.,0.,0.],[0.,1.,0.,0.],[0.,0.,1.,0.],[0.,0.,0.,1.]]
    return {'format_version':1,'bars':list(bars),'frame':{'name':'ifc_engineering','unit':'mm',
            'context_bases':{'3':{'wcs_in_file_units':w},'4':{'wcs_in_file_units':deepcopy(w)}}},
            'unresolved_groups':[]}

def make_bend():
    h=20/math.sqrt(2)
    return [line([1000,0,0],[1100,0,0]),arc([1100,0,0],[1100+h,20-h,0],[1120,20,0]),
            line([1120,20,0],[1120,100,0])]
def make_3d():
    h=20/math.sqrt(2)
    return make_bend()+[arc([1120,100,0],[1120,100+h,20-h],[1120,120,20]),
                        line([1120,120,20],[1120,120,80])]

class Common(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.out=Path(tmp.name)/'results.stp'
class Export(Common):
    def test_selection_and_separate_bodies(self):
        data=doc(bar(make_bend()),bar([line([0,0,0],[0,0,40])]))
        rep=export_step(data,self.out,selected_indices=[0,0]); text=self.out.read_text('ascii')
        self.assertEqual(rep['exported'],1)
        self.assertEqual(text.count('MANIFOLD_SOLID_BREP('),1)
        self.assertIn('TOROIDAL_SURFACE',text); self.assertIn('CYLINDRICAL_SURFACE',text)
        self.assertIn('\\X2\\0422',text); self.assertNotIn('POLY_LOOP',text)
    def test_empty_or_invalid_indices(self):
        data=doc(bar(make_bend()))
        for sel in ([],[-1],[1]):
            with self.assertRaises(ValueError): export_step(data,self.out,sel)
        self.assertFalse(self.out.exists())
    def test_preserve_old_output_on_failure(self):
        data=doc(bar(make_bend())); export_step(data,self.out); old=self.out.read_bytes()
        with self.assertRaises(FileExistsError): export_step(data,self.out)
        data['bars'][0]['axis']['length_mm']=0
        with self.assertRaises(ValueError): export_step(data,self.out,force=True)
        self.assertEqual(self.out.read_bytes(),old); self.assertEqual(len(list(self.out.parent.iterdir())),1)
    def test_geometry_vs_nominal(self):
        ok=bar(make_bend()); other=deepcopy(ok);other['geometry_diameter_mm']=8
        data=doc(ok,other); rep=export_step(data,self.out)
        self.assertEqual((rep['exported'],rep['skipped']),(1,1))
        self.assertEqual(rep['issues'][0]['index'],1)
        self.assertIn('diameter conflict',rep['issues'][0]['reason'])
    def test_axis_only(self):
        ok=bar(make_bend());ok['geometry_diameter_mm']=None
        self.assertEqual(export_step(doc(ok),self.out)['exported'],1)
    def test_nominal_unknown(self):
        ok=bar(make_bend());ok['nominal_diameter_mm']=None
        with self.assertRaises(ValueError): export_step(doc(ok),self.out)
    def test_flagged_and_unknown_suppressed(self):
        ok=bar(make_bend()); b=deepcopy(ok); b['status']='partial'
        c=deepcopy(ok); c['issues']=['CHECK_SWEEP_LIMITS']
        d=deepcopy(ok);d['axis']=None
        data=doc(ok,b,c,d);data['unresolved_groups']=[{}]
        rep=export_step(data,self.out)
        self.assertEqual((rep['exported'],rep['skipped'],rep['unresolved_groups']),(1,3,1))
    def test_frame_check(self):
        b=bar(make_bend());c=deepcopy(b);c['frame_context']=4
        data=doc(b,c);self.assertEqual(export_step(data,self.out)['exported'],2)
        data['frame']['context_bases']['4']['wcs_in_file_units'][0][3]=10
        with self.assertRaisesRegex(ValueError,'different'): export_step(data,self.out,force=True)
    def test_reject_gap_corner_overlap_and_too_tight(self):
        data=doc(bar([line([0,0,0],[5,0,0]),line([10,0,0],[15,0,0])]),
                 bar([line([0,0,0],[10,0,0]),line([10,0,0],[10,10,0])]),
                 bar([arc([2,0,0],[0,2,0],[-2,0,0])],diam=8),
                 bar([arc([10,0,0],[-10,0,0],[9,-math.sqrt(19),0])]))
        for i in range(4):
            with self.assertRaises(ValueError): export_step(data,self.out,[i])
        self.assertFalse(self.out.exists())
    def test_cli_partial_result(self):
        ok=bar(make_bend());bad=deepcopy(ok);bad['issues']=['A']
        src=self.out.parent/'bars.json';src.write_text(json.dumps(doc(ok,bad)))
        self.assertEqual(main([str(src),'-o',str(self.out)]),2)

try:
    import FreeCAD
    import Part
except ImportError:
    FreeCAD=Part=None

@unittest.skipUnless(Part,"optional independent FreeCAD/OCCT verification, not used by exporter")
class IndependentReader(Common):
    def test_roundtrip_straight_bent_and_same_guid_group(self):
        shape=bar([line([0,0,0],[100,0,0])],diam=16)
        b=bar(make_bend(),diam=20,length=180+10*math.pi)
        group=[bar([line([10,y,0],[110,y,0])],diam=16) for y in (500,550,600)]
        rep=export_step(doc(shape,b,*group),self.out); self.assertEqual(rep['exported'],5)
        model=Part.read(str(self.out));solids=model.Solids;self.assertEqual(len(solids),5)
        for so,row in zip(solids,[shape,b,*group]):
            self.assertTrue(so.isValid() and so.isClosed());so.check(True)
            self.assertAlmostEqual(so.Volume,math.pi*(row['nominal_diameter_mm']/2)**2*row['axis']['length_mm'],places=4)
        bb=solids[1].optimalBoundingBox(False,False)
        for act,want in zip((bb.XMin,bb.YMin,bb.ZMin,bb.XMax,bb.YMax,bb.ZMax),(1000,-10,-10,1130,100,10)):
            self.assertAlmostEqual(act,want,places=5)
        self.assertEqual([round(s.CenterOfMass.y,5) for s in solids[2:]],[500,550,600])
        self.assertIn('Part::GeomToroid',{f.Surface.TypeId for f in solids[1].Faces})
    def test_3d_consecutive_planes_and_reflex_arc(self):
        shape=bar(make_3d(),diam=10,length=240+20*math.pi)
        A=30/math.sqrt(2)
        rev=bar([arc([30,0,0],[-A,A,0],[0,-30,0])],diam=4,length=45*math.pi)
        export_step(doc(shape,rev),self.out)
        for solid,bar_ in zip(Part.read(str(self.out)).Solids,[shape,rev]):
            self.assertTrue(solid.isValid() and solid.isClosed());solid.check(True)
            self.assertAlmostEqual(solid.Volume,math.pi*(bar_['nominal_diameter_mm']/2)**2*bar_['axis']['length_mm'],places=4)
    def test_oblique_large_offset(self):
        h=20/math.sqrt(2);segs=make_3d()
        # General rigid 3D transform with a large model placement.
        def tr(p):
            x,y,z=p
            return [1000000+.36*x-.48*y+.8*z,-400000+.8*x+.6*y,800000-.48*x+.64*y+.6*z]
        for s in segs:
            for k in ('a','via','b'):
                if k in s:s[k]=tr(s[k])
        a=bar(segs,diam=8,length=240+20*math.pi)
        export_step(doc(a),self.out)
        so=Part.read(str(self.out)).Solids[0];self.assertTrue(so.isValid() and so.isClosed());so.check(True)
        self.assertAlmostEqual(so.Volume,math.pi*16*a['axis']['length_mm'],places=3)

if __name__=="__main__":unittest.main()
