"""Average directional steel area per metre from the parser's v1 JSON (stdlib only).

Cells are square and half-open, in a plane fixed to an IFC engineering frame.
Neither the slab boundary nor its reinforcement layers are inferred.
"""
from collections import Counter
import math

MAX_CELLS = 250_000
MAX_SIDE = 25_000
MAX_INTERVALS = 4_000_000
MAX_SEGMENTS = 1_000_000
MAX_OVERLAP_CHECKS = 2_000_000
MAX_COORD_MM = 1e13
_PLANES = {"XY": (0, 1, 2), "XZ": (0, 2, 1), "YZ": (1, 2, 0)}
_AXES = {"X": 0, "U": 0, "Y": 1, "V": 1}


def _number(x):
    return type(x) in (float, int) and abs(x) <= MAX_COORD_MM and math.isfinite(x)


def _xyz(p):
    return isinstance(p, (tuple, list)) and len(p) == 3 and all(_number(v) for v in p)


def _snap(x, tolerance=0.):
    """Integer grid coordinates are exact up to floating point noise."""
    n = round(x)
    return float(n) if abs(x - n) <= max(tolerance, 2e-12, 4 * math.ulp(x)) else x


def _span(a, b):
    # A line sitting on a grid line belongs to the cell on its positive side;
    # the zero-length endpoint of a traversing line does not claim another cell.
    lo, hi = sorted((a, b))
    return math.floor(lo), max(math.floor(lo), math.ceil(hi) - 1)


def _overlaps(seg, other):
    """Positive-length coincidence on the same 3D support within 1e-6 mm."""
    a, b = seg
    c, d = other
    i = max(range(3), key=lambda k: abs(b[k] - a[k]))
    v = b[i] - a[i]
    if v == 0:
        return False
    if (min(max(a[i], b[i]), max(c[i], d[i]))
            - max(min(a[i], b[i]), min(c[i], d[i]))) <= 1e-6:
        return False
    for p in (c, d):
        t = (p[i] - a[i]) / v
        if any(abs((p[k] - a[k]) - t * (b[k] - a[k])) > 1e-6 for k in range(3)):
            return False
    return True


def _limits(bounds, cell):
    if bounds is None:
        return None
    if not isinstance(bounds, (tuple, list)) or len(bounds) != 4 or not all(_number(v) for v in bounds):
        raise ValueError("Границы: нужны четыре конечных координаты Umin,Vmin,Umax,Vmax (мм).")
    u0, v0, u1, v1 = bounds
    dims = [_snap((b - a) / cell) for a, b in ((u0, u1), (v0, v1))]
    if any(n <= 0 or n != round(n) for n in dims):
        raise ValueError("Ширина и высота области должны быть положительными и кратны шагу сетки.")
    return float(u0), float(v0), int(dims[0]), int(dims[1])


def _grid_size(nx, ny):
    if max(nx, ny) > MAX_SIDE or nx * ny > MAX_CELLS:
        raise ValueError("Слишком много ячеек. Увеличьте шаг или ограничьте область, марку и слой.")


def _window(x, y, dx, dy, nx, ny):
    """Parameter range inside the map; a parallel edge obeys half-open ownership."""
    lo, hi = 0., 1.
    for p, d, n in ((x, dx, nx), (y, dy, ny)):
        if d == 0:
            if not 0 <= p < n:
                return None
        else:
            t0, t1 = sorted((-p / d, (n - p) / d))
            lo, hi = max(lo, t0), min(hi, t1)
    return (lo, hi) if hi > lo else None


def _breakpoints(x, y, dx, dy, lo, hi):
    cuts = [lo, hi]
    for p, d in ((x, dx), (y, dy)):
        if d == 0:
            continue
        a, b = sorted((_snap(p + d * lo), _snap(p + d * hi)))
        cuts.extend(t for k in range(math.floor(a) + 1, math.ceil(b))
                    if lo < (t := (k - p) / d) < hi)
    cuts.sort()
    # Coalesce simultaneous crossings of two grid lines at corners. Tiny
    # roundoff intervals otherwise paint a neighbouring empty cell.
    clean = [lo]
    eps = 8 * math.ulp(1.)
    for t in cuts[1:-1]:
        if t - clean[-1] > eps and hi - t > eps:
            clean.append(t)
    return clean + [hi]


