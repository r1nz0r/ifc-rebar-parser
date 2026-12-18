"""Centerline of solid straight round bars represented by IFC extrusions."""
import math

from rebar_curves import CurveError
from rebar_transform import TransformError, apply, axis_matrix


def _positive(value, label):
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise CurveError(f"invalid extrusion {label}") from exc
    if not math.isfinite(value) or value <= 0:
        raise CurveError(f"invalid extrusion {label}")
    return value


def circular_extrusion(item):
    """Return one line and the geometric diameter in source length units."""
    if item.is_a() != "IfcExtrudedAreaSolid":
        raise CurveError(f"unsupported extrusion subtype {item.is_a()}")
    profile = item.SweptArea
    if (profile is None or profile.is_a() != "IfcCircleProfileDef"
            or profile.ProfileType != "AREA"):
        raise CurveError("extrusion must have a solid circular area profile")
    diameter = _positive(2 * _positive(profile.Radius, "radius"), "diameter")
    depth = _positive(item.Depth, "depth")

    direction = item.ExtrudedDirection
    ratios = tuple(direction.DirectionRatios) if direction is not None else ()
    if len(ratios) != 3 or not all(math.isfinite(x) for x in ratios):
        raise CurveError("invalid extrusion direction")
    length = math.hypot(*ratios)
    if not length or not math.isfinite(length):
        raise CurveError("invalid extrusion direction")
    if math.hypot(*ratios[:2]) / length > 1e-10:
        raise CurveError("oblique extrusion is not a right circular bar")
    sign = math.copysign(1, ratios[2])

    try:
        center = (0., 0., 0.) if profile.Position is None else apply(
            axis_matrix(profile.Position), (0., 0., 0.))
        if item.Position is None:
            start, end = center, (center[0], center[1], sign * depth)
        else:
            placement = axis_matrix(item.Position)
            start, end = apply(placement, center), apply(
                placement, (center[0], center[1], sign * depth))
    except TransformError as exc:
        raise CurveError(f"invalid extrusion placement: {exc}") from exc

    if start == end:
        raise CurveError("collapsed extrusion centerline")
    return [[start, end]], diameter
