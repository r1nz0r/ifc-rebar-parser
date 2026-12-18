"""Small ISO 10303-214 writer for analytical, constant-round, smooth rods only.
Each span has real quarter-circle trim edges and cylinder/torus side patches.
No meshing, approximation of bends, CAD runtime or third-party dependency.
"""
import math
from datetime import datetime, timezone
from rebar_sweep import add, sub, mul, dot, cross, unit, norm, spin, perp

def real(v):
    if not math.isfinite(v): raise ValueError("nonfinite STEP number")
    s=format(v,'.16G').replace('e','E')
    mant,sep,ex=s.partition('E')
    if '.' not in mant: mant+='.'
    return mant+sep+ex

def string(s):
    out=[]
    for c in str(s):
        k=ord(c)
        if c=="'": out.append("''")
        elif c=='\\': out.append('\\\\')
        elif 32<=k<=126: out.append(c)
        elif k<=65535: out.append('\\X2\\%04X\\X0\\'%k)
        else: out.append('\\X4\\%08X\\X0\\'%k)
    return "'"+''.join(out)+"'"

def group(el): return '('+','.join(el)+')'
def tf(yes): return '.T.' if yes else '.F.'

class Step:
    def __init__(self,f):
        self.f=f; self.i=0
        self.f.write("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('Analytic reinforcing bar solids'),'2;1');\n")
        stamp=datetime.now(timezone.utc).isoformat(timespec='seconds')
        self.f.write(f"FILE_NAME('rebar.stp','{stamp}',(''),(''),'rebar-step','rebar-step','');\n")
        self.f.write("FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\n")
        self.app=self.put("APPLICATION_CONTEXT('core data for automotive mechanical design processes')")
        self.e('APPLICATION_PROTOCOL_DEFINITION',"'international standard'","'automotive_design'",'2000',self.app)
        self.pc=self.e('PRODUCT_CONTEXT',"''",self.app,"'mechanical'")
        self.dc=self.e('PRODUCT_DEFINITION_CONTEXT',"'part definition'",self.app,"'design'")
        mm=self.put('( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) )')
        angle=self.put('( NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.) )')
        solid=self.put('( NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT() )')
        tol=self.e('UNCERTAINTY_MEASURE_WITH_UNIT','LENGTH_MEASURE(1.E-6)',mm,"'distance_accuracy_value'","''")
        self.ctx=self.put(f"( GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT(({tol})) GLOBAL_UNIT_ASSIGNED_CONTEXT(({mm},{angle},{solid})) REPRESENTATION_CONTEXT('','3D') )")
        self.origin=self.axis((0,0,0),(0,0,1),(1,0,0))
    def put(self,line):
        self.i+=1; tag='#'+str(self.i)
        self.f.write(tag+'='+line+';\n')
        return tag
    def e(self,t,*a): return self.put(t+group(a))
    def pt(self,p): return self.e('CARTESIAN_POINT',"''",group(map(real,p)))
    def direct(self,d): return self.e('DIRECTION',"''",group(map(real,unit(d))))
    def vertex(self,p): return self.e('VERTEX_POINT',"''",self.pt(p))
    def axis(self,p,n,u): return self.e('AXIS2_PLACEMENT_3D',"''",self.pt(p),self.direct(n),self.direct(u))
    def circle(self,p,n,u,r): return self.e('CIRCLE',"''",self.axis(p,n,u),real(r))
    def line(self,p,t):
        vec=self.e('VECTOR',"''",self.direct(t),'1.')
        return self.e('LINE',"''",self.pt(p),vec)
    def edge(self,a,b,curve): return self.e('EDGE_CURVE',"''",a,b,curve,'.T.')
    def face(self,edges,surface,out=True):
        oe=[self.e('ORIENTED_EDGE',"''",'*','*',e,tf(w)) for e,w in edges]
        loop=self.e('EDGE_LOOP',"''",group(oe)); bound=self.e('FACE_OUTER_BOUND',"''",loop,'.T.')
        return self.e('ADVANCED_FACE',"''",group([bound]),surface,tf(out))
    def ring(self,p,t,u,r):
        v=unit(cross(t,u))
        offsets=[mul(d,r) for d in (u,v,mul(u,-1),mul(v,-1))]
        verts=[self.vertex(add(p,w)) for w in offsets]
        # Share the circle geometry across all four trim edges, each CCW about t.
        circ=self.circle(p,t,u,r)
        edges=[self.edge(verts[i],verts[(i+1)%4],circ) for i in range(4)]
        return offsets,verts,edges
    def rod(self,spans,r,label,occ):
        first=spans[0]; u=perp(first.t0); ring=self.ring(first.a,first.t0,u,r)
        plane=self.e("PLANE","''",self.axis(first.a,first.t0,u))
        faces=[self.face([(x,False) for x in reversed(ring[2])],plane,False)]
        for p in spans:
            nxt_u=u if p.n is None else unit(spin(u,p.n,p.angle))
            nxt=self.ring(p.b,p.t1,nxt_u,r); rails=[]
            if p.n is None:
                surf=self.e('CYLINDRICAL_SURFACE',"''",self.axis(p.a,p.t0,u),real(r))
            else:
                surf=self.e('TOROIDAL_SURFACE',"''",self.axis(p.center,p.n,unit(sub(p.a,p.center))),real(p.R),real(r))
            for i,offset in enumerate(ring[0]):
                v=add(p.a,offset)
                if p.n is None: curve=self.line(v,p.t0)
                else:
                    ctr=add(p.center,mul(p.n,dot(offset,p.n))); rv=sub(v,ctr)
                    curve=self.circle(ctr,p.n,unit(rv),norm(rv))
                rails.append(self.edge(ring[1][i],nxt[1][i],curve))
            for i in range(4):
                faces.append(self.face([(ring[2][i],True),(rails[(i+1)%4],True),(nxt[2][i],False),(rails[i],False)],surf))
            u,ring=nxt_u,nxt
        p=spans[-1]; plane=self.e('PLANE',"''",self.axis(p.b,p.t1,u))
        faces.append(self.face([(x,True) for x in ring[2]],plane))
        shell=self.e('CLOSED_SHELL',"''",group(faces))
        body=self.e('MANIFOLD_SOLID_BREP',string(label),shell)
        prod=self.e('PRODUCT',string(occ),string(label),"''",group([self.pc]))
        form=self.e('PRODUCT_DEFINITION_FORMATION',"''","''",prod)
        pd=self.e('PRODUCT_DEFINITION',"'design'","''",form,self.dc)
        pds=self.e('PRODUCT_DEFINITION_SHAPE',"''","''",pd)
        rep=self.e('ADVANCED_BREP_SHAPE_REPRESENTATION',string(label),group([self.origin,body]),self.ctx)
        self.e('SHAPE_DEFINITION_REPRESENTATION',pds,rep)
        self.e('PRODUCT_RELATED_PRODUCT_CATEGORY',"'part'","$",group([prod]))
    def end(self): self.f.write("ENDSEC;\nEND-ISO-10303-21;\n")
