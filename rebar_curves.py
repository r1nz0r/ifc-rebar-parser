"""Decode supported IFC centerlines without tessellation or OCC."""
from dataclasses import dataclass
import math
from typing import Callable


class CurveError(ValueError):
    """The curve cannot be decoded without guessing."""


Point = tuple[float, float, float]
Segment = list[Point]


def _finite(value):
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise CurveError("expected finite number") from exc
    if not math.isfinite(value):
        raise CurveError("expected finite number")
    return value


def _xyz(values):
    value = tuple(_finite(v) for v in values)
    if len(value) == 2:
        return value + (0.0,)
    if len(value) != 3:
        raise CurveError("expected a 2D or 3D point")
    return value


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _mul(a, s):
    return tuple(x * s for x in a)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _unit(a):
    size = math.hypot(*a)
    if not size or not math.isfinite(size):
        raise CurveError("zero or invalid direction")
    return _mul(a, 1 / size)


def _tol(*points):
    return max(1e-10, 16 * max(math.ulp(x) for p in points for x in p))


def _close(a, b):
    return math.dist(a, b) <= _tol(a, b)


def _validate(segments):
    if not segments:
        raise CurveError("empty centerline")
    last = None
    for seg in segments:
        seg[:] = [_xyz(p) for p in seg]
        if last is not None and not _close(last, seg[0]):
            raise CurveError("discontinuous centerline")
        if _close(seg[0], seg[-1]):
            raise CurveError("coincident segment endpoints")
        if len(seg) == 3:
            u, v = _sub(seg[1], seg[0]), _sub(seg[2], seg[0])
            if (_close(seg[0], seg[1]) or _close(seg[1], seg[2])
                    or math.hypot(*_cross(_unit(u), _unit(v))) <= 1e-10):
                raise CurveError("degenerate arc")
        last = seg[-1]
    return segments


@dataclass
class _Piece:
    """Optional parameter width and evaluation on normalized domain [0,1]."""
    points: Segment
    width: float | None = None
    evaluate: Callable[[float], Point] | None = None

    def reversed(self):
        evaluator = None if self.evaluate is None else lambda u: self.evaluate(1 - u)
        return _Piece(list(reversed(self.points)), self.width, evaluator)

    def cut(self, a, b):
        if a == 0.0 and b == 1.0:
            return self.points.copy()
        if self.evaluate is None:
            raise CurveError("explicit trim on unsupported parameterization")
        return [self.evaluate(u) for u in ((a, b) if len(self.points) == 2 else (a, (a + b) / 2, b))]


def _line(a, b, width):
    def evaluate(u):
        if u == 0:
            return a
        if u == 1:
            return b
        return _add(a, _mul(_sub(b, a), u))
    return _Piece([a, b], width, evaluate)


def _ifc_point(entity):
    return _xyz(entity.Coordinates)


def _trim_parts(values):
    points, params = [], []
    for value in values:
        if value.is_a("IfcCartesianPoint"):
            points.append(_ifc_point(value))
        elif value.is_a("IfcParameterValue"):
            params.append(_finite(value.wrappedValue))
        else:
            raise CurveError("unsupported trim-point type")
    if len(points) > 1 or len(params) > 1 or not (points or params):
        raise CurveError("ambiguous trimming point")
    return (points[0] if points else None, params[0] if params else None)


def _basis_line(curve):
    origin = _ifc_point(curve.Pnt)
    delta = _mul(_unit(_xyz(curve.Dir.Orientation.DirectionRatios)), _finite(curve.Dir.Magnitude))
    if not math.hypot(*delta) or curve.Dir.Magnitude <= 0:
        raise CurveError("invalid IfcLine vector")
    return origin, delta


def _line_trim(origin, delta, spec):
    point, param = _trim_parts(spec)
    if param is None:
        size = math.hypot(*delta)
        param = _dot(_sub(point, origin), _unit(delta)) / size
    evaluated = _add(origin, _mul(delta, param))
    if point is not None and not _close(point, evaluated):
        # Exports commonly round coordinates a little.
        if math.dist(point, evaluated) > max(_tol(point, evaluated), 1e-8 * math.dist(point, origin)):
            raise CurveError("line trim does not lie on basis line")
    return evaluated, param


