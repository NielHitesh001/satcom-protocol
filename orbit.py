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
    source: str = "synthetic"
    object_id: str = ""


def element_age_hours(epoch: datetime, reference_utc: datetime) -> float:
    """Return age of an orbital element epoch in hours relative to reference_utc."""
    ep = epoch.replace(tzinfo=timezone.utc) if epoch.tzinfo is None else epoch.astimezone(timezone.utc)
    ref = (
        reference_utc.replace(tzinfo=timezone.utc)
        if reference_utc.tzinfo is None
        else reference_utc.astimezone(timezone.utc)
    )
    return max(0.0, (ref - ep).total_seconds() / 3600.0)


def element_freshness(age_hours: float, stale_threshold_hours: float = 72.0) -> str:
    """Classify element freshness ('fresh' or 'stale') against stale_threshold_hours."""
    return "stale" if age_hours > stale_threshold_hours else "fresh"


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


def _looks_like_omm_json(path: Path) -> bool:
    if path.suffix.lower() == ".json":
        return True
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                return stripped.startswith("[")
    except OSError:
        return False
    return False


def _read_source_metadata(tle_path: Path) -> Optional[str]:
    meta_path = tle_path.with_name(tle_path.name + ".meta.json")
    if not meta_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        raw = meta.get("source")
        if isinstance(raw, str) and raw.strip():
            return raw.strip().lower()
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    return None


def _normalize_omm_json_row(row: Mapping[str, object]) -> Optional[Tuple[str, SatelliteState]]:
    raw_id = row.get("NORAD_CAT_ID")
    raw_epoch = row.get("EPOCH")
    if raw_id is None or not raw_epoch:
        return None
    try:
        norad = parse_norad_id(raw_id)  # type: ignore[arg-type]
    except ValueError:
        return None
    key = str(norad)
    label = str(row.get("OBJECT_NAME") or f"SAT-{key}").strip() or f"SAT-{key}"
    object_id = str(row.get("OBJECT_ID") or "0000-000A").strip() or "0000-000A"

    try:
        dt = datetime.fromisoformat(str(raw_epoch).strip().replace("Z", "+00:00"))
        epoch_utc = (
            dt.replace(tzinfo=timezone.utc)
            if dt.tzinfo is None
            else dt.astimezone(timezone.utc)
        )
        omm_row: Dict[str, str] = {
            "OBJECT_NAME": label,
            "OBJECT_ID": object_id,
            "EPOCH": epoch_utc.replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M:%S.%f"),
            "MEAN_MOTION": str(row["MEAN_MOTION"]),
            "ECCENTRICITY": str(row["ECCENTRICITY"]),
            "INCLINATION": str(row["INCLINATION"]),
            "RA_OF_ASC_NODE": str(row["RA_OF_ASC_NODE"]),
            "ARG_OF_PERICENTER": str(row["ARG_OF_PERICENTER"]),
            "MEAN_ANOMALY": str(row["MEAN_ANOMALY"]),
            "EPHEMERIS_TYPE": str(row.get("EPHEMERIS_TYPE") if row.get("EPHEMERIS_TYPE") is not None else 0),
            "CLASSIFICATION_TYPE": str(row.get("CLASSIFICATION_TYPE") or "U"),
            # sgp4.omm.initialize calls int(NORAD_CAT_ID) and sgp4init rejects > 339999.
            "NORAD_CAT_ID": str(norad) if norad <= 339_999 else "0",
            "ELEMENT_SET_NO": str(row.get("ELEMENT_SET_NO") if row.get("ELEMENT_SET_NO") is not None else 999),
            "REV_AT_EPOCH": str(row.get("REV_AT_EPOCH") if row.get("REV_AT_EPOCH") is not None else 0),
            "BSTAR": str(row.get("BSTAR") if row.get("BSTAR") is not None else 0.0),
            "MEAN_MOTION_DOT": str(row.get("MEAN_MOTION_DOT") if row.get("MEAN_MOTION_DOT") is not None else 0.0),
            "MEAN_MOTION_DDOT": str(row.get("MEAN_MOTION_DDOT") if row.get("MEAN_MOTION_DDOT") is not None else 0.0),
        }
        sat = Satrec()
        omm_initialize(sat, omm_row)
    except (KeyError, TypeError, ValueError):
        return None

    return key, SatelliteState(
        name=label,
        norad_id=norad,
        satrec=sat,
        epoch=epoch_utc,
        source="synthetic",
        object_id=object_id,
    )


