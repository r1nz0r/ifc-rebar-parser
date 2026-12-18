"""Checked centreline geometry for a constant circular section; dimensions are mm."""
from dataclasses import dataclass
import math

TOL = 1.e-6
ANG_TOL = 2.e-8

def add(a,b): return tuple(x+y for x,y in zip(a,b))
def sub(a,b): return tuple(x-y for x,y in zip(a,b))
def mul(a,k): return tuple(x*k for x in a)
def dot(a,b): return sum(x*y for x,y in zip(a,b))
def cross(a,b): return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def norm(a): return math.hypot(*a)
def unit(a):
    s=norm(a)
    if not math.isfinite(s) or s<1.e-14: raise ValueError("degenerate direction")
    return mul(a,1/s)
def perp(t):
    seed=min(((1.,0.,0.),(0.,1.,0.),(0.,0.,1.)),key=lambda a:abs(dot(a,t)))
    return unit(cross(t,seed))
def spin(p,n,angle):
    co,si=math.cos(angle),math.sin(angle)
    return add(add(mul(p,co),mul(cross(n,p),si)),mul(n,dot(n,p)*(1-co)))

def xyz(v):
    if not isinstance(v,(tuple,list)) or len(v)!=3: raise ValueError("invalid XYZ point")
    if any(isinstance(k,bool) or not isinstance(k,(float,int)) or not math.isfinite(k) for k in v):
        raise ValueError("nonfinite/non-numeric XYZ")
    return tuple(map(float,v))

@dataclass(frozen=True)
class Span:
    a: tuple
    b: tuple
    t0: tuple
    t1: tuple
    length: float
    center: tuple | None=None
    n: tuple | None=None
    angle: float=0.
    R: float=0.

def span(s,r):
    a,b=xyz(s.get("a")),xyz(s.get("b"))
    ab=sub(b,a)
    if norm(ab)<TOL: raise ValueError("zero-length span or full circle without separate endpoints")
    if s.get("kind")=="line":
        t=unit(ab); return Span(a,b,t,t,norm(ab))
    if s.get("kind")!="arc": raise ValueError("unknown axis span")
    av=sub(xyz(s.get("via")),a)
    ns=cross(av,ab); n=unit(ns)
    if norm(ns)<TOL*max(norm(av),norm(ab)): raise ValueError("arc nearly collinear")
    # Circumcentre relative to A; solve R·av=|av|²/2 and R·ab=|ab|²/2.
    off=mul(add(mul(cross(ab,n),dot(av,av)),mul(cross(n,av),dot(ab,ab))),.5/norm(ns))
    C=add(a,off); R=norm(off)
    if not math.isfinite(R) or R<=r+TOL: raise ValueError("bend radius not greater than bar radius")
    start=unit(mul(off,-1)); end=unit(sub(b,C))
    theta=math.atan2(dot(n,cross(start,end)),dot(start,end))%(2*math.pi)
    if theta*R<TOL: raise ValueError("zero bend angle")
    return Span(a,b,cross(n,start),cross(n,end),theta*R,C,n,theta,R)

def _line_separation(p1,q1,p2,q2):
    # Closest distance between two finite 3D segments.
    d1,d2,w=sub(q1,p1),sub(q2,p2),sub(p1,p2)
    a,e,b,c,f=dot(d1,d1),dot(d2,d2),dot(d1,d2),dot(d1,w),dot(d2,w)
    clamp=lambda x:max(0.,min(1.,x))
    det=a*e-b*b
    s=clamp((b*f-c*e)/det) if det>1.e-14*a*e else 0.
    t=(b*s+f)/e
    if t<0.: t,s=0.,clamp(-c/a)
    if t>1.: t,s=1.,clamp((b-c)/a)
    return norm(add(w,sub(mul(d1,s),mul(d2,t))))

