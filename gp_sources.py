"""
gp_sources.py – Backend-only live GP (OMM JSON) fetcher with disk cache & backoff.

Data sources
------------
- Primary: CelesTrak GP JSON (OMM) API
  https://celestrak.org/NORAD/elements/gp.php?GROUP=<group>&FORMAT=json
  (Supports catalog numbers > 99999 without 5-digit TLE column truncation.)
- Fallback: Space-Track.org GP class authenticated via cookie session using
  environment variables SPACETRACK_USER and SPACETRACK_PASS (never hardcoded).

Rate limits & caching
---------------------
- CelesTrak: cached on disk with timestamp; refreshed at most once per 2 hours.
- Space-Track: cached on disk with timestamp; refreshed at most once per hour
  per class (`gp`).
- On HTTP 403, 429, or 5xx responses, backs off exponentially without tight
  retry loops and persists a cooldown timestamp to avoid hammering upstream.
- Server startup can call `warm_cache_on_startup()` to load fresh disk cache
  entries into memory with zero network calls.
"""

from __future__ import annotations

import http.cookiejar
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("satcom.gp_sources")

USER_AGENT = (
    "SATCOM-Mission-Control/0.2 "
    "(+https://github.com/satcom-protocol; LEO-routing-simulator; python-sgp4)"
)
CELESTRAK_GP_BASE = "https://celestrak.org/NORAD/elements/gp.php"
SPACETRACK_LOGIN_URL = "https://www.space-track.org/ajaxauth/login"
SPACETRACK_GP_BASE = "https://www.space-track.org/basicspacedata/query/class/gp"

CELESTRAK_REFRESH_SECONDS = 2 * 60 * 60  # 2 hours
SPACETRACK_CLASS_REFRESH_SECONDS = 60 * 60  # 1 hour per class
STALE_ELEMENT_HOURS = 72.0

_REPO_ROOT = Path(__file__).resolve().parent
_CACHE_LOCK = threading.Lock()
_WARM_CATALOGS: Dict[Tuple[str, str], "GPCatalogResult"] = {}

_SPACETRACK_GROUP_PREDICATES: Dict[str, str] = {
    "starlink": "OBJECT_NAME/STARLINK~~",
    "oneweb": "OBJECT_NAME/ONEWEB~~",
    "iridium": "OBJECT_NAME/IRIDIUM~~",
    "iridium-next": "OBJECT_NAME/IRIDIUM~~",
    "stations": "NORAD_CAT_ID/25544,48274",
}

OpenerFn = Callable[..., Any]
SleepFn = Callable[[float], None]


