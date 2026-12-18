"""Model and render-only tessellation for v1 rebar JSON; no IFC or CAD runtime."""
import json
import math
from pathlib import Path

import numpy as np


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def fmt(x):
    return f"{x:.8g}" if number(x) else "—"


def load_document(filename):
    with Path(filename).open(encoding="utf-8-sig") as stream:
        doc = json.load(stream)
    if not isinstance(doc, dict) or doc.get("format_version") != 1:
        raise ValueError("Нужен JSON версии 1 из команды rebar_ifc.py extract.")
    if not isinstance(doc.get("bars"), list) or not all(isinstance(b, dict) for b in doc["bars"]):
        raise ValueError("Нет массива записей bars[]. Отчёт inspect для просмотра не подходит.")
    if (doc.get("frame") or {}).get("unit") != "mm":
        raise ValueError("Единицы координат не заданы как mm. Масштаб не угадываем.")
    return doc


def xyz(v):
    if not isinstance(v, (list, tuple)) or len(v) != 3 or not all(number(t) for t in v):
        raise ValueError("Неверные XYZ")
    return np.asarray(v, dtype=float)


def polyline(segment):
    a, b = xyz(segment["a"]), xyz(segment["b"])
    if segment.get("kind") == "line" and np.linalg.norm(b - a) > 0:
        return np.array([a, b])
    if segment.get("kind") != "arc":
        raise ValueError("Неизвестный или вырожденный участок")
    v = xyz(segment["via"])
    u, w = v - a, b - a
    n = np.cross(u, w)
    norm = np.linalg.norm(n)
    if norm <= 1e-12 * np.linalg.norm(u) * np.linalg.norm(w):
        raise ValueError("Вырожденная дуга")
    center = a + (np.dot(u, u) * np.cross(w, n) + np.dot(w, w) * np.cross(n, u)) / (2 * norm**2)
    x = a - center
    y = np.cross(n / norm, x)
    def angle(p):
        return math.atan2(np.dot(p-center, y), np.dot(p-center, x)) % math.tau
    # Split exactly at the source via point, including arcs over 180 degrees.
    mid, end = angle(v), angle(b)
    if not 0 < mid < end:
        raise ValueError("Не удалось восстановить направление дуги")
    def sample(lo, hi):
        nel = max(1, math.ceil((hi-lo) / math.radians(7)))
        return np.linspace(lo, hi, nel + 1)
    t = np.r_[sample(0, mid)[:-1], sample(mid, end)]
    p = center + np.cos(t)[:, None]*x + np.sin(t)[:, None]*y
    p[0], p[-1] = a, b
    return p


def paths_for(bar):
    axis = bar.get("axis") or {}
    paths = []
    try:
        for seg in axis.get("segments", []):
            paths.append(polyline(seg))
    except (ValueError, KeyError, TypeError, ArithmeticError):
        return []  # never join fabricated gaps in a malformed record
    return paths


def segments_of(bar):
    return (bar.get("axis") or {}).get("segments") or []


def row_text(bar):
    axis = bar.get("axis") or {}
    return (str(bar.get("name") or "—"), fmt(bar.get("nominal_diameter_mm")),
            fmt(axis.get("length_mm")), "Полный" if bar.get("status") == "complete" else "Неполный",
            str(bar.get("source_step") or "—"))


def description(bar):
    lines = [str(bar.get("name") or "Без марки"),
             f"Номинальный Ø: {fmt(bar.get('nominal_diameter_mm'))} мм   •   Длина оси: {fmt((bar.get('axis') or {}).get('length_mm'))} мм",
             f"Источник IFC: #{bar.get('source_step')}   •   Контекст: {bar.get('frame_context')}",
             "ID стержня: " + str(bar.get("id") or "—"),
             "Замечания: " + (", ".join(map(str, bar.get("issues") or [])) or "нет"),
             "", "Участки оси (X; Y; Z), мм:"]
    for i, s in enumerate(segments_of(bar), 1):
        keys = ("a", "via", "b") if s.get("kind") == "arc" else ("a", "b")
        label = "Дуга" if s.get("kind") == "arc" else ("Прямая" if s.get("kind") == "line" else "?")
        lines.append(f"{i}. {label}  " + " → ".join("(" + "; ".join(fmt(x) for x in s.get(k, [])) + ")" for k in keys))
    if not segments_of(bar):
        lines.append("Ось не распознана.")
    return "\n".join(lines)


def tube_faces(paths, diameter, sides=14):
    """Approximate uncapped skin for selected preview only, NOT an export representation."""
    if not number(diameter) or diameter <= 0 or not paths:
        return []
    out = []
    phi = np.arange(sides) * (math.tau / sides)
    for path in paths:
        dirs = np.diff(path, axis=0)
        lens = np.linalg.norm(dirs, axis=1)
        if np.any(lens <= 1e-12):
            continue
        dirs = dirs / lens[:, None]
        tangents = np.vstack((dirs[0], dirs[:-1] + dirs[1:], dirs[-1]))
        normal = np.eye(3)[np.argmin(np.abs(dirs[0]))]
        rings = []
        for point, t in zip(path, tangents):
            if np.linalg.norm(t) < 1e-12: break
            t = t / np.linalg.norm(t)
            normal = normal - t * np.dot(t, normal)
            if np.linalg.norm(normal) < 1e-12: break
            normal /= np.linalg.norm(normal)
            bitangent = np.cross(t, normal)
            ring = point + 0.5 * diameter * (np.cos(phi)[:, None]*normal + np.sin(phi)[:, None]*bitangent)
            if rings:
                last = rings[-1]
                for n in range(sides):
                    k = (n+1) % sides
                    out.append([last[n], last[k], ring[k], ring[n]])
            rings.append(ring)
    return out
