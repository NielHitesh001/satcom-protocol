"""GUI catalog helpers delegating OMM loading & caching to orbit.py and scripts/fetch_tles.py."""

from __future__ import annotations

import math
import re
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import numpy as np
from scipy.spatial import cKDTree
from sgp4.api import SatrecArray, jday

from config import LinkParams
from links import LinkEdge, TopologySnapshot, elevation_deg, los_clear
from orbit import (
    WGS84_A,
    SatelliteState,
    ground_site_ecef,
    load_tles,
    teme_to_ecef,
)
from scripts.fetch_tles import CACHE_TTL_SECONDS, fetch_group_omm

CATALOG_DIR = Path(__file__).resolve().parents[1] / "data" / "tle"
GROUPS = ("starlink", "oneweb", "iridium-NEXT", "planet", "gps-ops", "stations", "active")
REFRESH_SECONDS = CACHE_TTL_SECONDS


def fetch_group(
    group: str,
    cache_dir: str | Path = CATALOG_DIR,
    timeout_s: float = 20.0,
    now_utc: datetime | None = None,
) -> Path:
    """Return a group snapshot via scripts.fetch_tles (2-hour cache), falling back to newest local file if offline."""
    if group not in GROUPS:
        raise ValueError(f"Unsupported catalog group: {group}")
    root = Path(cache_dir)
    root.mkdir(parents=True, exist_ok=True)
    current = now_utc or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    # Support legacy timestamped JSON snapshots if fresh within REFRESH_SECONDS
    json_snapshots = sorted(root.glob(f"{group}_*.json"), reverse=True)
    if json_snapshots:
        try:
            stamp = datetime.strptime(
                json_snapshots[0].stem.removeprefix(f"{group}_"),
                "%Y%m%dT%H%M%SZ",
            ).replace(tzinfo=timezone.utc)
            if (current - stamp).total_seconds() < REFRESH_SECONDS:
                return json_snapshots[0]
        except ValueError:
            pass

    try:
        return fetch_group_omm(
            group=group,
            cache_dir=root,
            timeout=timeout_s,
            now_utc=current,
        )
    except Exception as exc:
        local_candidates = sorted(
            list(root.glob(f"{group}*.csv")) + list(root.glob(f"{group}*.json")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if local_candidates:
            warnings.warn(
                f"CelesTrak unavailable ({exc}); using newest local {group} snapshot",
                RuntimeWarning,
                stacklevel=2,
            )
            return local_candidates[0]
        raise RuntimeError(f"Unable to fetch {group} and no local snapshot exists: {exc}") from exc


def load_catalog(
    paths: str | Path | Iterable[str | Path],
    *,
    altitude_km: tuple[float, float] = (0.0, 60_000.0),
    inclination_deg: tuple[float, float] = (0.0, 180.0),
    max_count: int = 500,
    name_regex: str = ".*",
    max_age_days: float = 14.0,
    now_utc: datetime | None = None,
) -> list[SatelliteState]:
    """Load OMM/TLE snapshots via orbit.load_tles and apply GUI orbital/name filters."""
    selected = [paths] if isinstance(paths, (str, Path)) else list(paths)
    current = now_utc or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    pattern = re.compile(name_regex, re.IGNORECASE)
    result: list[SatelliteState] = []
    seen: set[str] = set()
    limit = max(1, int(max_count))

    for path_value in selected:
        loaded = load_tles(path_value)
        for state in loaded.values():
            epoch = (
                state.epoch.replace(tzinfo=timezone.utc)
                if state.epoch.tzinfo is None
                else state.epoch.astimezone(timezone.utc)
            )
            age_days = (current - epoch).total_seconds() / 86400.0
            inclination = math.degrees(float(state.satrec.inclo))
            mean_motion_rev_day = float(state.satrec.no_kozai) * 720.0 / math.pi
            if mean_motion_rev_day <= 0:
                continue
            eccentricity = float(state.satrec.ecco)
            semi_major = (398600.8 / ((mean_motion_rev_day * 2.0 * math.pi / 86400.0) ** 2)) ** (1.0 / 3.0)
            perigee_alt = semi_major * (1.0 - eccentricity) - WGS84_A

            if age_days > 3.0:
                warnings.warn(
                    f"{state.name} element epoch is {age_days:.1f} days old",
                    RuntimeWarning,
                    stacklevel=2,
                )
            if age_days > max_age_days or not (altitude_km[0] <= perigee_alt <= altitude_km[1]):
                continue
            if (
                not (inclination_deg[0] <= inclination <= inclination_deg[1])
                or not pattern.search(state.name)
                or state.name in seen
            ):
                continue

            result.append(state)
            seen.add(state.name)
            if len(result) >= limit:
                return result
    return result


def propagate_vectorized(
    satellites: list[SatelliteState], at_utc: datetime
) -> tuple[dict[str, np.ndarray], list[str]]:
    """Propagate with SatrecArray and the existing TEME->ECEF conversion."""
    if at_utc.tzinfo is None:
        at_utc = at_utc.replace(tzinfo=timezone.utc)
    utc = at_utc.astimezone(timezone.utc)
    if not satellites:
        return {}, []
    jd, fr = jday(utc.year, utc.month, utc.day, utc.hour, utc.minute, utc.second + utc.microsecond * 1e-6)
    batch = SatrecArray([state.satrec for state in satellites])
    errors, positions_teme, _ = batch.sgp4(np.asarray([jd]), np.asarray([fr]))
    positions: dict[str, np.ndarray] = {}
    failed: list[str] = []
    for i, state in enumerate(satellites):
        position = np.asarray(positions_teme[i, 0], dtype=float)
        if int(errors[i, 0]) != 0 or not np.all(np.isfinite(position)):
            failed.append(state.name)
            continue
        ecef = teme_to_ecef(position, jd, fr)
        if not np.all(np.isfinite(ecef)):
            failed.append(state.name)
            continue
        positions[state.name] = ecef
    return positions, failed


def build_live_topology(
    positions: dict[str, np.ndarray],
    params: LinkParams,
    ground_sites: dict[str, tuple[float, float, float]] | None = None,
) -> TopologySnapshot:
    """Build current links with a KD-tree candidate search and simulator geometry rules."""
    valid = {
        name: np.asarray(pos, dtype=float)
        for name, pos in positions.items()
        if np.asarray(pos).shape == (3,)
        and np.all(np.isfinite(pos))
        and np.linalg.norm(pos) > WGS84_A
    }
    names = sorted(valid)
    edges: list[LinkEdge] = []
    adjacency: dict[str, set[str]] = {name: set() for name in names}
    if names:
        tree = cKDTree(np.stack([valid[name] for name in names]))
        for i, j in sorted(tree.query_pairs(params.max_range_km)):
            a, b = names[i], names[j]
            pa, pb = valid[a], valid[b]
            distance = float(np.linalg.norm(pb - pa))
            if distance <= params.max_range_km and los_clear(pa, pb, WGS84_A, params.min_grazing_altitude_km):
                edges.append(LinkEdge(a, b, distance / 299792.458, params.capacity_mbps, distance))
                adjacency[a].add(b)
                adjacency[b].add(a)
    for site_name, (lat, lon, alt) in (ground_sites or {}).items():
        site = ground_site_ecef(lat, lon, alt)
        adjacency.setdefault(site_name, set())
        for name in names:
            pos = valid[name]
            distance = float(np.linalg.norm(pos - site))
            if distance > params.max_range_km:
                continue
            elev = elevation_deg(pos, site)
            if elev > 0.0 and elev >= params.min_elevation_deg:
                edges.append(LinkEdge(site_name, name, distance / 299792.458, params.capacity_mbps, distance))
                adjacency[site_name].add(name)
                adjacency[name].add(site_name)
    index = {(min(edge.u, edge.v), max(edge.u, edge.v)): edge for edge in edges}
    return TopologySnapshot(0.0, edges, adjacency, index)


def connected_components(snapshot: TopologySnapshot) -> list[list[str]]:
    """Return deterministic connected components for a topology snapshot."""
    unseen = set(snapshot.adj)
    result: list[list[str]] = []
    while unseen:
        root = min(unseen)
        unseen.remove(root)
        stack = [root]
        component = []
        while stack:
            node = stack.pop()
            component.append(node)
            for neighbor in sorted(snapshot.adj.get(node, ()), reverse=True):
                if neighbor in unseen:
                    unseen.remove(neighbor)
                    stack.append(neighbor)
        result.append(sorted(component))
    return sorted(result, key=lambda row: (-len(row), row[0]))


def shortest_path(snapshot: TopologySnapshot, source: str, target: str) -> list[str]:
    """Return the current unweighted shortest route, or an empty list."""
    from collections import deque

    queue = deque([source])
    previous: dict[str, str | None] = {source: None}
    while queue:
        node = queue.popleft()
        if node == target:
            path = []
            while node is not None:
                path.append(node)
                node = previous[node]  # type: ignore[assignment]
            return list(reversed(path))
        for neighbor in sorted(snapshot.adj.get(node, ())):
            if neighbor not in previous:
                previous[neighbor] = node
                queue.append(neighbor)
    return []