def load_omm_json(
    json_path: str | Path,
    max_sats: Optional[int] = None,
    name_filter: Optional[List[str]] = None,
    *,
    source: Optional[str] = None,
    sample_evenly: bool = False,
) -> Dict[str, SatelliteState]:
    """Load an OMM JSON file (e.g. CelesTrak FORMAT=json or Space-Track GP JSON)."""
    path = Path(json_path)
    resolved_source = (source or _read_source_metadata(path) or "celestrak").strip().lower()
    filter_ids, filter_labels = _build_name_filter(name_filter)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"Expected JSON array of OMM records in {path}")

    candidates: List[Mapping[str, object]] = []
    for row in payload:
        if not isinstance(row, dict) or row.get("NORAD_CAT_ID") is None:
            continue
        if name_filter:
            try:
                key = canonical_norad_id(row["NORAD_CAT_ID"])
            except ValueError:
                continue
            label = str(row.get("OBJECT_NAME") or f"SAT-{key}").strip() or f"SAT-{key}"
            if key not in filter_ids and label not in filter_labels:
                continue
        candidates.append(row)

    if (
        sample_evenly
        and max_sats is not None
        and not name_filter
        and len(candidates) > max_sats
    ):
        indices = np.unique(np.linspace(0, len(candidates) - 1, max_sats, dtype=int))
        chosen = [candidates[int(idx)] for idx in indices]
    else:
        chosen = candidates

    sats: Dict[str, SatelliteState] = {}
    for row in chosen:
        parsed = _normalize_omm_json_row(row)
        if parsed is None:
            continue
        key, state = parsed
        state.source = resolved_source
        sats[key] = state
        if max_sats is not None and len(sats) >= max_sats:
            break

    return sats


def load_omm_csv(
    csv_path: str | Path,
    max_sats: Optional[int] = None,
    name_filter: Optional[List[str]] = None,
    *,
    source: Optional[str] = None,
) -> Dict[str, SatelliteState]:
    """Load an OMM CSV file (e.g. CelesTrak FORMAT=csv) keyed by canonical NORAD ID."""
    path = Path(csv_path)
    resolved_source = (source or _read_source_metadata(path) or "celestrak").strip().lower()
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
                source=resolved_source,
                object_id=str(row.get("OBJECT_ID") or "").strip(),
            )
            if max_sats is not None and len(sats) >= max_sats:
                break

    return sats


def load_tles(
    tle_path: str | Path,
    max_sats: Optional[int] = None,
    name_filter: Optional[List[str]] = None,
    *,
    source: Optional[str] = None,
    sample_evenly: bool = False,
) -> Dict[str, SatelliteState]:
    """
    Parse a TLE, OMM CSV, or OMM JSON file and return SatelliteState keyed by NORAD ID.

    Supports 3-line (name + L1 + L2) TLEs, pure 2-line TLEs, OMM CSV, and OMM JSON files.
    """
    path = Path(tle_path)
    if _looks_like_omm_json(path):
        return load_omm_json(
            path,
            max_sats=max_sats,
            name_filter=name_filter,
            source=source,
            sample_evenly=sample_evenly,
        )
    if _looks_like_omm_csv(path):
        return load_omm_csv(path, max_sats=max_sats, name_filter=name_filter, source=source)

    resolved_source = (source or _read_source_metadata(path) or "synthetic").strip().lower()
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
        sats[key] = SatelliteState(
            name=name,
            norad_id=norad,
            satrec=sat,
            epoch=epoch,
            source=resolved_source,
        )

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