def _project(a, b, cs, sn):
    return math.fsum((a * cs, b * sn)), math.fsum((-a * sn, b * cs))


def _projection_error(a, b, cs, sn):
    """Conservative roundoff allowance in mm, not a geometric tolerance.

    Bound both multiply/sum roundoff and the resolution lost by rotating stored
    global coordinates, including when large products cancel near the origin.
    Axis-aligned permutations use exact signs/swaps and need no added allowance.
    """
    if cs == 0. or sn == 0.:
        return 0., 0.

    def error(c, s):
        return 2 * math.fsum((abs(c) * math.ulp(a), abs(s) * math.ulp(b),
                             abs(a) * math.ulp(c), abs(b) * math.ulp(s),
                             math.ulp(a * c), math.ulp(b * s)))

    return error(cs, sn), error(sn, cs)


def _extract(doc, context, name, z0, z1, axes, axis, cs, sn, slope, diag):
    """Filtering order: context+mark -> reliable identity/diameter/axis -> segments."""
    ids = Counter(b["id"] for b in doc["bars"] if isinstance(b, dict)
                  and isinstance(b.get("id"), str) and b["id"])
    spans = []
    norm = axes[2]
    segment_work = checks = 0
    for bar in doc["bars"]:
        if not isinstance(bar, dict):
            diag["bars_invalid_record"] += 1
            continue
        ctx = bar.get("frame_context")
        if type(ctx) is not int or ctx <= 0:
            diag["bars_context_unknown"] += 1
            continue
        if ctx != context:
            diag["bars_other_context"] += 1
            continue
        diag["bars_context"] += 1
        if name is not None and name != bar.get("name"):
            diag["bars_other_name"] += 1
            continue
        diag["bars_named"] += 1
        ident = bar.get("id")
        if not isinstance(ident, str) or not ident or ids[ident] != 1:
            diag["bars_ambiguous_id"] += 1
            continue
        if bar.get("status") != "complete" or bar.get("issues"):
            diag["bars_partial"] += 1
            continue
        diameter = bar.get("nominal_diameter_mm")
        if not _number(diameter) or diameter <= 0:
            diag["bars_bad_diameter"] += 1
            continue
        axisdata = bar.get("axis")
        if not isinstance(axisdata, dict) or axisdata.get("kind") != "exact":
            diag["bars_bad_axis"] += 1
            continue
        segments = axisdata.get("segments")
        if not isinstance(segments, list) or not segments:
            diag["bars_bad_axis"] += 1
            continue
        segment_work += len(segments)
        if segment_work > MAX_SEGMENTS:
            raise ValueError("Слишком много участков осей. Сузьте выборку по марке или контексту.")
        pending, relevant = [], []
        reason = None
        for seg in segments:
            if not isinstance(seg, dict) or not (_xyz(seg.get("a")) and _xyz(seg.get("b"))):
                reason = "bars_invalid_geometry"
                break
            a, b = seg["a"], seg["b"]
            kind = seg.get("kind")
            if kind == "arc" and _xyz(seg.get("via")):
                diag["segments_curved"] += 1
                continue
            if kind != "line":
                reason = "bars_invalid_geometry"
                break
            if max(a[norm], b[norm]) < z0 or min(a[norm], b[norm]) >= z1:
                diag["segments_outside_band"] += 1
                continue
            if abs(a[norm] - b[norm]) > 1e-5 or not (z0 <= min(a[norm], b[norm]) and max(a[norm], b[norm]) < z1):
                diag["segments_nonplanar"] += 1
                continue
            ax, ay = a[axes[0]], a[axes[1]]
            bx, by = b[axes[0]], b[axes[1]]
            pu, pv = _project(ax, ay, cs, sn)
            qu, qv = _project(bx, by, cs, sn)
            eu0, ev0 = _projection_error(ax, ay, cs, sn)
            eu1, ev1 = _projection_error(bx, by, cs, sn)
            # Project the displacement itself; don't subtract two large
            # projected endpoints to obtain the weighted longitudinal length.
            du, dv = _project(bx - ax, by - ay, cs, sn)
            lengths = (abs(du), abs(dv))
            errors = (eu0 + eu1, ev0 + ev1)
            axial, transverse = lengths[axis], lengths[1 - axis]
            if max(abs(du), abs(dv)) < 1e-7:
                diag["segments_degenerate"] += 1
                continue
            if axial <= 0 or transverse > slope * axial + max(1e-8, errors[1 - axis] + slope * errors[axis]):
                diag["segments_off_direction"] += 1
                continue
            if len(relevant) >= 1024:
                raise ValueError("Более 1024 подходящих отрезков в одном стержне; нужна проверка исходной оси.")
            checks += len(relevant)
            if checks > MAX_OVERLAP_CHECKS:
                raise ValueError("Слишком много проверок наложения внутри осей. Сузьте выборку по марке.")
            if any(_overlaps((a, b), old) for old in relevant):
                reason = "bars_self_overlap"
                break
            relevant.append((a, b))
            pending.append((pu, pv, qu, qv, eu0, ev0, eu1, ev1, axial,
                            math.pi / 4 * diameter ** 2, ident))
        if reason:
            diag[reason] += 1
        else:
            spans.extend(pending)
    return spans


