"""Export mm rebar JSON from the bundled parser as separate exact STEP AP214 solids."""
import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path
from rebar_step_brep import Step
from rebar_sweep import checked, TOL

def _missing(context):
    return not isinstance(context,dict) or not isinstance(context.get("wcs_in_file_units"),list)

def _same_frame(a,b):
    if _missing(a) or _missing(b): return False
    am,bm=a["wcs_in_file_units"],b["wcs_in_file_units"]
    try:
        return len(am)==len(bm)==4 and all(len(x)==len(y)==4 and all(math.isclose(float(c),float(d),rel_tol=0.,abs_tol=1.e-10) for c,d in zip(x,y)) for x,y in zip(am,bm))
    except (ValueError,TypeError): return False

def export_step(document,destination,selected_indices=None,*,force=False):
    """Raise for no solids, invalid document/selection, invalid destination, incompatible frames.
    Otherwise return exported/skipped counts and per-row reasons. Does not modify input.
    """
    if not isinstance(document,dict) or document.get("format_version")!=1 or not isinstance(document.get("bars"),list):
        raise ValueError("expected parser v1 JSON with a bars array")
    frame=document.get("frame") or {}
    if frame.get("unit")!="mm" or frame.get("name")!="ifc_engineering": raise ValueError("unsupported or missing engineering frame (expected mm)")
    bars=document["bars"]
    idx=list(range(len(bars))) if selected_indices is None else sorted(set(selected_indices))
    if not idx or any(type(i) is not int or not 0<=i<len(bars) for i in idx): raise ValueError("empty or invalid bar selection")
    path=Path(destination)
    if path.suffix.lower() not in {'.step','.stp'}: raise ValueError("output must end with .stp or .step")
    if path.exists() and not force: raise FileExistsError(str(path))
    report=dict(exported=0,skipped=0,issues=[],unresolved_groups=len(document.get("unresolved_groups",[])))
    bases=frame.get("context_bases",{}); frames=set()
    with tempfile.NamedTemporaryFile('w',encoding='ascii',dir=path.parent,prefix='.rebar-',suffix='.tmp',delete=False) as f:
        temp=Path(f.name)
    try:
        with temp.open('w',encoding='ascii',newline='\n') as f:
            writer=Step(f)
            for i in idx:
                b=bars[i]
                try:
                    spans,r=checked(b)
                    geom=b.get('geometry_diameter_mm')
                    if geom is not None and (not isinstance(geom,(float,int)) or isinstance(geom,bool) or not math.isfinite(geom) or not math.isclose(geom,2*r,rel_tol=1.e-6,abs_tol=TOL)):
                        raise ValueError("nominal and geometry diameter conflict")
                    ctx=b.get('frame_context')
                    if not isinstance(ctx,int): raise ValueError("missing frame context")
                except (ValueError,TypeError,AttributeError,ArithmeticError,KeyError) as exc:
                    report["skipped"]+=1
                    report["issues"].append(dict(index=i,id=b.get("id") if isinstance(b,dict) else None,reason=str(exc)))
                    continue
                if frames and ctx not in frames and not all(_same_frame(bases.get(str(c)),bases.get(str(ctx))) for c in frames):
                    raise ValueError("multiple different or unknown frame contexts; export selections separately")
                frames.add(ctx)
                occ=str(b.get('id') or f'bar {i}')
                label=f"{b.get('name') or 'Bar'} | {occ}"
                writer.rod(spans,r,label,occ); report["exported"]+=1
            if not report["exported"]:
                from collections import Counter
                reasons=Counter(x["reason"] for x in report["issues"])
                raise ValueError("no exportable solids: "+'; '.join(f"{n} x {s}" for s,n in reasons.most_common(5)))
            writer.end()
        if force: os.replace(temp,path)
        else:
            # Linking guarantees no overwrite even if another writer races us.
            # FAT/network volumes may not support links: reserve path exclusively,
            # then replace only our own empty reservation.
            try: os.link(temp,path)
            except FileExistsError: raise
            except OSError:
                fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600); os.close(fd)
                try: os.replace(temp,path)
                except BaseException: path.unlink(missing_ok=True); raise
        return report
    finally: temp.unlink(missing_ok=True)

def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('input'); cli.add_argument('-o','--output',required=True)
    cli.add_argument('--bar-index',type=int,action='append',help='zero-based index in bars[]; repeatable')
    cli.add_argument('--name',help='exact bar name (case sensitive)')
    cli.add_argument('--force',action='store_true',help='replace an existing STEP')
    a=cli.parse_args(argv)
    try:
        if Path(a.input).resolve()==Path(a.output).resolve(): raise ValueError('input and output must differ')
        with open(a.input,encoding='utf-8-sig') as f: doc=json.load(f)
        sel=a.bar_index
        if a.name is not None:
            rows=doc["bars"]
            if sel is not None and any(not 0<=i<len(rows) for i in sel): raise ValueError("invalid bar index")
            sel=[i for i in (sel if sel is not None else range(len(rows))) if rows[i].get("name")==a.name]
        report=export_step(doc,a.output,sel,force=a.force)
        print(json.dumps(report,ensure_ascii=True))
        return 2 if report["skipped"] or report["unresolved_groups"] else 0
    except (OSError,ValueError,KeyError,TypeError) as e:
        print(f"STEP: {e}",file=sys.stderr);return 1
if __name__=="__main__": raise SystemExit(main())
