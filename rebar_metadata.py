"""IFC-semantic metadata; raw quantities are never implicitly treated as millimetres."""
import math
from ifcopenshell.util import element


def positive(v):
    try:
        n = float(v)
        return n if math.isfinite(n) and n > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


PREFIX = dict(EXA=1e18, PETA=1e15, TERA=1e12, GIGA=1e9, MEGA=1e6,
              KILO=1e3, HECTO=1e2, DECA=1e1, DECI=1e-1, CENTI=1e-2,
              MILLI=1e-3, MICRO=1e-6, NANO=1e-9, PICO=1e-12, FEMTO=1e-15, ATTO=1e-18)


def unit_factor(unit, kind, trail=()):
    if not unit or unit.id() in trail or getattr(unit, "UnitType", None) != kind:
        raise ValueError(f"Unknown, inconsistent or cyclic {kind}")
    if unit.is_a("IfcSIUnit"):
        if unit.Name != {"LENGTHUNIT":"METRE","PLANEANGLEUNIT":"RADIAN"}[kind]:
            raise ValueError(f"Unexpected {kind}: {unit.Name}")
        return PREFIX[unit.Prefix] if unit.Prefix else 1.0
    if unit.is_a("IfcConversionBasedUnit") and not getattr(unit, "ConversionOffset", 0):
        cf = unit.ConversionFactor
        mul = positive(cf.ValueComponent.wrappedValue)
        if mul is None:
            raise ValueError(f"Invalid conversion for {kind}")
        return mul * unit_factor(cf.UnitComponent, kind, (*trail, unit.id()))
    raise ValueError(f"Unsupported {kind}: {unit.is_a()}")


def project_units(model):
    projects = model.by_type("IfcProject")
    if len(projects) != 1 or not projects[0].UnitsInContext:
        raise ValueError("Expected one IfcProject with UnitsInContext; coordinates not exported")
    units = projects[0].UnitsInContext.Units
    length = [u for u in units if getattr(u, "UnitType", None) == "LENGTHUNIT"]
    if len(length) != 1:
        raise ValueError("Missing or ambiguous project LENGTHUNIT; coordinates not exported")
    lu = length[0]
    mm = unit_factor(lu, "LENGTHUNIT") * 1000
    if not positive(mm):
        raise ValueError("Invalid length unit")
    angles = [u for u in units if getattr(u, "UnitType", None) == "PLANEANGLEUNIT"]
    try:
        rad = unit_factor(angles[0], "PLANEANGLEUNIT") if len(angles) == 1 else None
    except ValueError:
        rad = None
    return {"name": getattr(lu, "Name", None), "prefix": getattr(lu, "Prefix", None),
            "millimetres_per_unit": mm, "radians_per_angle_unit": rad}


def safe(v):
    if v is None or isinstance(v,(str,bool,int)):
        return v
    if isinstance(v,float):
        return v if math.isfinite(v) else None
    if isinstance(v,dict):
        return {str(k):safe(val) for k,val in v.items()}
    if isinstance(v,(tuple,list)):
        return [safe(val) for val in v]
    if hasattr(v,"wrappedValue"):
        return safe(v.wrappedValue)
    if hasattr(v,"id"):
        return {"step_id":v.id(),"class":v.is_a()}
    return str(v)


def pick_name(bar, typ, maps, prop):
    if prop:
        p, k = prop
        for scope, ps in maps.items():
            value = ps.get(p,{}).get(k)
            if isinstance(value, (str,int)) and not isinstance(value,bool) and str(value).strip():
                return str(value).strip(), f"{scope}:{p}.{k}"
        return None, None
    for value, source in ((bar.Name, "occurrence.Name"), (getattr(typ,"Name",None),"type.Name")):
        if isinstance(value,str) and value.strip():
            return value.strip(),source
    return None,None