def compute_field(document, *, context, z_min, z_max, direction="X", cell_mm=1000.,
                  angle_deg=0., tolerance_deg=1., name=None, bounds=None, plane="XY"):
    """Estimate cell-average actual steel area along near-aligned straight segments.

    Plane axes XY/XZ/YZ; positive angle rotates U towards second listed axis.
    X/U selects U, Y/V selects V. z_min,z_max are generic bounds [min,max)
    on the remaining engineering axis. Optional *name* matches exactly. Optional
    *bounds* are (Umin,Vmin,Umax,Vmax) in rotated coordinates, full cells only.
    None cells mean no qualifying data, not verified zeros. Distinct records
    for distinct bars are additive, including real laps. No CAD dependencies.
    """
    if not isinstance(document, dict) or type(document.get("format_version")) is not int or document["format_version"] != 1:
        raise ValueError("Нужен JSON версии 1 из команды rebar_ifc.py extract.")
    frame = document.get("frame")
    if not isinstance(frame, dict) or frame.get("unit") != "mm" or frame.get("name") != "ifc_engineering":
        raise ValueError("Нужны инженерные координаты IFC с явно заданными единицами mm.")
    bars = document.get("bars")
    if not isinstance(bars, list):
        raise ValueError("В JSON нет массива bars.")
    if type(context) is not int or context <= 0:
        raise ValueError("Укажите один положительный целочисленный ID контекста IFC.")
    if plane not in _PLANES or direction not in _AXES:
        raise ValueError("Плоскость: XY/XZ/YZ; направление: U/V (или X/Y в плоскости).")
    if not (_number(z_min) and _number(z_max) and z_min < z_max):
        raise ValueError("Для слоя нужны конечные границы: нижняя < верхней (мм).")
    if not _number(cell_mm) or not 1e-3 <= cell_mm <= 1e9:
        raise ValueError("Шаг сетки должен быть от 0,001 до 10⁹ мм.")
    if not _number(angle_deg) or not _number(tolerance_deg) or not 0 <= tolerance_deg <= 15:
        raise ValueError("Проверьте угол и допуск направления (от 0 до 15 градусов).")
    if name is not None and not isinstance(name, str):
        raise ValueError("Марка должна быть строкой.")
    region = _limits(bounds, cell_mm)
    if region:
        _grid_size(*region[2:])
    theta = math.radians(math.remainder(angle_deg, 360))
    cs, sn = [0. if abs(v) < 1e-15 else v for v in (math.cos(theta), math.sin(theta))]
    axis, axes = _AXES[direction], _PLANES[plane]
    diag = Counter(bars_total=len(bars), bars_context=0, bars_named=0, bars_contributing=0,
                   segments_contributing=0, cells_with_data=0, source_unresolved_groups=len(document.get("unresolved_groups") or []))
    spans = _extract(document, context, name, z_min, z_max, axes, axis, cs, sn,
                     math.tan(math.radians(tolerance_deg)), diag)
    if not spans:
        nonzero = ", ".join(f"{key}={v}" for key, v in diag.items() if v)
        raise ValueError("Нет пригодных отрезков: проверьте слой, направление, контекст и марки. " + nonzero)
    # First normalize about an explicit local grid origin if supplied; this also
    # avoids thousands of empty rows when a small ROI is far from the IFC origin.
    ou, ov = region[:2] if region else (0., 0.)
    def grid_coord(value, origin, error):
        q = (value - origin) / cell_mm
        tolerance = error / cell_mm
        if abs(q) > 1e12 or max(tolerance, 4 * math.ulp(q)) > 1e-3:
            raise ValueError("Шаг сетки слишком мал относительно точности координат. Увеличьте шаг.")
        return _snap(q, tolerance)
    ix0 = iy0 = math.inf
    ix1 = iy1 = -math.inf
    grid_spans = []
    for u, v, s, t, eu0, ev0, eu1, ev1, axial, area, ident in spans:
        x, y = grid_coord(u, ou, eu0), grid_coord(v, ov, ev0)
        h, k = grid_coord(s, ou, eu1), grid_coord(t, ov, ev1)
        lx, ux = _span(x, h)
        ly, uy = _span(y, k)
        ix0, ix1 = min(ix0, lx), max(ix1, ux)
        iy0, iy1 = min(iy0, ly), max(iy1, uy)
        grid_spans.append((x, y, h, k, area * axial * 10 / cell_mm ** 2, ident))
    if region:
        ix0 = iy0 = 0
        nx, ny = region[2:]
    else:
        nx, ny = ix1 - ix0 + 1, iy1 - iy0 + 1
    _grid_size(nx, ny)
    values = [[None] * nx for _ in range(ny)]
    seen = set()
    budget = 0
    for xx, yy, hh, kk, factor, ident in grid_spans:
        x, y = xx - ix0, yy - iy0
        dx, dy = hh - xx, kk - yy
        interval = _window(x, y, dx, dy, nx, ny)
        if not interval:
            diag["segments_outside_bounds"] += 1
            continue
        cuts = _breakpoints(x, y, dx, dy, *interval)
        budget += len(cuts)
        if budget > MAX_INTERVALS:
            raise ValueError("Превышен лимит пересечений сетки: увеличьте шаг или сузьте область.")
        added = False
        for a, b in zip(cuts, cuts[1:]):
            if b <= a:
                continue
            mid = (a + b) / 2
            i, j = math.floor(x + dx * mid), math.floor(y + dy * mid)
            if 0 <= i < nx and 0 <= j < ny:
                delta = (b - a) * factor
                if delta > 0:
                    if values[j][i] is None:
                        diag["cells_with_data"] += 1
                        values[j][i] = 0.
                    values[j][i] += delta
                    added = True
        if added:
            seen.add(ident)
            diag["segments_contributing"] += 1
    if not seen:
        raise ValueError("В указанной области сетки нет пригодных участков стержней.")
    diag["bars_contributing"] = len(seen)
    return dict(values=values, shape=[ny, nx], origin=[ou + ix0 * cell_mm, ov + iy0 * cell_mm],
                cell_mm=cell_mm, plane=plane, normal_axis="XYZ"[axes[2]], direction="XY"[axis],
                z_range=[z_min, z_max], context=context, angle_deg=angle_deg, tolerance_deg=tolerance_deg,
                name=name, unit="cm²/m", diagnostics=dict(diag))
