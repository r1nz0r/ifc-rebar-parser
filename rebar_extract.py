"""Conservative decomposition of exported IFC bar occurrences."""
from collections import Counter
import math
from rebar_metadata import metadata, enrich, project_units, positive
from rebar_transform import product_matrix, mapped_matrix, apply, root_context
from rebar_extrusion import circular_extrusion
from rebar_curves import segments, swept_segments, axis_length_mm, ambiguous_unit_trim

BAD = (AttributeError, ValueError, TypeError, IndexError, KeyError, RuntimeError, OverflowError)
SCHEMAS = {"IFC2X3","IFC4"}


def rep_kind(rep): return str(rep.RepresentationIdentifier or "").lower()


def parse_rep(rep, transform, mpu, rad, mode, path, active, candidates, trouble):
    """Multiplicity is meaningful across separate shape mappings, not arbitrary solids."""
    if rep is None or rep.id() in active or len(active)>96:
        trouble(path,"INVALID_MAPPING","Missing, cyclic or excessively deep representation map"); return
    active=active|{rep.id()}
    items=tuple(rep.Items or ())
    if not items:
        trouble(path,"AXIS_NOT_EXPORTED","Empty representation");return
    if len(items)>1 and not all(x.is_a("IfcMappedItem") for x in items):
        trouble(path,"AMBIGUOUS_ITEMS","Multiple unmapped/mixed items may be pieces of one bar"); return
    for i,item in enumerate(items):
        loc=path+f"/{i}:#{item.id()}"
        if item.is_a("IfcMappedItem"):
            try:
                m=mapped_matrix(item)
                child=item.MappingSource.MappedRepresentation
                if root_context(rep.ContextOfItems).id()!=root_context(child.ContextOfItems).id():
                    raise ValueError("Mapping across different context roots")
                parse_rep(child,transform@m,mpu,rad,mode,loc,active,candidates,trouble)
            except BAD as exc: trouble(loc,"UNSUPPORTED_MAPPING",str(exc))
            continue
        if mode=="axis" and item.is_a("IfcGeometricCurveSet"):
            elems=item.Elements or ()
            if len(elems)!=1:
                trouble(loc,"AMBIGUOUS_ITEMS","Curve set does not establish one connected axis"); continue
            item=elems[0]; loc+=f"/#{item.id()}"
        is_sweep=(mode=="body" and item.is_a("IfcSweptDiskSolid"))
        is_extruded=(mode=="body" and item.is_a()=="IfcExtrudedAreaSolid" and
                     getattr(item,"SweptArea",None) and item.SweptArea.is_a()=="IfcCircleProfileDef")
        is_axis=(mode=="axis" and item.is_a("IfcCurve"))
        if not is_sweep and not is_axis and not is_extruded:
            trouble(loc,"AXIS_NOT_EXPORTED","Unsupported "+item.is_a());continue
        row={"occurrence_path":loc,"axis":None,"axis_source":None,"geometry_diameter_mm":None,
             "issues":[]}
        if is_sweep:
            radius=positive(item.Radius)
            row["geometry_diameter_mm"]=positive(2*radius*mpu) if radius else None
            row["axis_source"]=f"#{item.id()}.Directrix"
        elif is_extruded: row["axis_source"]=f"#{item.id()} (circular extrusion)"
        else: row["axis_source"]=f"#{item.id()} (Axis)"
        try:
            if is_sweep:
                if not radius or (item.InnerRadius is not None and not 0 <= item.InnerRadius < radius):
                    raise ValueError("Invalid sweep radius")
                local=swept_segments(item,rad)
                if ambiguous_unit_trim(item,rad):
                    row["issues"].append(("CHECK_SWEEP_LIMITS","Export gives (0,1) for a multi-span curve; verify the IFC trim against the authored bend"))
            elif is_extruded:
                local,diameter=circular_extrusion(item)
                row["geometry_diameter_mm"]=positive(diameter*mpu)
            else:
                local=segments(item,rad)
            lines=[]
            for piece in local:
                xyz=[tuple(value*mpu for value in apply(transform,point)) for point in piece]
                if not all(math.isfinite(v) for p in xyz for v in p): raise ValueError("Non-finite coordinates")
                seg={"kind":"line" if len(xyz)==2 else "arc","a":xyz[0],"b":xyz[-1]}
                if len(xyz)==3: seg["via"]=xyz[1]
                lines.append(seg)
            length=axis_length_mm([[s["a"],s["via"],s["b"]] if s["kind"]=="arc" else [s["a"],s["b"]] for s in lines])
            if not positive(length): raise ValueError("Non-finite or zero length")
            row["axis"]={"kind":"exact","segments":lines,"length_mm":length}
        except BAD as exc:
            row["issues"].append(("AXIS_UNSUPPORTED",str(exc)))
        candidates.append(row)


