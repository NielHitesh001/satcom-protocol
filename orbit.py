"""
orbit.py – Load TLE snapshots and propagate positions with SGP4.

Inputs
------
- Path to a TLE file (3-line or 2-line format)
- Epoch / time grid for which positions are required
- Optional satellite name filter / max count

Outputs
-------
- Dictionary of satellite names -> Satrec objects
- Time series of ECEF positions (km) for each satellite
- Optional geodetic (lat, lon, alt) conversion

Assumptions
-----------
- TLEs are NORAD two-line element sets (with optional name line)
- Propagation uses the sgp4 library (Wertz / Vallado model)
- SGP4 output is TEME; converted to ECEF via GMST rotation about Z
- Positions returned in Earth-Centered Earth-Fixed (ECEF) km
"""

from __future__ import annotations

import json
import warnings
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Set, Tuple

import numpy as np
from sgp4.api import Satrec, jday
from sgp4.conveniences import sat_epoch_datetime
from sgp4.omm import initialize as omm_initialize, parse_csv as omm_parse_csv


# WGS-84 constants
WGS84_A = 6378.137          # km
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)

# Standard Space-Track / NORAD Alpha-5 alphabet (omits I and O)
_ALPHA5_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ"


@dataclass
class SatelliteState:
    name: str
    norad_id: int
    satrec: Satrec
    epoch: datetime


def parse_norad_id(raw: str | int) -> int:
    """Parse a standard 1–5 digit, 6-digit (1..999999), or Alpha-5 NORAD catalog ID."""
    if isinstance(raw, bool):
        raise ValueError(f"Invalid NORAD catalog ID: {raw!r}")
    if isinstance(raw, int):
        if 1 <= raw <= 999_999:
            return raw
        raise ValueError(f"NORAD catalog ID out of range: {raw!r}")
    token = str(raw).strip().upper()
    if not token:
        raise ValueError("Empty NORAD catalog ID")
    if token.isdigit():
        if len(token) > 6:
            raise ValueError(f"NORAD catalog ID too long: {raw!r}")
        value = int(token)
        if 1 <= value <= 999_999:
            return value
        raise ValueError(f"NORAD catalog ID out of range: {raw!r}")
    if len(token) == 5 and token[0] in _ALPHA5_ALPHABET and token[1:].isdigit():
        prefix = 10 + _ALPHA5_ALPHABET.index(token[0])
        return prefix * 10_000 + int(token[1:])
    raise ValueError(f"Invalid NORAD catalog ID: {raw!r}")


def canonical_norad_id(raw: str | int) -> str:
    """Return the canonical decimal string key for a NORAD catalog ID."""
    return str(parse_norad_id(raw))


def _build_name_filter(
    name_filter: Optional[List[str]],
) -> Tuple[Set[str], Set[str]]:
    if not name_filter:
        return set(), set()
    labels = {str(item).strip() for item in name_filter if str(item).strip()}
    ids: Set[str] = set()
    for item in labels:
        try:
            ids.add(canonical_norad_id(item))
        except ValueError:
            pass
    return ids, labels


def _looks_like_omm_csv(path: Path) -> bool:
    if path.suffix.lower() == ".json":
        return False
    if path.suffix.lower() == ".csv":
        return True
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                if stripped.startswith(("[", "{")):
                    return False
                upper = stripped.upper()
                return "NORAD_CAT_ID" in upper and "," in stripped
    except OSError:
        return False
    return False


