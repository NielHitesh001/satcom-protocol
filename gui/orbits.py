"""Presentation-only orbit interpolation helpers for captured GUI snapshots."""

from __future__ import annotations

from typing import Any

import numpy as np


def slerp_positions(
    left: dict[str, tuple[float, ...]],
    right: dict[str, tuple[float, ...]],
    fraction: float,
    ground_sites: set[str] | None = None,
) -> dict[str, tuple[float, float, float]]:
    """Slerp satellite direction and interpolate radius; keep fixed sites fixed."""
    f = float(np.clip(fraction, 0.0, 1.0))
    ground = ground_sites or set()
    result: dict[str, tuple[float, float, float]] = {}
    for name in sorted(left.keys() & right.keys()):
        p0: np.ndarray = np.asarray(left[name], dtype=float)
        p1: np.ndarray = np.asarray(right[name], dtype=float)
        point: np.ndarray = p0
        if name in ground:
            point = p0
        else:
            r0, r1 = float(np.linalg.norm(p0)), float(np.linalg.norm(p1))
            if r0 <= 1e-9 or r1 <= 1e-9:
                point = p0 + f * (p1 - p0)
            else:
                u0, u1 = p0 / r0, p1 / r1
                dot = float(np.clip(np.dot(u0, u1), -1.0, 1.0))
                omega = float(np.arccos(dot))
                if omega < 1e-7:
                    direction = (1.0 - f) * u0 + f * u1
                    direction /= max(float(np.linalg.norm(direction)), 1e-9)
                elif abs(np.sin(omega)) < 1e-7:
                    axis = np.cross(u0, np.array([1.0, 0.0, 0.0]))
                    if np.linalg.norm(axis) < 1e-7:
                        axis = np.cross(u0, np.array([0.0, 1.0, 0.0]))
                    axis /= np.linalg.norm(axis)
                    direction = np.cos(np.pi * f) * u0 + np.sin(np.pi * f) * axis
                else:
                    direction = (np.sin((1.0 - f) * omega) * u0 + np.sin(f * omega) * u1) / np.sin(omega)
                direction /= max(float(np.linalg.norm(direction)), 1e-9)
                point = direction * (r0 + f * (r1 - r0))
        result[name] = (float(point[0]), float(point[1]), float(point[2]))
    return result


def snapshot_at(snapshots: list[dict[str, Any]], time_s: float) -> tuple[dict[str, Any], int, float]:
    """Interpolate display positions, keeping topology from the previous real snapshot."""
    if not snapshots:
        raise ValueError("At least one snapshot is required")
    t = float(time_s)
    left_index = max((i for i, snap in enumerate(snapshots) if float(snap["time_s"]) <= t), default=0)
    right_index = min(left_index + 1, len(snapshots) - 1)
    left, right = snapshots[left_index], snapshots[right_index]
    t0, t1 = float(left["time_s"]), float(right["time_s"])
    fraction = 0.0 if right_index == left_index or t1 <= t0 else (t - t0) / (t1 - t0)
    state = dict(left)
    state["time_s"] = t
    state["positions"] = slerp_positions(left["positions"], right["positions"], fraction, set(left.get("ground_sites", [])))
    state["display_interpolated"] = fraction > 1e-9
    return state, left_index, float(np.clip(fraction, 0.0, 1.0))


def snapshot_time_grid(snapshots: list[dict[str, Any]], subdivisions: int = 4) -> list[float]:
    """Return display times that add presentation-only interpolation frames."""
    if not snapshots:
        return []
    times = [float(snapshots[0]["time_s"])]
    count = max(1, int(subdivisions))
    for left, right in zip(snapshots, snapshots[1:]):
        t0, t1 = float(left["time_s"]), float(right["time_s"])
        times.extend(t0 + (t1 - t0) * i / count for i in range(1, count + 1))
    return times