def _basis_circle(circle):
    position = circle.Position
    origin = _ifc_point(position.Location)
    ref = position.RefDirection
    x = _unit(_xyz(ref.DirectionRatios)) if ref is not None else (1.0, 0.0, 0.0)
    if position.is_a("IfcAxis2Placement3D"):
        axis = position.Axis
        z = _unit(_xyz(axis.DirectionRatios)) if axis is not None else (0.0, 0.0, 1.0)
        if ref is None and abs(_dot(x, z)) > 1 - 1e-8:
            x = (0.0, 1.0, 0.0)
        y = _unit(_cross(z, x))
        x = _unit(_cross(y, z))
    elif position.is_a("IfcAxis2Placement2D"):
        z = (0.0, 0.0, 1.0)
        y = _unit(_cross(z, x))
    else:
        raise CurveError(f"unsupported circle placement {position.is_a()}")
    radius = _finite(circle.Radius)
    if radius <= 0:
        raise CurveError("invalid circle radius")
    return origin, x, y, z, radius


def _circle_at(basis, angle):
    origin, x, y, _, radius = basis
    return _add(origin, _add(_mul(x, radius * math.cos(angle)), _mul(y, radius * math.sin(angle))))


def _circle_trim(basis, spec, angle_scale):
    origin, x, y, z, radius = basis
    point, param = _trim_parts(spec)
    if point is not None:
        delta = _sub(point, origin)
        in_x, in_y = _dot(delta, x), _dot(delta, y)
        tol = max(_tol(point, origin), radius * 1e-8)
        if abs(_dot(delta, z)) > tol or abs(math.hypot(in_x, in_y) - radius) > tol:
            raise CurveError("circle trim does not lie on basis circle")
        angle = math.atan2(in_y, in_x)
        if param is not None and angle_scale is not None:
            if math.dist(point, _circle_at(basis, param * angle_scale)) > tol:
                raise CurveError("conflicting circle trim points and parameters")
        return angle
    if angle_scale is None:
        raise CurveError("circle trim requires known IFC plane-angle unit")
    return _finite(param * angle_scale)


def _trimmed(curve, angle_scale):
    base = curve.BasisCurve
    sign = 1 if curve.SenseAgreement else -1
    if base.is_a("IfcLine"):
        origin, delta = _basis_line(base)
        a, t1 = _line_trim(origin, delta, curve.Trim1)
        b, t2 = _line_trim(origin, delta, curve.Trim2)
        width = sign * (t2 - t1)
        if width <= 0:
            raise CurveError("line trim orientation disagrees with trim order")
        return [_line(a, b, width)]
    if not base.is_a("IfcCircle"):
        raise CurveError(f"unsupported trimmed basis {base.is_a()}")
    basis = _basis_circle(base)
    a = _circle_trim(basis, curve.Trim1, angle_scale)
    b = _circle_trim(basis, curve.Trim2, angle_scale)
    span = ((b - a) * sign) % math.tau
    if min(span, math.tau - span) <= 1e-10:
        raise CurveError("coincident circle trims")

    def evaluate(u):
        return _circle_at(basis, a + u * span * sign)
    return [_Piece([evaluate(0), evaluate(0.5), evaluate(1)],
                   span / angle_scale if angle_scale is not None else None, evaluate)]


def _pieces(curve, angle_scale, visiting):
    if curve is None or not hasattr(curve, "is_a"):
        raise CurveError("missing centerline")
    if len(visiting) > 64 or curve.id() in visiting:
        raise CurveError("recursive composite curve")
    if curve.is_a("IfcPolyline"):
        points = [_ifc_point(p) for p in curve.Points]
        return [_line(p, q, 1.0) for p, q in zip(points, points[1:])]
    if curve.is_a("IfcIndexedPolyCurve"):
        points = [_xyz(p) for p in curve.Points.CoordList]
        if curve.SelfIntersect is True:
            raise CurveError("indexed centerline is explicitly self-intersecting")
        if curve.Segments is None:
            return [_line(p, q, None) for p, q in zip(points, points[1:])]
        result = []
        last_index = None
        for indices in curve.Segments:
            wrapped = indices.wrappedValue
            if (not wrapped or any(type(i) is not int or not (1 <= i <= len(points)) for i in wrapped)):
                raise CurveError("invalid curve point index")
            if last_index is not None and wrapped[0] != last_index:
                raise CurveError("curve index runs do not join")
            last_index = wrapped[-1]
            coords = [points[i - 1] for i in wrapped]
            if indices.is_a("IfcLineIndex") and len(coords) >= 2:
                result.extend(_line(p, q, None) for p, q in zip(coords, coords[1:]))
            elif indices.is_a("IfcArcIndex") and len(coords) == 3:
                result.append(_Piece(coords))
            else:
                raise CurveError(f"invalid indexed curve segment {indices.is_a()}")
        return result
    if curve.is_a("IfcCompositeCurve"):
        result = []
        next_visiting = visiting | {curve.id()}
        for wrapper in curve.Segments:
            if wrapper.is_a() != "IfcCompositeCurveSegment":
                raise CurveError(f"unsupported composite segment {wrapper.is_a()}")
            leaves = _pieces(wrapper.ParentCurve, angle_scale, next_visiting)
            if not leaves:
                raise CurveError("empty composite segment")
            if wrapper.SameSense:
                result.extend(leaves)
            else:
                result.extend(leaf.reversed() for leaf in reversed(leaves))
        return result
    if curve.is_a("IfcTrimmedCurve"):
        return _trimmed(curve, angle_scale)
    raise CurveError(f"unsupported centerline curve {curve.is_a()}")


