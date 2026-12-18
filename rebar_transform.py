"""IFC affine transforms in file length units (before the JSON unit conversion)."""
import math

import numpy as np
from ifcopenshell.util.placement import get_cartesiantransformationoperator3d


class TransformError(ValueError):
    """Placement cannot be resolved without guessing."""


def _vector(values, dim, label):
    try:
        result = np.asarray(values, dtype=float)
    except (ValueError, TypeError) as exc:
        raise TransformError(f"Invalid {label}") from exc
    if result.shape != (dim,) or not np.isfinite(result).all():
        raise TransformError(f"Expected {dim} finite values for {label}")
    return result


def _direction(entity, default):
    if entity is None:
        return np.asarray(default, dtype=float)
    result = _vector(entity.DirectionRatios, len(default), entity.is_a())
    norm = math.hypot(*result)
    if not math.isfinite(norm) or norm == 0:
        raise TransformError("Invalid zero or non-finite direction")
    return result / norm


def axis_matrix(axis):
    """Return a rigid axis placement; a 2D placement is lifted to z=0."""
    result = np.eye(4)
    if axis is None:
        raise TransformError("Missing axis placement")
    if axis.is_a("IfcAxis2Placement3D"):
        result[:3, 3] = _vector(axis.Location.Coordinates, 3, "axis location")
        z = _direction(axis.Axis, (0.0, 0.0, 1.0))
        default_x = (0.0, 1.0, 0.0) if abs(z[0]) > 1 - 1e-12 else (1.0, 0.0, 0.0)
        ref = _direction(axis.RefDirection, default_x)
        y = np.cross(z, ref)
        length = math.hypot(*y)
        if length < 1e-12:
            raise TransformError("Parallel placement axes")
        y /= length
        x = np.cross(y, z)
        result[:3, :3] = np.column_stack((x, y, z))
    elif axis.is_a("IfcAxis2Placement2D"):
        result[:2, 3] = _vector(axis.Location.Coordinates, 2, "axis location")
        x, y = _direction(axis.RefDirection, (1.0, 0.0))
        result[:2, :2] = ((x, -y), (y, x))
    else:
        raise TransformError(f"Unsupported axis placement {axis.is_a()}")
    return result


def root_context(context):
    """Return the top-level geometric representation context."""
    seen = set()
    while context is not None and context.is_a("IfcGeometricRepresentationSubContext"):
        if context.id() in seen:
            raise TransformError("Cyclic representation contexts")
        seen.add(context.id())
        context = context.ParentContext
    if context is None or not context.is_a("IfcGeometricRepresentationContext"):
        raise TransformError("Missing geometric representation context")
    return context


def product_matrix(product, context):
    """Resolve LocalPlacement into context-relative engineering coordinates.

    Coordinates are expressed in the representation's WCS basis, so the WCS
    matrix is not multiplied in again. MapConversion and TrueNorth do not
    affect this coordinate frame.
    """
    context = root_context(context)
    axis_matrix(context.WorldCoordinateSystem)  # Reject corrupt WCS.
    placement = product.ObjectPlacement
    chain = []
    seen = set()
    while placement is not None:
        if not placement.is_a("IfcLocalPlacement"):
            raise TransformError(f"Unsupported object placement {placement.is_a()}")
        if placement.id() in seen:
            raise TransformError("Cyclic object placement")
        seen.add(placement.id())
        chain.append(axis_matrix(placement.RelativePlacement))
        placement = placement.PlacementRelTo
    result = np.eye(4)
    for transform in reversed(chain):
        result = result @ transform
    if not np.isfinite(result).all():
        raise TransformError("Non-finite composed placement")
    return result


def mapped_matrix(mappeditem):
    """Resolve rigid 3D mapping in the same order as IfcOpenShell 0.8.5 OCCT."""
    source = mappeditem.MappingSource
    target = mappeditem.MappingTarget
    if source is None or target is None:
        raise TransformError("Incomplete mapped item")
    if not target.is_a("IfcCartesianTransformationOperator3D"):
        raise TransformError(f"Unsupported mapping operator {target.is_a()}")
    if not source.MappingOrigin or not source.MappingOrigin.is_a("IfcAxis2Placement3D"):
        raise TransformError("Expected 3D mapping origin")

    for scale in (target.Scale, getattr(target, "Scale2", None), getattr(target, "Scale3", None)):
        if scale is not None and (not math.isfinite(scale) or abs(scale - 1) > 1e-12):
            raise TransformError("Scaled representation maps are not supported")
    _vector(target.LocalOrigin.Coordinates, 3, "mapping target location")
    for direction, defaults in (
        (target.Axis1, (1.0, 0.0, 0.0)),
        (target.Axis2, (0.0, 1.0, 0.0)),
        (target.Axis3, (0.0, 0.0, 1.0)),
    ):
        _direction(direction, defaults)
    with np.errstate(divide="ignore", invalid="ignore"):
        result = get_cartesiantransformationoperator3d(target) @ axis_matrix(source.MappingOrigin)
    if not np.isfinite(result).all():
        raise TransformError("Non-finite mapping transformation")
    rotation = result[:3, :3]
    if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-10, rtol=0.0):
        raise TransformError("Non-orthogonal mapping transformation")
    if np.linalg.det(rotation) < 0:
        raise TransformError("Mirrored representation maps are not supported")
    return result


def apply(transform, point):
    """Apply a homogeneous transform to an XYZ point."""
    point = _vector(point, 3, "curve point")
    result = transform[:3, :3] @ point + transform[:3, 3]
    if not np.isfinite(result).all():
        raise TransformError("Non-finite transformed point")
    return tuple(map(float, result))