def load_omm_csv(
    csv_path: str | Path,
    max_sats: Optional[int] = None,
    name_filter: Optional[List[str]] = None,
) -> Dict[str, SatelliteState]:
    """Load an OMM CSV file (e.g. CelesTrak FORMAT=csv) keyed by canonical NORAD ID."""
    path = Path(csv_path)
    filter_ids, filter_labels = _build_name_filter(name_filter)
    sats: Dict[str, SatelliteState] = {}

    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in omm_parse_csv(handle):
            if not row or not row.get("NORAD_CAT_ID"):
                continue
            try:
                norad = parse_norad_id(row["NORAD_CAT_ID"])
            except ValueError:
                continue
            key = str(norad)
            label = str(row.get("OBJECT_NAME") or f"SAT-{key}").strip() or f"SAT-{key}"
            if name_filter and key not in filter_ids and label not in filter_labels:
                continue

            try:
                raw_epoch = str(row["EPOCH"]).strip()
                dt = datetime.fromisoformat(raw_epoch.replace("Z", "+00:00"))
                epoch_utc = (
                    dt.replace(tzinfo=timezone.utc)
                    if dt.tzinfo is None
                    else dt.astimezone(timezone.utc)
                )
                omm_row = dict(row)
                omm_row["EPOCH"] = epoch_utc.replace(tzinfo=None).strftime(
                    "%Y-%m-%dT%H:%M:%S.%f"
                )
                # sgp4.omm.initialize calls int(NORAD_CAT_ID) and sgp4init rejects > 339999.
                omm_row["NORAD_CAT_ID"] = str(norad) if norad <= 339_999 else "0"
                sat = Satrec()
                omm_initialize(sat, omm_row)
            except (KeyError, TypeError, ValueError):
                continue

            sats[key] = SatelliteState(
                name=label,
                norad_id=norad,
                satrec=sat,
                epoch=epoch_utc,
            )
            if max_sats is not None and len(sats) >= max_sats:
                break

    return sats


