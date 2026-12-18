"""Independent synthetic checks. Generic per-cell clipping oracle, not the product algorithm."""
import unittest as ut, math as m, json, random
from pathlib import Path
from rebar_field import compute_field
A=lambda d:m.pi*(d/2)**2
demo=json.loads((Path(__file__).resolve().parents[1] / 'examples' / 'demo-field.json').read_text(encoding='utf-8'))
header={k:v for k,v in demo.items() if k!='bars'}
def doc(*bars):
    return dict(header,bars=list(bars))
def seg(a,b):
    return dict(kind='line',a=list(a),b=list(b))
def bar(i,a,b,d=16,**kw):
    r=dict(id=f'q-{i}',name='test',frame_context=3,source_step=i,nominal_diameter_mm=d,status='complete',issues=[],axis=dict(kind='exact',segments=[seg(a,b)],length_mm=m.dist(a,b)))
    r.update(kw);return r
def field(d,**kw):
    base=dict(context=3,z_min=-10,z_max=10,cell_mm=1000,direction='U',bounds=(0,0,3000,2000))
    return compute_field(d,**(base|kw))
def clipper(p,q,lo,hi):
    if p==q:
        return (0.,1.) if lo<=p<hi else (1.,0.)
    a,b=sorted(((lo-p)/(q-p),(hi-p)/(q-p)))
    return (max(0.,a),min(1.,b))
def oracle(entries,step=1000,bounds=(0,0,3000,2000),direc=0):
    x,y,xm,ym=bounds; ncol=round((xm-x)/step); nrow=round((ym-y)/step); rows=[]
    for j in range(nrow):
        row=[]
        for i in range(ncol):
            ranges=[(x+i*step,x+(i+1)*step),(y+j*step,y+(j+1)*step)]
            ds=[]
            for a,b,d in entries:
                (h,k),(l,t)=[clipper(a[c],b[c],*ranges[c]) for c in (0,1)]
                overlap=min(k,t)-max(h,l)
                if overlap>0:
                    ds.append(overlap*A(d)*abs(b[direc]-a[direc])*10/step**2)
            row.append(sum(ds) if ds else None)
        rows.append(row)
    return rows