def metadata(bar, mm, name_prop, count_prop):
    typ = element.get_type(bar)
    members = {"occurrence":bar}
    if typ is not None:
        members["type"]=typ
    maps = {scope:safe(element.get_psets(obj,should_inherit=False)) for scope,obj in members.items()}
    name,ns=pick_name(bar,typ,maps,name_prop)
    ds=None; diameter=None
    for scope,obj in members.items():
        val=getattr(obj,"NominalDiameter",None)
        if val is not None:
            d=positive(val)
            diameter=positive(d*mm) if d else None
            ds=f"{scope}.NominalDiameter"
            break
    counts=[]
    if count_prop:
        p,k=count_prop
        for scope,ps in maps.items():
            if k in ps.get(p,{}):
                counts=[(f"{scope}:{p}.{k}",ps[p][k])]
                break
    else:
        for scope,ps in maps.items():
            # A count from an arbitrary field such as Quantity is NOT necessarily a group size.
            for p,d in ps.items():
                if isinstance(d,dict) and "NUMBER_OF_BARS_IN_GROUP" in d:
                    counts.append((f"{scope}:{p}.NUMBER_OF_BARS_IN_GROUP",d["NUMBER_OF_BARS_IN_GROUP"]))
            if counts: break
    count=None
    if counts:
        vals=[positive(v) if not isinstance(v,bool) else None for _,v in counts]
        if all(v is not None and v.is_integer() for v in vals) and len(set(vals))==1:
            count=int(vals[0])
    def attrs(obj):
        return {k:safe(v) for k,v in obj.get_info().items()
                if k not in {"id","type","Representation","ObjectPlacement","OwnerHistory","HasPropertySets","RepresentationMaps"}}
    src={"id":bar.id(),"ifc_class":bar.is_a(),"global_id":bar.GlobalId,
         "attributes":attrs(bar),"type_attributes":attrs(typ) if typ is not None else None,
         "property_sets":maps,"reported_count":count,"count_fields":dict(counts)}
    vals={"name":name,"name_source":ns,"nominal_diameter_mm":diameter,"diameter_source":ds}
    return src, vals


def property_objects(obj):
    """Index source properties/quantities; retain their STEP IDs, declared types and units."""
    if obj.is_a("IfcTypeObject"):
        definitions = obj.HasPropertySets or ()
    else:
        definitions = [r.RelatingPropertyDefinition for r in (getattr(obj, "IsDefinedBy", ()) or ())
                       if r.is_a("IfcRelDefinesByProperties")]
    out = {}
    for value in definitions:
        for ps in (value if isinstance(value, tuple) else (value,)):
            if ps is None: continue
            for field in (getattr(ps,"HasProperties",()) or getattr(ps,"Quantities",()) or ()):
                out.setdefault((ps.Name,field.Name),[]).append(field)
    return out


def field_origin(f):
    unit=getattr(f,"Unit",None)
    nominal=getattr(f,"NominalValue",None)
    return {"step":f.id(),"class":f.is_a(),
            "value_type":nominal.is_a() if nominal is not None else None,
            "unit":None if unit is None else {"step":unit.id(),"name":getattr(unit,"Name",None),
                                               "prefix":getattr(unit,"Prefix",None)}}


def enrich(bar, src, vals, mm, diameter_prop, name_prop):
    """Check optional, explicitly named length property and preserve field provenance."""
    candidates={}; warnings=[]
    typ=element.get_type(bar)
    for scope,obj in (("occurrence",bar),("type",typ)):
        if obj is None: continue
        d=positive(getattr(obj,"NominalDiameter",None))
        if d: candidates[scope+".NominalDiameter"]=d*mm
        index=property_objects(obj)
        src.setdefault("property_origins",{})[scope]={}
        for (p,k),fields in index.items():
            src["property_origins"][scope].setdefault(p, {})[k]=[field_origin(f) for f in fields]
        if name_prop and len(index.get(name_prop,()))>1 and vals["name_source"]==f"{scope}:{'.'.join(name_prop)}":
            vals.update(name=None,name_source=None)
            warnings.append(("AMBIGUOUS_NAME_PROPERTY", "Several fields have the requested name"))
        if diameter_prop and diameter_prop in index:
            values=index[diameter_prop]
            if len(values)!=1:
                warnings.append(("AMBIGUOUS_DIAMETER_PROPERTY","Several fields have this name")); continue
            f=values[0]; unit=getattr(f,"Unit",None); v=getattr(f,"NominalValue",None)
            if f.is_a("IfcQuantityLength"):
                raw=positive(f.LengthValue)
            elif v is not None and (v.is_a() in {"IfcLengthMeasure","IfcPositiveLengthMeasure","IfcNonNegativeLengthMeasure"}
                                    or (unit is not None and unit.UnitType=="LENGTHUNIT")):
                raw=positive(v.wrappedValue)
            else:
                raw=None
            try:
                scaled=positive(raw * (unit_factor(unit,"LENGTHUNIT")*1000 if unit else mm)) if raw else None
            except (ValueError,TypeError):
                scaled=None
            if scaled is None:
                warnings.append(("DIAMETER_PROPERTY_UNIT","Not a positive length with an identifiable unit"))
            else: candidates[f"{scope}:{'.'.join(diameter_prop)}"]=scaled
    src["diameter_candidates_mm"]=candidates
    if candidates:
        values=list(candidates.values())
        if not all(math.isclose(v,values[0],abs_tol=1e-6,rel_tol=1e-6) for v in values):
            warnings.append(("DIAMETER_CONFLICT","Nominal diameter sources disagree; see candidates"))
            vals.update(nominal_diameter_mm=None,diameter_source=None)
        elif vals["nominal_diameter_mm"] is None:
            k=next(iter(candidates)); vals.update(nominal_diameter_mm=candidates[k],diameter_source=k)
    return warnings