def _clearance(spans,r):
    """Conservative check of separated portions; arc chords have bounded sag.
    Nearby path portions (<pi*r intrinsic distance) are locally regular because
    accepted curvature is strictly <1/r. A close nonlocal pair is rejected.
    """
    if len(spans)==1: 
        p=spans[0]
        if p.center and p.angle>math.pi and norm(sub(p.a,p.b))<=2*r+TOL:
            raise ValueError("closed or nearly overlapping ends")
        return
    chords=[]; path=0.
    for p in spans:
        count=1 if p.center is None else max(2,math.ceil(p.angle/min(math.pi/12, 2*math.acos(max(-1.,min(.999999999999,1.-.01*r/p.R))))))
        if count>4096 or count+len(chords)>4096: raise ValueError("axis too complex for clearance check")
        last=p.a
        sag=p.R*(1-math.cos(p.angle/(2*count))) if p.center is not None else 0.
        for j in range(1,count+1):
            nxt=p.b if j==count else add(p.center,spin(sub(p.a,p.center),p.n,p.angle*j/count))
            chords.append((last,nxt,path+p.length*(j-1)/count,path+p.length*j/count,sag))
            last=nxt
        path+=p.length
    for i,(a,b,aa,bb,s0) in enumerate(chords):
        for c,d,cc,dd,s1 in chords[i+2:]:
            if dd-aa<math.pi*r: continue
            # Clip endpoints used in search to portions that could be non-local.
            # Clipping only squares away pairs provably too near in arc length.
            amin=dd-math.pi*r; cmin=aa+math.pi*r
            if amin<aa or dd<cmin: continue
            pb=add(a,mul(sub(b,a),min(1.,(amin-aa)/(bb-aa))))
            pc=add(c,mul(sub(d,c),max(0.,(cmin-cc)/(dd-cc))))
            if norm(sub(pb,a))<TOL or norm(sub(pc,d))<TOL: continue
            if _line_separation(a,pb,pc,d)<=2*r+s0+s1+TOL:
                # Chords spanning arbitrarily long straight lines might include
                # same-neighborhood pairs after independent clipping. Split those
                # intrinsic ranges until certified or conservatively reject.
                if _near_nonlocal(a,pb,aa,min(bb,amin),pc,d,max(cc,cmin),dd,math.pi*r,2*r+s0+s1+TOL,0):
                    raise ValueError("possible self-contact of nonadjacent parts of one bar")

def _near_nonlocal(a,b,aa,bb,c,d,cc,dd,gap,dist,level):
    if dd-aa<gap or _line_separation(a,b,c,d)>dist: return False
    if cc-bb>=gap or level>=24: return True
    if bb-aa>=dd-cc:
        h=mul(add(a,b),.5); k=(aa+bb)/2
        return _near_nonlocal(a,h,aa,k,c,d,cc,dd,gap,dist,level+1) or _near_nonlocal(h,b,k,bb,c,d,cc,dd,gap,dist,level+1)
    h=mul(add(c,d),.5); k=(cc+dd)/2
    return _near_nonlocal(a,b,aa,bb,c,h,cc,k,gap,dist,level+1) or _near_nonlocal(a,b,aa,bb,h,d,k,dd,gap,dist,level+1)

def checked(bar):
    if not isinstance(bar,dict) or bar.get("status")!="complete" or bar.get("issues"):
        raise ValueError("source bar is partial or flagged")
    d=bar.get("nominal_diameter_mm")
    if isinstance(d,bool) or not isinstance(d,(int,float)) or not math.isfinite(d) or d<=2*TOL:
        raise ValueError("nominal diameter missing or invalid")
    axis=bar.get("axis") or {}
    if axis.get("kind")!="exact" or not axis.get("segments"): raise ValueError("exact axis missing")
    spans=[span(s,d/2.) for s in axis["segments"]]
    for p,q in zip(spans,spans[1:]):
        if norm(sub(p.b,q.a))>TOL: raise ValueError("disconnected spans")
        if norm(sub(p.t1,q.t0))>ANG_TOL: raise ValueError("sharp/non-tangent join; bend radius unknown")
    saved=axis.get("length_mm")
    if not isinstance(saved,(float,int)) or not math.isfinite(saved) or not math.isclose(sum(p.length for p in spans),saved,rel_tol=2e-8,abs_tol=TOL):
        raise ValueError("declared and rebuilt axis lengths disagree")
    _clearance(spans,d/2.)
    return spans,d/2.