def load_tles(
    tle_path: str | Path,
    max_sats: Optional[int] = None,
    name_filter: Optional[List[str]] = None,
) -> Dict[str, SatelliteState]:
    """
    Parse a TLE or OMM CSV file and return a dict of SatelliteState keyed by NORAD ID.

    Supports 3-line (name + L1 + L2) TLEs, pure 2-line TLEs, and OMM CSV files.
    """
    path = Path(tle_path)
    if path.suffix.lower() == ".json":
        records = json.loads(path.read_text(encoding="utf-8"))
        filter_ids, filter_labels = _build_name_filter(name_filter)
        sats: Dict[str, SatelliteState] = {}
        for record in records:
            if not isinstance(record, dict) or record.get("NORAD_CAT_ID") is None:
                continue
            try:
                norad = parse_norad_id(record["NORAD_CAT_ID"])
                key = str(norad)
                label = str(record.get("OBJECT_NAME") or f"SAT-{key}").strip() or f"SAT-{key}"
                if name_filter and key not in filter_ids and label not in filter_labels:
                    continue
                omm_row = {k: str(v) for k, v in record.items() if v is not None}
                raw_epoch = str(record["EPOCH"]).strip()
                dt = datetime.fromisoformat(raw_epoch.replace("Z", "+00:00"))
                epoch_utc = (
                    dt.replace(tzinfo=timezone.utc)
                    if dt.tzinfo is None
                    else dt.astimezone(timezone.utc)
                )
                omm_row["EPOCH"] = epoch_utc.replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M:%S.%f")
                omm_row["NORAD_CAT_ID"] = str(norad) if norad <= 339_999 else "0"
                sat = Satrec()
                omm_initialize(sat, omm_row)
                sats[key] = SatelliteState(name=label, norad_id=norad, satrec=sat, epoch=epoch_utc)
            except (KeyError, TypeError, ValueError):
                continue
            if max_sats is not None and len(sats) >= max_sats:
                break
        return sats
    if _looks_like_omm_csv(path):
        return load_omm_csv(path, max_sats=max_sats, name_filter=name_filter)

    lines = [
        ln.rstrip()
        for ln in path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    filter_ids, filter_labels = _build_name_filter(name_filter)

    sats: Dict[str, SatelliteState] = {}
    i = 0
    while i < len(lines):
        # Detect name line
        if not lines[i].startswith("1 ") and not lines[i].startswith("2 "):
            name = lines[i].strip()
            i += 1
        else:
            name = f"SAT-{len(sats)}"

        if i + 1 >= len(lines):
            break

        l1 = lines[i]
        l2 = lines[i + 1]
        i += 2

        if not (l1.startswith("1 ") and l2.startswith("2 ")):
            continue

        try:
            norad = parse_norad_id(l1[2:7].strip())
            sat = Satrec.twoline2rv(l1, l2)
        except Exception:
            continue

        key = str(norad)
        # Prefer a descriptive label if 2-line TLE had none
        if name.startswith("SAT-") and "STARLINK" in l1.upper():
            name = f"STARLINK-{key}"

        if name_filter and key not in filter_ids and name not in filter_labels:
            continue

        epoch = sat_epoch_datetime(sat)
        sats[key] = SatelliteState(name=name, norad_id=norad, satrec=sat, epoch=epoch)

        if max_sats is not None and len(sats) >= max_sats:
            break

    return sats


def read_fetch_time_utc(tle_path: str | Path) -> Optional[str]:
    """Read fetched_utc from sidecar .meta.json or leading TLE header comments."""
    path = Path(tle_path)
    meta_path = path.with_name(path.name + ".meta.json")
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            raw = meta.get("fetched_utc")
            if isinstance(raw, str) and raw.strip():
                dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
                dt_utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
                return dt_utc.isoformat()
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    if path.exists() and path.suffix.lower() != ".csv":
        try:
            with path.open("r", encoding="utf-8") as handle:
                for _ in range(10):
                    line = handle.readline()
                    if not line:
                        break
                    stripped = line.strip()
                    if not stripped.startswith("#"):
                        if stripped:
                            break
                        continue
                    if "fetched_utc:" in stripped:
                        raw = stripped.split("fetched_utc:", 1)[1].strip()
                        try:
                            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                            dt_utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
                            return dt_utc.isoformat()
                        except ValueError:
                            return raw
        except OSError:
            pass
    return None


def warn_stale_epochs(
    sats: Mapping[str, SatelliteState],
    reference_utc: datetime,
    max_age_days: float = 7.0,
) -> Optional[float]:
    """Warn if the oldest loaded element epoch is older than max_age_days relative to reference_utc."""
    if not sats:
        return None
    ref = (
        reference_utc.replace(tzinfo=timezone.utc)
        if reference_utc.tzinfo is None
        else reference_utc.astimezone(timezone.utc)
    )
    ages = []
    for state in sats.values():
        epoch = (
            state.epoch.replace(tzinfo=timezone.utc)
            if state.epoch.tzinfo is None
            else state.epoch.astimezone(timezone.utc)
        )
        ages.append((ref - epoch).total_seconds() / 86400.0)
    oldest = max(ages)
    if oldest > max_age_days:
        warnings.warn(
            f"Loaded orbital elements are up to {oldest:.1f} days old (> {max_age_days:g} days) "
            f"relative to simulation start {ref.isoformat()}",
            UserWarning,
            stacklevel=2,
        )
    return oldest


def gmst_rad(jd: float, fr: float = 0.0) -> float:
    """
    Greenwich Mean Sidereal Time (radians) from Julian date.

    Uses the IAU / Vallado polynomial. Sufficient for LEO link geometry
    (sub-arcminute for the epochs we care about).
    """
    T = ((jd - 2451545.0) + fr) / 36525.0
    # seconds of GMST
    gmst_sec = (
        67310.54841
        + (876600.0 * 3600.0 + 8640184.812866) * T
        + 0.093104 * T * T
        - 6.2e-6 * T * T * T
    )
    gmst_deg = (gmst_sec / 240.0) % 360.0
    return float(np.radians(gmst_deg))


def teme_to_ecef(r_teme: np.ndarray, jd: float, fr: float) -> np.ndarray:
    """
    Rotate a TEME position vector into ECEF by the GMST angle about Z.

    SGP4 returns True Equator Mean Equinox (TEME). Ground sites and
    elevation/LOS checks require Earth-fixed (ECEF) coordinates.
    Omitting this rotation produces position errors of thousands of km
    within a few hours and completely corrupts ground-satellite visibility.
    """
    theta = gmst_rad(jd, fr)
    c, s = np.cos(theta), np.sin(theta)
    x = c * r_teme[0] + s * r_teme[1]
    y = -s * r_teme[0] + c * r_teme[1]
    z = r_teme[2]
    return np.array([x, y, z], dtype=np.float64)


def _jd_fr_array(times_utc: List[datetime]) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Precompute Julian date, fraction, and GMST cosine/sine for all times."""
    n = len(times_utc)
    jd_arr = np.empty(n, dtype=np.float64)
    fr_arr = np.empty(n, dtype=np.float64)
    for i, t in enumerate(times_utc):
        jd, fr = jday(
            t.year, t.month, t.day,
            t.hour, t.minute, t.second + t.microsecond * 1e-6,
        )
        jd_arr[i] = jd
        fr_arr[i] = fr
    # Vectorized GMST
    T = ((jd_arr - 2451545.0) + fr_arr) / 36525.0
    gmst_sec = (
        67310.54841
        + (876600.0 * 3600.0 + 8640184.812866) * T
        + 0.093104 * T * T
        - 6.2e-6 * T * T * T
    )
    theta = np.radians((gmst_sec / 240.0) % 360.0)
    return jd_arr, fr_arr, theta


def propagate_positions(
    sats: Dict[str, SatelliteState],
    times_utc: List[datetime],
) -> Dict[str, np.ndarray]:
    """
    Propagate every satellite to the requested UTC times.

    Returns
    -------
    dict name -> (N, 3) array of ECEF positions in kilometres

    Notes
    -----
    SGP4 yields TEME; we convert to ECEF via GMST rotation so that
    ground-site geometry (elevation, LOS) is consistent.

    Julian dates and GMST angles are computed once for the time grid
    (vectorized), then applied per satellite.
    """
    n = len(times_utc)
    if n == 0:
        return {name: np.zeros((0, 3)) for name in sats}

    jd_arr, fr_arr, theta = _jd_fr_array(times_utc)
    cos_t = np.cos(theta)
    sin_t = np.sin(theta)

    result: Dict[str, np.ndarray] = {}
    for name, state in sats.items():
        pos = np.full((n, 3), np.nan, dtype=np.float64)
        for i in range(n):
            e, r, _v = state.satrec.sgp4(float(jd_arr[i]), float(fr_arr[i]))
            if e != 0:
                continue
            x_t, y_t, z_t = float(r[0]), float(r[1]), float(r[2])
            # TEME → ECEF: rotation about Z by GMST
            pos[i, 0] = cos_t[i] * x_t + sin_t[i] * y_t
            pos[i, 1] = -sin_t[i] * x_t + cos_t[i] * y_t
            pos[i, 2] = z_t
        result[name] = pos
    return result


def ecef_to_geodetic(x: float, y: float, z: float) -> Tuple[float, float, float]:
    """Convert ECEF (km) to geodetic lat (deg), lon (deg), alt (km)."""
    lon = np.degrees(np.arctan2(y, x))
    p = np.sqrt(x * x + y * y)
    lat = np.degrees(np.arctan2(z, p * (1.0 - WGS84_E2)))
    # Iterate once for better accuracy
    for _ in range(3):
        sin_lat = np.sin(np.radians(lat))
        N = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
        lat = np.degrees(np.arctan2(z + N * WGS84_E2 * sin_lat, p))
    sin_lat = np.sin(np.radians(lat))
    N = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    alt = p / np.cos(np.radians(lat)) - N
    return float(lat), float(lon), float(alt)


def ground_site_ecef(lat_deg: float, lon_deg: float, alt_m: float = 0.0) -> np.ndarray:
    """Return ECEF position (km) of a ground site."""
    lat = np.radians(lat_deg)
    lon = np.radians(lon_deg)
    alt_km = alt_m / 1000.0
    sin_lat, cos_lat = np.sin(lat), np.cos(lat)
    N = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    x = (N + alt_km) * cos_lat * np.cos(lon)
    y = (N + alt_km) * cos_lat * np.sin(lon)
    z = (N * (1.0 - WGS84_E2) + alt_km) * sin_lat
    return np.array([x, y, z], dtype=np.float64)