def _teme_to_itrs_matrices(times_utc: List[datetime], jd_arr: np.ndarray, fr_arr: np.ndarray) -> np.ndarray:
    """
    Compute Vallado (2006) / IAU TEME -> ITRS rotation matrices for each UTC time.

    Uses Astropy + ERFA (gmst82 + polar motion pom00 + c2tcio) offline without
    network IERS downloads. Falls back to ERFA GMST82 Z-rotation if Astropy is
    not installed.
    """
    n = len(times_utc)
    try:
        import erfa  # type: ignore[import-untyped]
        from astropy.coordinates.builtin_frames.utils import get_jd12, get_polar_motion  # type: ignore[import-untyped]
        from astropy.time import Time  # type: ignore[import-untyped]
        from astropy.utils import iers  # type: ignore[import-untyped]

        iso_times = [
            (
                t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)
            ).replace(tzinfo=None).isoformat()
            for t in times_utc
        ]
        with warnings.catch_warnings(), iers.conf.set_temp("auto_download", False), iers.conf.set_temp("auto_max_age", None):
            warnings.simplefilter("ignore")
            ts = Time(iso_times, scale="utc")
            gst = erfa.gmst82(*get_jd12(ts, "ut1"))
            xp, yp = get_polar_motion(ts)
            pmmat = erfa.pom00(xp, yp, 0.0)
            rmat = np.asarray(
                erfa.c2tcio(np.broadcast_to(np.eye(3), (n, 3, 3)), gst, pmmat),
                dtype=np.float64,
            )
            return rmat
    except Exception:
        # Fallback: standard GMST Z-rotation (matches Vallado eq. 3-90 without polar motion)
        T = ((jd_arr - 2451545.0) + fr_arr) / 36525.0
        gmst_sec = (
            67310.54841
            + (876600.0 * 3600.0 + 8640184.812866) * T
            + 0.093104 * T * T
            - 6.2e-6 * T * T * T
        )
        theta = np.radians((gmst_sec / 240.0) % 360.0)
        c = np.cos(theta)
        s = np.sin(theta)
        rmat = np.zeros((n, 3, 3), dtype=np.float64)
        rmat[:, 0, 0] = c
        rmat[:, 0, 1] = s
        rmat[:, 1, 0] = -s
        rmat[:, 1, 1] = c
        rmat[:, 2, 2] = 1.0
        return rmat


def propagate_positions(
    sats: Dict[str, SatelliteState],
    times_utc: List[datetime],
    *,
    proper_frame: bool = False,
) -> Dict[str, np.ndarray]:
    """
    Propagate every satellite to the requested UTC times.

    Returns
    -------
    dict norad_id -> (N, 3) array of ECEF/ITRS positions in kilometres

    Notes
    -----
    - When `proper_frame=False` (synthetic default), uses the existing
      first-order GMST rotation about Z to preserve baseline reproducibility.
    - When `proper_frame=True` (real GP mode), applies the Vallado (2006) /
      IAU TEME -> ITRS transformation (ERFA gmst82 + polar motion).
    """
    n = len(times_utc)
    if n == 0:
        return {name: np.zeros((0, 3)) for name in sats}

    jd_arr, fr_arr, theta = _jd_fr_array(times_utc)
    rmat = _teme_to_itrs_matrices(times_utc, jd_arr, fr_arr) if proper_frame else None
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
            if rmat is not None:
                m = rmat[i]
                pos[i, 0] = m[0, 0] * x_t + m[0, 1] * y_t + m[0, 2] * z_t
                pos[i, 1] = m[1, 0] * x_t + m[1, 1] * y_t + m[1, 2] * z_t
                pos[i, 2] = m[2, 0] * x_t + m[2, 1] * y_t + m[2, 2] * z_t
            else:
                # Synthetic mode: first-order TEME -> ECEF rotation about Z by GMST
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