def inspect_file(model, list_properties=False):
    from rebar_metadata import property_objects
    from ifcopenshell.util.element import get_type
    reps=Counter(); fields=set()
    objects=model.by_type("IfcReinforcingBar")
    for bar in objects:
        for r in getattr(getattr(bar,"Representation",None),"Representations",()) or ():
            for item in r.Items or ():
                reps["/".join((str(r.RepresentationIdentifier or "-"),str(r.RepresentationType or "-"),item.is_a()))]+=1
        if list_properties:
            for owner in (bar,get_type(bar)):
                if owner is not None: fields.update(".".join((str(p),str(k))) for p,k in property_objects(owner))
    result={"ifc_schema":model.schema,"bar_objects":len(objects),"representations":dict(sorted(reps.items())),
            "reinforcing_mesh_objects":len(model.by_type("IfcReinforcingMesh")),
            "building_element_proxies_all_uses":len(model.by_type("IfcBuildingElementProxy")),
            "length_unit":project_units(model)}
    if list_properties: result["property_names"]=sorted(fields)
    return result


def extract(model, digest, name_prop=None, count_prop=None, diameter_prop=None):
    info=inspect_file(model)
    units=info["length_unit"]; mm=units["millimetres_per_unit"]; rad=units["radians_per_angle_unit"]
    bars=[]; unresolved=[]; sources=[]; diagnostics=[]; contexts={}
    frame={"name":"ifc_engineering","unit":"mm","axes":"XYZ relative to source representation context WCS",
           "map_conversion_applied":False,"context_bases":contexts}
    objects=sorted(model.by_type("IfcReinforcingBar"),key=lambda x:x.id())
    guids=Counter(b.GlobalId for b in objects if b.GlobalId)
    for b in objects:
        bid=b.id(); guid=b.GlobalId; base=f"#{bid}"
        def report(path,code,detail):
            diagnostics.append(dict(source_step=bid,occurrence_path=path,code=code,detail=detail))
        def group(path,code,detail):
            report(path,code,detail)
            unresolved.append(dict(source_step=bid,ifc_guid=guid,occurrence_path=path,reason=code,
                                   reported_count=src.get("reported_count")))
        src={"id":bid}; vals={}; warnings=[]
        try:
            src,vals=metadata(b,mm,name_prop,count_prop)
            warnings=enrich(b,src,vals,mm,diameter_prop,name_prop)
            if not guid: warnings.append(("MISSING_GUID","Source has no GlobalId; use STEP id within this file only"))
            if guid and guids[guid]>1: warnings.append(("DUPLICATE_GUID","Separate sources share a GlobalId; use STEP id within this file"))
            if not vals["name"]: warnings.append(("NAME_MISSING","Configured name not found" if name_prop else "Neither occurrence nor type has a Name"))
            if not vals["nominal_diameter_mm"]: warnings.append(("NOMINAL_DIAMETER_UNKNOWN","No unambiguous positive nominal diameter"))
            if (src["count_fields"] or count_prop) and not src["reported_count"]:
                warnings.append(("COUNT_UNKNOWN","Requested/reported group count missing, invalid or ambiguous"))
            count=src["reported_count"]
            reps=getattr(b.Representation,"Representations",()) or ()
            choices={key:[r for r in reps if rep_kind(r)==key] for key in ("body","axis")}
            mode="body" if choices["body"] else "axis"
            # Prefer the count-bearing Body. A single BRep with a single Axis can use its explicit axis.
            if (len(choices["body"])==len(choices["axis"])==1 and (count is None or count==1)):
                bitems=choices["body"][0].Items
                if len(bitems)==1 and (bitems[0].is_a("IfcManifoldSolidBrep") or bitems[0].is_a("IfcTessellatedItem")):
                    mode="axis"
            rr=choices[mode]
            candidates=[]; problems=[]
            if len(rr)!=1:
                problems.append((base,"AMBIGUOUS_REPRESENTATION" if rr else "AXIS_NOT_EXPORTED",
                                 "No unique Body or Axis representation"))
            else:
                r=rr[0]; ctx=root_context(r.ContextOfItems)
                key=str(ctx.id()); src["frame_context"]=ctx.id()
                from rebar_transform import axis_matrix
                contexts.setdefault(key,{"wcs_in_file_units":axis_matrix(ctx.WorldCoordinateSystem).tolist()})
                if ctx.CoordinateSpaceDimension!=3: raise ValueError("Only 3D model contexts supported")
                if b.ObjectPlacement is None: raise ValueError("Missing ObjectPlacement for represented product")
                parse_rep(r,product_matrix(b,r.ContextOfItems),mm,rad,mode,base+f"/#{r.id()}",set(),candidates,
                          lambda p,c,d:problems.append((p,c,d)))
            if count and count!=len(candidates):
                if not candidates and count==1 and len(problems)==1 and problems[0][1]=="AXIS_NOT_EXPORTED":
                    p,c,d=problems.pop()
                    candidates=[dict(occurrence_path=p,axis=None,axis_source=None,geometry_diameter_mm=None,issues=[(c,d)])]
                else:
                    # Contradictory multiplicity: no way to match shape fragments to physical rods.
                    group(base,"GROUP_COUNT_MISMATCH",f"Declared {count}, explicit candidates {len(candidates)}")
                    candidates=[]
                    for p,c,d in problems: report(p,c,d)
                    problems=[]
            for p,c,d in problems: group(p,c,d)
            for row in candidates:
                issues=warnings+row.pop("issues")
                for c,d in issues: report(row["occurrence_path"],c,d)
                bars.append(dict(id=row["occurrence_path"],source_step=bid,ifc_guid=guid,
                                 frame_context=src.get("frame_context"),**vals,**row,
                                 issues=[c for c,_ in issues],status="partial" if issues else "complete"))
            if not candidates:
                for c,d in warnings: report(base,c,d)
        except BAD as exc:
            group(base,"INVALID_SOURCE",str(exc))
        sources.append(src)
    if not info["bar_objects"]:
        diagnostics.append({"source_step":None,"occurrence_path":None,"code":"NO_BAR_OBJECTS",
                            "detail":"No IfcReinforcingBar entities; meshes/proxies are not individual bars"})
    summary={"bar_objects":info["bar_objects"],"bars":len(bars),"complete_bars":sum(b["status"]=="complete" for b in bars),
             "partial_bars":sum(b["status"]=="partial" for b in bars),
             "unresolved_groups":len(unresolved),"unresolved_source_objects":len({u["source_step"] for u in unresolved}),
             "issues_by_code":dict(sorted(Counter(x["code"] for x in diagnostics).items()))}
    return {"format_version":1,"tool_version":"1.0.0","status":"partial" if diagnostics else "complete",
            "source":{"ifc_schema":model.schema,"length_unit":units,"sha256":digest},
            "frame":frame,"profile":{"name_property":name_prop,"count_property":count_prop,"diameter_property":diameter_prop},
            "summary":summary,"inspection":info,"bars":bars,"sources":sources,
            "unresolved_groups":unresolved,"diagnostics":diagnostics}