class Checks(ut.TestCase):
    def assertMap(self,rows,want):
        self.assertEqual(len(rows),len(want))
        for i,(r,w) in enumerate(zip(rows,want)):
            self.assertEqual(len(r),len(w))
            for j,(v,e) in enumerate(zip(r,w)):
                if e is None:self.assertIsNone(v,(i,j,v))
                else:self.assertTrue(m.isclose(v,e,rel_tol=1e-8,abs_tol=1e-8),(i,j,v,e))

    def test_demo_lower_X(self):
        full,short=A(16)*5/100,A(16)*2/100
        self.assertMap(field(demo)['values'],[[full,full,full],[full,full,short]])
    def test_demo_lower_Y(self):
        self.assertMap(field(demo,direction='V')['values'],[[A(12)*4/100]*3]*2)
    def test_demo_upper_X(self):
        self.assertMap(field(demo,z_min=190,z_max=210)['values'],[[A(12)*4/100]*3]*2)

    def test_partial_cells_and_gaps(self):
        bs=[bar(1,(250,110,0),(1250,110,0),12),bar(2,(2150,1300,0),(2300,1300,0),20)]
        self.assertMap(field(doc(*bs))['values'],[[.0075*A(12),.0025*A(12),None],[None,None,.0015*A(20)]])
    def test_limits_and_dup(self):
        bs=[bar(i,(0,y,z),(1000,y,z),d) for i,(y,z,d) in enumerate([(0,-10,8),(1000,0,12),(2000,0,22),(1000,10,20),(0,0,16),(2,0,20)])]
        bs[-1]['id']=bs[-2]['id']
        r=field(doc(*bs))
        self.assertMap(r['values'],[[.01*A(8),None,None],[.01*A(12),None,None]])
        self.assertEqual(r['diagnostics']['bars_ambiguous_id'],2)
    def test_context_partial_unknown(self):
        bs=[bar(i,(0,100,0),(3000,100,0),10) for i in range(7)]
        bs[1]['frame_context']=4;bs[2]['status']='partial';bs[3]['nominal_diameter_mm']=None;bs[4]['axis']=dict(kind='unknown')
        bs[5]['frame_context']=None;bs[6]['name']='other'
        d=doc(*bs); d['unresolved_groups']=[dict(reason='unknown distribution')]
        r=field(d,name='test')
        self.assertMap(r['values'],[[.01*A(10)]*3,[None]*3])
        self.assertEqual(r['diagnostics']['bars_contributing'],1)
        self.assertEqual(r['diagnostics']['source_unresolved_groups'],1)
        for k in ('bars_other_context','bars_partial','bars_bad_diameter','bars_bad_axis','bars_context_unknown','bars_other_name'):
            self.assertEqual(r['diagnostics'][k],1)
    def test_different_bar_lap_not_dedup(self):
        bs=[bar(1,(0,200,0),(2000,200,0),12),bar(2,(1000,200,0),(3000,200,0),12)]
        self.assertMap(field(doc(*bs))['values'],[[.01*A(12),.02*A(12),.01*A(12)],[None]*3])
    def test_grid_size_refinement_integral(self):
        rng=random.Random(137);s=[]; expect=0.
        for i in range(70):
            x0,x1=sorted(rng.sample(range(3,2999),2)); y=rng.randrange(10,1950)
            d=rng.choice([6,8,12,16,20,25,32]); slope=rng.uniform(-.01,.01)
            s.append(bar(i,(x1,y+slope*(x1-x0),0),(x0,y,0),d)); expect+=A(d)*(x1-x0)
        for step in (1000,500,250):
            vals=field(doc(*s),cell_mm=step)['values']
            self.assertAlmostEqual(sum(sum(v or 0 for v in row) for row in vals)*step**2/10,expect,places=4)
    def test_all_planes_rotations_and_near_aligned_cells(self):
        rng=random.Random(1791)
        for direction in (0,1):
            pairs=[]
            for i in range(45):
                p=rng.randint(-3500,3500);q=rng.randint(-3500,3500);r=rng.randint(-1500,2500);s=r+rng.uniform(-.045,.045)*(q-p); a=(p,r);b=(q,s)
                if direction:a=a[::-1];b=b[::-1]
                pairs.append((a,b,rng.choice([8,12,16,20,25])))
            box=(-1000,-1000,3000,2000); oracle_values=oracle(pairs,500,box,direction)
            for plane,axes in [('XY',(0,1,2)),('XZ',(0,2,1)),('YZ',(1,2,0))]:
                for q in (0,19,90,-32,161):
                    co,si=m.cos(m.radians(q)),m.sin(m.radians(q))
                    def world(a):
                        w=[0,0,0];u,v=a;w[axes[0]]=co*u-si*v;w[axes[1]]=si*u+co*v;w[axes[2]]=50;return w
                    bars=[bar(i,world(a),world(b),d) for i,(a,b,d) in enumerate(pairs)]
                    r=field(doc(*bars),plane=plane,direction='UV'[direction],z_min=49,z_max=51,angle_deg=q,tolerance_deg=3,cell_mm=500,bounds=box)
                    self.assertMap(r['values'],oracle_values)
    def test_shifted_RI_and_anti_aligned(self):
        ov,ou=-2080000000,6150000000; p=(ou+1950,ov+1300,7);q=(ou-1250,ov+1300,7)
        r=field(doc(bar(1,p,q,10)),bounds=(ou,ov,ou+3000,ov+2000))
        self.assertMap(r['values'],[[None]*3,[.01*A(10),.0095*A(10),None]])
    def test_segment_refinement_equivalence(self):
        r=bar(12,(0,50,0),(2500,50,0),12)
        want=field(doc(r))['values']
        segs=[seg((u,50,0),(v,50,0)) for u,v in [(0,40),(40,799),(799,2150),(2150,2500)]]
        r['axis']['segments']=segs
        self.assertMap(field(doc(r))['values'],want)
    def test_self_retrace_omit_not_suppress_distinct(self):
        r=bar(12,(0,50,0),(2500,50,0),12)
        r['axis']['segments'].append(seg((2500,50,0),(800,50,0)))
        normal=bar(23,(0,800,0),(1000,800,0),10)
        out=field(doc(r,normal))
        self.assertMap(out['values'],[[.01*A(10),None,None],[None]*3])
        self.assertEqual(out['diagnostics']['bars_self_overlap'],1)
    def test_no_hidden_fallback_on_bad_frame(self):
        for frame in ({'name':'ifc_engineering','unit':'m'},{'name':'???','unit':'mm'}):
            with self.assertRaises(ValueError):field(dict(demo,frame=frame))
    def test_orthogonality_and_out_of_plane(self):
        allbars=[bar(i,*pts,12) for i,pts in enumerate([((0,100,0),(1000,100,0)),((0,100,0),(5,1000,0)),((0,100,0),(1000,250,0)),((0,100,0),(1000,100,9))])]
        self.assertMap(field(doc(*allbars),tolerance_deg=1)['values'],[[.01*A(12),None,None],[None]*3])

    def test_exact_and_just_off(self):
        for off in (2e8,6e9):
            u,v=off,off*.3
            for ang in (15,19,45,-32,65,161):
                cs,sn=m.cos(m.radians(ang)),m.sin(m.radians(ang))
                def pp(x,y):return (x*cs-y*sn,x*sn+y*cs,0)
                for eps,target in ((0.,1),(-.005,0),(.005,1)):
                    b=bar(1,pp(u,v+1000+eps),pp(u+3000,v+1000+eps))
                    for tol in (0.,1.):
                        with self.subTest(off=off,ang=ang,offset=eps,tol=tol):
                            out=field(doc(b),angle_deg=ang,tolerance_deg=tol,bounds=(u,v,u+3000,v+2000))
                            rows=[[None]*3,[None]*3];rows[target]=[.01*A(16)]*3
                            self.assertMap(out['values'],rows)

if __name__=='__main__':ut.main()
