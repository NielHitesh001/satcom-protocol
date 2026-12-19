#!/usr/bin/env python3
"""
Fetch a fresh OMM CSV snapshot from CelesTrak with a 2-hour local cache.

Usage:
  python scripts/fetch_tles.py
  python scripts/fetch_tles.py --group starlink --max 50
  python scripts/fetch_tles.py --group oneweb --out /tmp/oneweb.csv

Requires network access on cache miss. CelesTrak may rate-limit; downloads are
cached for at least 2 hours and HTTP errors stop immediately without retries.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence

CELESTRAK_GP_BASE = "https://celestrak.org/NORAD/elements/gp.php"
CACHE_TTL_SECONDS = 2 * 60 * 60  # 2 hours


def build_celestrak_url(group: str) -> str:
    """Build the CelesTrak GP OMM CSV URL for a constellation group."""
    clean = group.strip()
    if not clean:
        raise ValueError("group must be non-empty")
    return f"{CELESTRAK_GP_BASE}?GROUP={urllib.parse.quote(clean)}&FORMAT=csv"


def default_cache_dir() -> Path:
    """Return the default temporary cache directory for CelesTrak OMM downloads."""
    return Path(tempfile.gettempdir()) / "satcom_celestrak_cache"


def meta_path_for(data_path: Path) -> Path:
    """Return the sidecar metadata JSON path for a downloaded catalog file."""
    return data_path.with_name(data_path.name + ".meta.json")


def fetch(url: str, timeout: float = 30.0) -> str:
    """Fetch URL once with no retry loop; HTTP/URL errors propagate immediately."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "satcom-protocol/1.0 (research simulator)",
            "Accept": "text/csv, text/plain;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _read_cached_fetch_time(cache_file: Path, cache_meta: Path) -> Optional[datetime]:
    if cache_meta.exists():
        try:
            meta = json.loads(cache_meta.read_text(encoding="utf-8"))
            raw = meta.get("fetched_utc")
            if isinstance(raw, str) and raw.strip():
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    try:
        return datetime.fromtimestamp(cache_file.stat().st_mtime, tz=timezone.utc)
    except OSError:
        return None


def _parse_omm_csv_lines(text: str) -> tuple[str, list[str]]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise ValueError("CelesTrak returned an empty OMM CSV response")
    reader = csv.reader(io.StringIO(lines[0]))
    header_cols = [col.strip().upper() for col in next(reader, [])]
    if "NORAD_CAT_ID" not in header_cols or "EPOCH" not in header_cols:
        raise ValueError("Response is not a valid CelesTrak OMM CSV (missing NORAD_CAT_ID/EPOCH)")
    return lines[0], lines[1:]


def fetch_group_omm(
    group: str = "starlink",
    *,
    url: Optional[str] = None,
    cache_dir: Optional[str | Path] = None,
    out_path: Optional[str | Path] = None,
    max_sats: Optional[int] = None,
    timeout: float = 30.0,
    now_utc: Optional[datetime] = None,
) -> Path:
    """Fetch a CelesTrak OMM CSV group snapshot, caching downloads for at least 2 hours."""
    current_utc = (
        datetime.now(timezone.utc)
        if now_utc is None
        else (now_utc.replace(tzinfo=timezone.utc) if now_utc.tzinfo is None else now_utc.astimezone(timezone.utc))
    )
    target_url = url or build_celestrak_url(group)
    cache_root = Path(cache_dir) if cache_dir is not None else default_cache_dir()
    cache_root.mkdir(parents=True, exist_ok=True)
    safe_group = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in group.strip()) or "group"
    cache_file = cache_root / f"{safe_group}.csv"
    cache_meta = meta_path_for(cache_file)

    fetched_utc: Optional[datetime] = None
    if cache_file.exists():
        cached_at = _read_cached_fetch_time(cache_file, cache_meta)
        if cached_at is not None and (current_utc - cached_at).total_seconds() < CACHE_TTL_SECONDS:
            fetched_utc = cached_at

    if fetched_utc is None:
        text = fetch(target_url, timeout=timeout)
        header, rows = _parse_omm_csv_lines(text)
        fetched_utc = current_utc
        cache_file.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
        cache_meta.write_text(
            json.dumps(
                {
                    "group": group,
                    "source_url": target_url,
                    "format": "csv",
                    "fetched_utc": fetched_utc.isoformat(),
                    "count": len(rows),
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    else:
        header, rows = _parse_omm_csv_lines(cache_file.read_text(encoding="utf-8"))

    if out_path is None and max_sats is None:
        return cache_file

    target = Path(out_path) if out_path is not None else cache_file
    target.parent.mkdir(parents=True, exist_ok=True)
    kept_rows = rows[:max_sats] if max_sats is not None else rows
    target.write_text("\n".join([header, *kept_rows]) + "\n", encoding="utf-8")
    meta_path_for(target).write_text(
        json.dumps(
            {
                "group": group,
                "source_url": target_url,
                "format": "csv",
                "fetched_utc": fetched_utc.isoformat(),
                "count": len(kept_rows),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return target


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Fetch OMM CSV satellite elements from CelesTrak")
    ap.add_argument("--group", default="starlink", help="CelesTrak GROUP name (default: starlink)")
    ap.add_argument("--url", default=None, help="Optional override URL (must return OMM CSV)")
    ap.add_argument("--max", type=int, default=None, help="Max satellites to keep")
    ap.add_argument("--cache-dir", default=None, help="Optional cache directory (defaults to tempdir)")
    ap.add_argument("--out", default=None, help="Optional output CSV path (defaults to cache file)")
    ap.add_argument("--timeout", type=float, default=30.0, help="HTTP request timeout in seconds")
    args = ap.parse_args(argv)

    out = fetch_group_omm(
        group=args.group,
        url=args.url,
        cache_dir=args.cache_dir,
        out_path=args.out,
        max_sats=args.max,
        timeout=args.timeout,
    )
    print(f"Wrote OMM CSV snapshot to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
