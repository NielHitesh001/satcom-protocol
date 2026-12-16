"""Cached CelesTrak OMM catalog snapshots and live SGP4/link helpers."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.error import URLError
from urllib.request import Request, urlopen

import numpy as np
from scipy.spatial import cKDTree
from sgp4.api import Satrec, SatrecArray, jday
from sgp4.omm import initialize
from sgp4.conveniences import sat_epoch_datetime

from links import LinkEdge, TopologySnapshot, elevation_deg, los_clear
from orbit import WGS84_A, SatelliteState, ground_site_ecef, teme_to_ecef
from config import LinkParams

CATALOG_DIR = Path(__file__).resolve().parents[1] / "data" / "tle"
GROUPS = ("starlink", "oneweb", "iridium-NEXT", "planet", "gps-ops", "stations", "active")
BASE_URL = "https://celestrak.org/NORAD/elements/gp.php"
USER_AGENT = "satcom-protocol/1.0 (research GUI; cached GP data; contact: maintainers)"
REFRESH_SECONDS = 2 * 60 * 60


def _records(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Catalog snapshot is not a JSON list: {path}")
    return [item for item in data if isinstance(item, dict)]


def fetch_group(group: str, cache_dir: str | Path = CATALOG_DIR, timeout_s: float = 20.0) -> Path:
    """Return a group snapshot, fetching no more often than every two hours."""
    if group not in GROUPS:
        raise ValueError(f"Unsupported catalog group: {group}")
    root = Path(cache_dir)
    root.mkdir(parents=True, exist_ok=True)
    snapshots = sorted(root.glob(f"{group}_*.json"), reverse=True)
    now = datetime.now(timezone.utc)
    if snapshots:
        try:
            stamp = datetime.strptime(snapshots[0].stem.removeprefix(f"{group}_"), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            if (now - stamp).total_seconds() < REFRESH_SECONDS:
                return snapshots[0]
        except ValueError:
            pass
    url = f"{BASE_URL}?GROUP={group}&FORMAT=json"
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urlopen(request, timeout=timeout_s) as response:
                raw = response.read()
            records = json.loads(raw)
            if not isinstance(records, list) or not records:
                raise ValueError("CelesTrak returned an empty or invalid catalog")
            fetched = datetime.now(timezone.utc)
            filename = f"{group}_{fetched.strftime('%Y%m%dT%H%M%SZ')}.json"
            target = root / filename
            target.write_bytes(raw)
            manifest_path = root / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else []
            manifest.append({"group": group, "source_url": url, "fetched_utc": fetched.isoformat(), "count": len(records), "sha256": hashlib.sha256(raw).hexdigest(), "snapshot": filename})
            manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            return target
        except (URLError, TimeoutError, ValueError, OSError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(.4 * (2**attempt))
    if snapshots:
        warnings.warn(f"CelesTrak unavailable ({last_error}); using newest local {group} snapshot", RuntimeWarning, stacklevel=2)
        return snapshots[0]
    raise RuntimeError(f"Unable to fetch {group} and no local snapshot exists: {last_error}")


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
    """Load OMM snapshots into the repository's existing SGP4 state shape."""
    selected = [paths] if isinstance(paths, (str, Path)) else list(paths)
    current = now_utc or datetime.now(timezone.utc)
    pattern = re.compile(name_regex, re.IGNORECASE)
    result: list[SatelliteState] = []
    seen: set[str] = set()
    for path_value in selected:
        for row in _records(Path(path_value)):
            try:
                name = str(row.get("OBJECT_NAME", f"NORAD-{row['NORAD_CAT_ID']}"))
                epoch = datetime.fromisoformat(str(row["EPOCH"]).replace("Z", "+00:00"))
                epoch = (epoch.replace(tzinfo=timezone.utc) if epoch.tzinfo is None else epoch.astimezone(timezone.utc))
                age_days = (current - epoch).total_seconds() / 86400
                inclination = float(row["INCLINATION"])
                mean_motion = float(row["MEAN_MOTION"])
                eccentricity = float(row["ECCENTRICITY"])
                semi_major = (398600.8 / ((mean_motion * 2 * math.pi / 86400) ** 2)) ** (1 / 3)
                perigee_alt = semi_major * (1 - eccentricity) - WGS84_A
                if age_days > 3:
                    warnings.warn(f"{name} element epoch is {age_days:.1f} days old", RuntimeWarning, stacklevel=2)
                if age_days > max_age_days or not (altitude_km[0] <= perigee_alt <= altitude_km[1]):
                    continue
                if not (inclination_deg[0] <= inclination <= inclination_deg[1]) or not pattern.search(name) or name in seen:
                    continue
                sat = Satrec()
                initialize(sat, row)
                result.append(SatelliteState(name, int(row["NORAD_CAT_ID"]), sat, sat_epoch_datetime(sat)))
                seen.add(name)
                if len(result) >= max(1, int(max_count)):
                    return result
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
    return result


def propagate_vectorized(satellites: list[SatelliteState], at_utc: datetime) -> tuple[dict[str, np.ndarray], list[str]]:
    """Propagate with SatrecArray and the existing TEME→ECEF conversion."""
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
    positions: dict[str, np.ndarray], params: LinkParams, ground_sites: dict[str, tuple[float, float, float]] | None = None,
) -> TopologySnapshot:
    """Build current links with a KD-tree candidate search and simulator geometry rules."""
    valid = {name: np.asarray(pos, dtype=float) for name, pos in positions.items() if np.asarray(pos).shape == (3,) and np.all(np.isfinite(pos)) and np.linalg.norm(pos) > WGS84_A}
    names = sorted(valid)
    edges: list[LinkEdge] = []
    adjacency: dict[str, set[str]] = {name: set() for name in names}
    if names:
        tree = cKDTree(np.stack([valid[name] for name in names]))
        for i, j in sorted(tree.query_pairs(params.max_range_km)):
            a, b = names[i], names[j]
            pa, pb = valid[a], valid[b]
            distance = float(np.linalg.norm(pb - pa))
            if distance <= params.max_range_km and los_clear(pa, pb):
                edges.append(LinkEdge(a, b, distance / 299792.458, params.capacity_mbps, distance))
                adjacency[a].add(b)
                adjacency[b].add(a)
    for site_name, (lat, lon, alt) in (ground_sites or {}).items():
        site = ground_site_ecef(lat, lon, alt)
        adjacency.setdefault(site_name, set())
        for name in names:
            pos = valid[name]
            distance = float(np.linalg.norm(pos - site))
            if distance <= params.max_range_km and elevation_deg(pos, site) >= params.min_elevation_deg and los_clear(site, pos):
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