def _angle_scale(value):
    if value is not None:
        value = _finite(value)
        if value <= 0:
            raise CurveError("invalid IFC plane-angle unit")
    return value


def segments(curve, angle_scale=None) -> list[Segment]:
    """Return analytic line/arc segments in local source length units.

    angle_scale is radians per project plane-angle unit, or None if unknown.
    """
    return _validate([piece.points.copy() for piece in _pieces(curve, _angle_scale(angle_scale), set())])


def swept_segments(solid, angle_scale=None) -> list[Segment]:
    """Decode sweep directrix, respecting explicit trim parameters."""
    if solid.is_a("IfcSweptDiskSolidPolygonal") and solid.FilletRadius is not None:
        # Positive fillets alter the centerline; polyline vertices alone would lie.
        if _finite(solid.FilletRadius) != 0:
            raise CurveError("unsupported polygonal sweep fillet")
    curve = solid.Directrix
    start, end = solid.StartParam, solid.EndParam
    if start is None and end is None:
        return segments(curve, angle_scale)
    angle_scale = _angle_scale(angle_scale)
    if curve is not None and curve.is_a("IfcLine"):
        if start is None or end is None:
            raise CurveError("unbounded line sweep requires both limits")
        a, b = _finite(start), _finite(end)
        if a >= b:
            raise CurveError("invalid line sweep trim interval")
        origin, delta = _basis_line(curve)
        return _validate([[_add(origin, _mul(delta, a)), _add(origin, _mul(delta, b))]])
    pieces = _pieces(curve, angle_scale, set())
    _validate([p.points.copy() for p in pieces])
    if not pieces or any(p.width is None for p in pieces):
        raise CurveError("explicit sweep trim on unknown parameter domain")
    total = sum(p.width for p in pieces)
    # Snap harmless roundoff at 0/full domain; reject out-of-range values.
    tolerance = 32 * math.ulp(total)
    start, end = 0.0 if start is None else _finite(start), total if end is None else _finite(end)
    if start < -tolerance or end > total + tolerance or start >= end:
        raise CurveError(f"invalid sweep trim interval; expected 0 ≤ start < end ≤ {total:g}")
    start, end = max(0.0, start), min(total, end)
    out, offset = [], 0.0
    for piece in pieces:
        after = offset + piece.width
        a, b = max(start, offset), min(end, after)
        if a < b:
            out.append(piece.cut((a - offset) / piece.width if a > offset else 0.0,
                                 (b - offset) / piece.width if b < after else 1.0))
        offset = after
    return _validate(out)


def ambiguous_unit_trim(solid, angle_scale=None) -> bool:
    """Identify a 0..1 trim that may be an exporter convention.

    Do not alter the spec-based extraction. This advisory does not claim that
    the exporter erred; callers should make the ambiguity visible.
    """
    if solid.StartParam != 0.0 or solid.EndParam != 1.0:
        return False
    curve = solid.Directrix
    if curve is None or not any(curve.is_a(name) for name in (
            "IfcPolyline", "IfcCompositeCurve", "IfcIndexedPolyCurve")):
        return False
    try:
        pieces = _pieces(curve, _angle_scale(angle_scale), set())
    except CurveError:
        return False  # The extraction diagnoses the more direct curve error.
    return len(pieces) > 1 or any(p.width is not None and p.width > 1.0 for p in pieces)


def axis_length_mm(path: list[Segment]) -> float:
    """Exact length for lines and three-point circular arcs in millimetres."""
    lengths = []
    for segment in path:
        if len(segment) == 2:
            lengths.append(math.dist(*segment))
            continue
        if len(segment) != 3:
            raise CurveError("invalid segment for length calculation")
        a, middle, b = segment
        u, v = _unit(_sub(a, middle)), _unit(_sub(b, middle))
        sine = math.hypot(*_cross(u, v))
        if not sine:
            raise CurveError("degenerate arc length")
        # Inscribed angle at middle is half the angle of the *opposite* arc.
        # atan2(sin(theta), -cos(theta)) computes pi-theta without cancellation.
        half_angle = math.atan2(sine, -_dot(u, v))
        lengths.append(math.dist(a, b) * (half_angle / sine))
    return _finite(math.fsum(lengths))