class GPFetchError(Exception):
    """Structured upstream GP fetch error surfaced to API callers."""

    def __init__(
        self,
        source: str,
        endpoint: str,
        message: str,
        *,
        status_code: Optional[int] = None,
        backoff_s: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.source = source
        self.endpoint = endpoint
        self.message = message
        self.status_code = status_code
        self.backoff_s = backoff_s


@dataclass
class GPCatalogResult:
    """Metadata and disk location for a fetched or cached GP OMM JSON catalog."""

    source: str  # "celestrak" | "spacetrack"
    requested_source: str
    group: str
    endpoint: str
    data_path: Path
    fetched_utc: str
    cache_hit: bool
    http_status: int
    count: int
    oldest_epoch_utc: Optional[str]
    median_epoch_utc: Optional[str]
    newest_epoch_utc: Optional[str]
    age_hours: float
    is_stale: bool
    fallback_used: bool = False
    fallback_notice: Optional[str] = None


def get_default_sat_group() -> str:
    """Return configured default satellite group (SAT_GROUP env var, default 'starlink')."""
    val = os.environ.get("SAT_GROUP", "starlink").strip()
    return val or "starlink"


def default_gp_cache_dir() -> Path:
    """Return disk cache directory for GP OMM JSON catalogs (never writes to data/)."""
    env_dir = os.environ.get("SATCOM_GP_CACHE_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return _REPO_ROOT / "outputs" / "gp_cache"


def _sanitize_key(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", raw.strip().lower()).strip("_")
    return cleaned or "default"


def _utc_now(now_utc: Optional[datetime]) -> datetime:
    if now_utc is None:
        return datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(timezone.utc)


def _parse_iso_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso_z(dt: datetime) -> str:
    return _utc_now(dt).isoformat().replace("+00:00", "Z")


def build_celestrak_json_url(
    *, group: Optional[str] = None, catnr: Optional[int] = None
) -> str:
    """Build CelesTrak GP JSON (OMM) query URL."""
    if catnr is not None:
        cid = int(catnr)
        if cid <= 0:
            raise ValueError(f"Invalid CATNR: {catnr!r}")
        return f"{CELESTRAK_GP_BASE}?CATNR={cid}&FORMAT=json"
    clean_group = (group or get_default_sat_group()).strip()
    if not clean_group:
        raise ValueError("group must be non-empty")
    return f"{CELESTRAK_GP_BASE}?GROUP={urllib.parse.quote(clean_group)}&FORMAT=json"


def build_spacetrack_gp_url(
    *, group: Optional[str] = None, catnr: Optional[int] = None
) -> str:
    """Build Space-Track.org GP class JSON query URL."""
    if catnr is not None:
        cid = int(catnr)
        if cid <= 0:
            raise ValueError(f"Invalid NORAD_CAT_ID: {catnr!r}")
        predicate = f"NORAD_CAT_ID/{cid}"
    else:
        clean_group = (group or get_default_sat_group()).strip()
        if not clean_group:
            raise ValueError("group must be non-empty")
        predicate = _SPACETRACK_GROUP_PREDICATES.get(
            clean_group.lower(),
            f"OBJECT_NAME/{urllib.parse.quote(clean_group.upper())}~~",
        )
    return (
        f"{SPACETRACK_GP_BASE}/{predicate}/decay_date/null-val/"
        "epoch/%3Enow-30/orderby/NORAD_CAT_ID%20asc/format/json"
    )


def _cache_paths(cache_dir: Path, source: str, key: str) -> Tuple[Path, Path, Path]:
    safe = f"{_sanitize_key(source)}_{_sanitize_key(key)}"
    data_path = cache_dir / f"{safe}.json"
    meta_path = cache_dir / f"{safe}.json.meta.json"
    backoff_path = cache_dir / f"{safe}.backoff.json"
    return data_path, meta_path, backoff_path


def _spacetrack_class_rate_path(cache_dir: Path, class_name: str = "gp") -> Path:
    return cache_dir / f"spacetrack_class_{_sanitize_key(class_name)}.rate.json"


def _compute_epoch_stats(
    records: List[Dict[str, Any]], reference_utc: datetime
) -> Tuple[Optional[str], Optional[str], Optional[str], float, bool]:
    epochs: List[datetime] = []
    for row in records:
        raw_epoch = row.get("EPOCH")
        if not raw_epoch:
            continue
        try:
            epochs.append(_parse_iso_utc(str(raw_epoch)))
        except ValueError:
            continue
    if not epochs:
        return None, None, None, 0.0, False
    epochs.sort()
    oldest = epochs[0]
    median = epochs[len(epochs) // 2]
    newest = epochs[-1]
    age_hours = max(0.0, (reference_utc - median).total_seconds() / 3600.0)
    return (
        _iso_z(oldest),
        _iso_z(median),
        _iso_z(newest),
        round(age_hours, 2),
        age_hours > STALE_ELEMENT_HOURS,
    )


def _validate_omm_json(text: str, *, source: str, endpoint: str) -> List[Dict[str, Any]]:
    stripped = text.strip()
    if not stripped:
        raise GPFetchError(source, endpoint, f"{source} returned an empty JSON response")
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise GPFetchError(
            source, endpoint, f"{source} returned invalid JSON: {exc}"
        ) from exc
    if not isinstance(parsed, list):
        raise GPFetchError(
            source,
            endpoint,
            f"{source} JSON payload must be a list of OMM records",
        )
    valid: List[Dict[str, Any]] = []
    for item in parsed:
        if (
            isinstance(item, dict)
            and item.get("NORAD_CAT_ID") is not None
            and item.get("EPOCH")
        ):
            valid.append(item)
    if not valid:
        raise GPFetchError(
            source,
            endpoint,
            f"{source} JSON payload contained no valid OMM records (missing NORAD_CAT_ID/EPOCH)",
        )
    return valid


def _read_fresh_cache(
    data_path: Path,
    meta_path: Path,
    *,
    max_age_s: float,
    now: datetime,
    requested_source: str,
) -> Optional[GPCatalogResult]:
    if not data_path.exists() or not meta_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        fetched_dt = _parse_iso_utc(meta["fetched_utc"])
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None

    age_s = (now - fetched_dt).total_seconds()
    if age_s >= max_age_s:
        return None

    median_raw = meta.get("median_epoch_utc") or meta.get("oldest_epoch_utc")
    if median_raw:
        try:
            age_hours = max(0.0, (now - _parse_iso_utc(str(median_raw))).total_seconds() / 3600.0)
        except ValueError:
            age_hours = 0.0
    else:
        age_hours = 0.0

    age_hours_r = round(age_hours, 2)
    return GPCatalogResult(
        source=str(meta.get("source", requested_source)),
        requested_source=requested_source,
        group=str(meta.get("group", "")),
        endpoint=str(meta.get("endpoint", "")),
        data_path=data_path,
        fetched_utc=str(meta["fetched_utc"]),
        cache_hit=True,
        http_status=int(meta.get("http_status", 200)),
        count=int(meta.get("count", 0)),
        oldest_epoch_utc=meta.get("oldest_epoch_utc"),
        median_epoch_utc=meta.get("median_epoch_utc"),
        newest_epoch_utc=meta.get("newest_epoch_utc"),
        age_hours=age_hours_r,
        is_stale=age_hours_r > STALE_ELEMENT_HOURS,
    )


def _write_cache(
    data_path: Path,
    meta_path: Path,
    *,
    source: str,
    group: str,
    endpoint: str,
    records: List[Dict[str, Any]],
    http_status: int,
    now: datetime,
) -> GPCatalogResult:
    data_path.parent.mkdir(parents=True, exist_ok=True)
    oldest, median, newest, age_hours, is_stale = _compute_epoch_stats(records, now)
    fetched_utc = _iso_z(now)

    tmp_data = data_path.with_suffix(".json.tmp")
    tmp_meta = meta_path.with_suffix(".meta.json.tmp")
    tmp_data.write_text(json.dumps(records), encoding="utf-8")
    meta = {
        "source": source,
        "group": group,
        "endpoint": endpoint,
        "fetched_utc": fetched_utc,
        "http_status": http_status,
        "count": len(records),
        "oldest_epoch_utc": oldest,
        "median_epoch_utc": median,
        "newest_epoch_utc": newest,
    }
    tmp_meta.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    tmp_data.replace(data_path)
    tmp_meta.replace(meta_path)

    return GPCatalogResult(
        source=source,
        requested_source=source,
        group=group,
        endpoint=endpoint,
        data_path=data_path,
        fetched_utc=fetched_utc,
        cache_hit=False,
        http_status=http_status,
        count=len(records),
        oldest_epoch_utc=oldest,
        median_epoch_utc=median,
        newest_epoch_utc=newest,
        age_hours=age_hours,
        is_stale=is_stale,
    )


def _check_backoff(
    backoff_path: Path, *, source: str, endpoint: str, now: datetime
) -> None:
    if not backoff_path.exists():
        return
    try:
        state = json.loads(backoff_path.read_text(encoding="utf-8"))
        until = _parse_iso_utc(state["backoff_until_utc"])
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return
    remaining = (until - now).total_seconds()
    if remaining > 0:
        raise GPFetchError(
            source,
            endpoint,
            f"{source} is in exponential backoff for {remaining:.0f}s after previous HTTP {state.get('last_status')}",
            status_code=int(state.get("last_status", 429)),
            backoff_s=remaining,
        )


def _record_backoff(
    backoff_path: Path, *, status_code: int, now: datetime, retry_after_s: Optional[float] = None
) -> float:
    failures = 1
    if backoff_path.exists():
        try:
            prev = json.loads(backoff_path.read_text(encoding="utf-8"))
            failures = int(prev.get("consecutive_failures", 0)) + 1
        except (OSError, ValueError, json.JSONDecodeError):
            failures = 1
    computed = min(3600.0, 30.0 * (2.0 ** (failures - 1)))
    cooldown_s = max(computed, retry_after_s or 0.0)
    cooldown_s = min(3600.0, cooldown_s)
    until = now + timedelta(seconds=cooldown_s)
    backoff_path.parent.mkdir(parents=True, exist_ok=True)
    backoff_path.write_text(
        json.dumps(
            {
                "consecutive_failures": failures,
                "last_status": status_code,
                "backoff_until_utc": _iso_z(until),
                "cooldown_s": cooldown_s,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return cooldown_s


def _clear_backoff(backoff_path: Path) -> None:
    try:
        if backoff_path.exists():
            backoff_path.unlink()
    except OSError:
        pass


def _parse_retry_after(headers: Any) -> Optional[float]:
    if not headers:
        return None
    raw = headers.get("Retry-After") if hasattr(headers, "get") else None
    if raw is None:
        return None
    try:
        val = float(str(raw).strip())
        return val if val > 0 else None
    except ValueError:
        return None


def _is_retryable_status(status_code: int) -> bool:
    return status_code in (403, 429) or 500 <= status_code < 600


def _http_get_with_backoff(
    *,
    source: str,
    group: str,
    endpoint: str,
    backoff_path: Path,
    now: datetime,
    opener_fn: OpenerFn,
    sleep_fn: SleepFn = time.sleep,
    max_retries: int = 2,
    base_backoff_s: float = 1.0,
    timeout_s: float = 30.0,
) -> Tuple[str, int]:
    _check_backoff(backoff_path, source=source, endpoint=endpoint, now=now)

    last_exc: Optional[GPFetchError] = None
    for attempt in range(max_retries + 1):
        req = urllib.request.Request(
            endpoint,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain;q=0.5",
            },
        )
        try:
            with opener_fn(req, timeout=timeout_s) as resp:
                status = int(getattr(resp, "status", 200))
                body = resp.read().decode("utf-8", errors="replace")
            if _is_retryable_status(status):
                raise urllib.error.HTTPError(endpoint, status, f"HTTP {status}", hdrs=None, fp=None)
            _clear_backoff(backoff_path)
            return body, status
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            retry_after = _parse_retry_after(getattr(exc, "headers", None))
            reason = str(exc.reason or f"HTTP {status}")
            last_exc = GPFetchError(
                source,
                endpoint,
                f"HTTP {status} ({reason}) from {source}",
                status_code=status,
            )
            if _is_retryable_status(status):
                if attempt < max_retries and (retry_after is None or retry_after <= 8.0):
                    delay_s = max(base_backoff_s * (2.0 ** attempt), retry_after or 0.0)
                    logger.warning(
                        "GP fetch retryable error: source=%s group=%s count=0 http_status=%d attempt=%d backoff_s=%.2f endpoint=%s",
                        source,
                        group,
                        status,
                        attempt + 1,
                        delay_s,
                        endpoint,
                    )
                    sleep_fn(delay_s)
                    continue
                cooldown_s = _record_backoff(
                    backoff_path, status_code=status, now=now, retry_after_s=retry_after
                )
                last_exc.backoff_s = cooldown_s
                logger.warning(
                    "GP fetch backoff persisted: source=%s group=%s count=0 http_status=%d cooldown_s=%.1f endpoint=%s",
                    source,
                    group,
                    status,
                    cooldown_s,
                    endpoint,
                )
                raise last_exc from exc
            logger.error(
                "GP fetch failed: source=%s group=%s count=0 http_status=%d endpoint=%s error=%s",
                source,
                group,
                status,
                endpoint,
                reason,
            )
            raise last_exc from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            msg = f"Network error reaching {source}: {exc}"
            logger.error(
                "GP fetch network error: source=%s group=%s count=0 http_status=0 endpoint=%s error=%s",
                source,
                group,
                endpoint,
                exc,
            )
            raise GPFetchError(source, endpoint, msg) from exc

    assert last_exc is not None
    raise last_exc


def fetch_celestrak_gp(
    group: Optional[str] = None,
    *,
    catnr: Optional[int] = None,
    cache_dir: Optional[str | Path] = None,
    now_utc: Optional[datetime] = None,
    opener_fn: Optional[OpenerFn] = None,
    sleep_fn: SleepFn = time.sleep,
    max_retries: int = 2,
    base_backoff_s: float = 1.0,
    timeout_s: float = 30.0,
    force_refresh: bool = False,
) -> GPCatalogResult:
    """Fetch or return cached CelesTrak GP OMM JSON catalog (2h refresh cap)."""
    now = _utc_now(now_utc)
    label_group = f"catnr_{int(catnr)}" if catnr is not None else (group or get_default_sat_group()).strip()
    cache_root = Path(cache_dir) if cache_dir is not None else default_gp_cache_dir()
    data_path, meta_path, backoff_path = _cache_paths(cache_root, "celestrak", label_group)
    endpoint = build_celestrak_json_url(group=group, catnr=catnr)

    with _CACHE_LOCK:
        if not force_refresh:
            cached = _read_fresh_cache(
                data_path,
                meta_path,
                max_age_s=CELESTRAK_REFRESH_SECONDS,
                now=now,
                requested_source="celestrak",
            )
            if cached is not None:
                _WARM_CATALOGS[("celestrak", _sanitize_key(label_group))] = cached
                logger.info(
                    "GP cache hit: source=%s group=%s count=%d http_status=%d cache_hit=true endpoint=%s",
                    cached.source,
                    cached.group,
                    cached.count,
                    cached.http_status,
                    cached.endpoint,
                )
                return cached

        fn = opener_fn or urllib.request.urlopen
        text, status = _http_get_with_backoff(
            source="celestrak",
            group=label_group,
            endpoint=endpoint,
            backoff_path=backoff_path,
            now=now,
            opener_fn=fn,
            sleep_fn=sleep_fn,
            max_retries=max_retries,
            base_backoff_s=base_backoff_s,
            timeout_s=timeout_s,
        )
        records = _validate_omm_json(text, source="celestrak", endpoint=endpoint)
        result = _write_cache(
            data_path,
            meta_path,
            source="celestrak",
            group=label_group,
            endpoint=endpoint,
            records=records,
            http_status=status,
            now=now,
        )
        _WARM_CATALOGS[("celestrak", _sanitize_key(label_group))] = result
        logger.info(
            "GP fetch ok: source=%s group=%s count=%d http_status=%d cache_hit=false endpoint=%s",
            result.source,
            result.group,
            result.count,
            result.http_status,
            result.endpoint,
        )
        return result


def _check_spacetrack_class_rate(
    rate_path: Path, *, endpoint: str, now: datetime
) -> None:
    if not rate_path.exists():
        return
    try:
        meta = json.loads(rate_path.read_text(encoding="utf-8"))
        last_dt = _parse_iso_utc(meta["last_fetch_utc"])
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return
    elapsed = (now - last_dt).total_seconds()
    if elapsed < SPACETRACK_CLASS_REFRESH_SECONDS:
        wait_s = SPACETRACK_CLASS_REFRESH_SECONDS - elapsed
        raise GPFetchError(
            "spacetrack",
            endpoint,
            f"Space-Track GP class rate limit: last refresh was {elapsed/60:.1f} min ago (wait {wait_s/60:.1f} min; max 1/hour per class).",
            status_code=429,
            backoff_s=wait_s,
        )


def _record_spacetrack_class_rate(rate_path: Path, *, now: datetime, group: str) -> None:
    rate_path.parent.mkdir(parents=True, exist_ok=True)
    rate_path.write_text(
        json.dumps(
            {
                "class": "gp",
                "last_fetch_utc": _iso_z(now),
                "last_group": group,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def fetch_spacetrack_gp(
    group: Optional[str] = None,
    *,
    catnr: Optional[int] = None,
    cache_dir: Optional[str | Path] = None,
    now_utc: Optional[datetime] = None,
    opener_fn: Optional[OpenerFn] = None,
    sleep_fn: SleepFn = time.sleep,
    max_retries: int = 2,
    base_backoff_s: float = 1.0,
    timeout_s: float = 30.0,
    force_refresh: bool = False,
) -> GPCatalogResult:
    """Fetch or return cached Space-Track.org GP JSON catalog via cookie session (1h/class limit)."""
    now = _utc_now(now_utc)
    label_group = f"catnr_{int(catnr)}" if catnr is not None else (group or get_default_sat_group()).strip()
    cache_root = Path(cache_dir) if cache_dir is not None else default_gp_cache_dir()
    data_path, meta_path, backoff_path = _cache_paths(cache_root, "spacetrack", label_group)
    rate_path = _spacetrack_class_rate_path(cache_root, "gp")
    endpoint = build_spacetrack_gp_url(group=group, catnr=catnr)

    with _CACHE_LOCK:
        if not force_refresh:
            cached = _read_fresh_cache(
                data_path,
                meta_path,
                max_age_s=SPACETRACK_CLASS_REFRESH_SECONDS,
                now=now,
                requested_source="spacetrack",
            )
            if cached is not None:
                _WARM_CATALOGS[("spacetrack", _sanitize_key(label_group))] = cached
                logger.info(
                    "GP cache hit: source=%s group=%s count=%d http_status=%d cache_hit=true endpoint=%s",
                    cached.source,
                    cached.group,
                    cached.count,
                    cached.http_status,
                    cached.endpoint,
                )
                return cached

        user = os.environ.get("SPACETRACK_USER", "").strip()
        password = os.environ.get("SPACETRACK_PASS", "").strip()
        if not user or not password:
            logger.warning(
                "GP fetch skipped (missing credentials): source=spacetrack group=%s count=0 http_status=401 endpoint=%s",
                label_group,
                SPACETRACK_LOGIN_URL,
            )
            raise GPFetchError(
                "spacetrack",
                SPACETRACK_LOGIN_URL,
                "Space-Track credentials missing: set SPACETRACK_USER and SPACETRACK_PASS environment variables.",
                status_code=401,
            )

        _check_spacetrack_class_rate(rate_path, endpoint=endpoint, now=now)
        _check_backoff(backoff_path, source="spacetrack", endpoint=endpoint, now=now)

        if opener_fn is None:
            jar = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            session_open: OpenerFn = opener.open
        else:
            session_open = opener_fn

        login_data = urllib.parse.urlencode(
            {"identity": user, "password": password}
        ).encode("utf-8")
        login_req = urllib.request.Request(
            SPACETRACK_LOGIN_URL,
            data=login_data,
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with session_open(login_req, timeout=timeout_s) as resp:
                login_status = int(getattr(resp, "status", 200))
                login_body = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            raise GPFetchError(
                "spacetrack",
                SPACETRACK_LOGIN_URL,
                f"Space-Track login failed with HTTP {status}",
                status_code=status,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GPFetchError(
                "spacetrack",
                SPACETRACK_LOGIN_URL,
                f"Network error during Space-Track login: {exc}",
            ) from exc

        if login_status >= 400 or '"Login":"Failed"' in login_body.replace(" ", ""):
            raise GPFetchError(
                "spacetrack",
                SPACETRACK_LOGIN_URL,
                "Space-Track authentication failed (invalid credentials).",
                status_code=401,
            )

        text, status = _http_get_with_backoff(
            source="spacetrack",
            group=label_group,
            endpoint=endpoint,
            backoff_path=backoff_path,
            now=now,
            opener_fn=session_open,
            sleep_fn=sleep_fn,
            max_retries=max_retries,
            base_backoff_s=base_backoff_s,
            timeout_s=timeout_s,
        )
        records = _validate_omm_json(text, source="spacetrack", endpoint=endpoint)
        result = _write_cache(
            data_path,
            meta_path,
            source="spacetrack",
            group=label_group,
            endpoint=endpoint,
            records=records,
            http_status=status,
            now=now,
        )
        _record_spacetrack_class_rate(rate_path, now=now, group=label_group)
        _WARM_CATALOGS[("spacetrack", _sanitize_key(label_group))] = result
        logger.info(
            "GP fetch ok: source=%s group=%s count=%d http_status=%d cache_hit=false endpoint=%s",
            result.source,
            result.group,
            result.count,
            result.http_status,
            result.endpoint,
        )
        return result


def get_gp_catalog(
    source: str,
    *,
    group: Optional[str] = None,
    catnr: Optional[int] = None,
    allow_spacetrack_fallback: bool = True,
    cache_dir: Optional[str | Path] = None,
    now_utc: Optional[datetime] = None,
    opener_fn: Optional[OpenerFn] = None,
    sleep_fn: SleepFn = time.sleep,
    max_retries: int = 2,
    base_backoff_s: float = 1.0,
    timeout_s: float = 30.0,
    force_refresh: bool = False,
) -> GPCatalogResult:
    """Resolve a live GP catalog for 'celestrak' (with optional Space-Track fallback) or 'spacetrack'."""
    src = str(source).strip().lower()
    if src == "celestrak":
        try:
            return fetch_celestrak_gp(
                group=group,
                catnr=catnr,
                cache_dir=cache_dir,
                now_utc=now_utc,
                opener_fn=opener_fn,
                sleep_fn=sleep_fn,
                max_retries=max_retries,
                base_backoff_s=base_backoff_s,
                timeout_s=timeout_s,
                force_refresh=force_refresh,
            )
        except GPFetchError as primary_err:
            has_creds = bool(
                os.environ.get("SPACETRACK_USER", "").strip()
                and os.environ.get("SPACETRACK_PASS", "").strip()
            )
            if not allow_spacetrack_fallback or not has_creds:
                raise
            logger.warning(
                "Primary CelesTrak fetch failed (%s); attempting Space-Track.org GP fallback",
                primary_err.message,
            )
            fb = fetch_spacetrack_gp(
                group=group,
                catnr=catnr,
                cache_dir=cache_dir,
                now_utc=now_utc,
                opener_fn=opener_fn,
                sleep_fn=sleep_fn,
                max_retries=max_retries,
                base_backoff_s=base_backoff_s,
                timeout_s=timeout_s,
                force_refresh=force_refresh,
            )
            fb.requested_source = "celestrak"
            fb.fallback_used = True
            fb.fallback_notice = (
                f"CelesTrak failed ({primary_err.message}); "
                "fell back to Space-Track.org GP."
            )
            return fb

    if src == "spacetrack":
        return fetch_spacetrack_gp(
            group=group,
            catnr=catnr,
            cache_dir=cache_dir,
            now_utc=now_utc,
            opener_fn=opener_fn,
            sleep_fn=sleep_fn,
            max_retries=max_retries,
            base_backoff_s=base_backoff_s,
            timeout_s=timeout_s,
            force_refresh=force_refresh,
        )

    raise ValueError(f"Unsupported live GP source: {source!r}")


def warm_cache_on_startup(
    group: Optional[str] = None,
    *,
    cache_dir: Optional[str | Path] = None,
    now_utc: Optional[datetime] = None,
) -> Dict[str, GPCatalogResult]:
    """Load fresh disk-cached GP catalogs into memory on startup without any network calls."""
    now = _utc_now(now_utc)
    target_group = (group or get_default_sat_group()).strip()
    cache_root = Path(cache_dir) if cache_dir is not None else default_gp_cache_dir()
    loaded: Dict[str, GPCatalogResult] = {}

    for src, ttl in (
        ("celestrak", CELESTRAK_REFRESH_SECONDS),
        ("spacetrack", SPACETRACK_CLASS_REFRESH_SECONDS),
    ):
        data_path, meta_path, _ = _cache_paths(cache_root, src, target_group)
        cached = _read_fresh_cache(
            data_path,
            meta_path,
            max_age_s=ttl,
            now=now,
            requested_source=src,
        )
        if cached is not None:
            with _CACHE_LOCK:
                _WARM_CATALOGS[(src, _sanitize_key(target_group))] = cached
            loaded[src] = cached
            logger.info(
                "Startup cache warm: source=%s group=%s count=%d age_hours=%.2f cache_hit=true",
                cached.source,
                cached.group,
                cached.count,
                cached.age_hours,
            )
    return loaded
