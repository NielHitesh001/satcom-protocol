"""Tests for real satellite GP OMM JSON ingestion, caching, backoff, propagation, and API."""

from __future__ import annotations

import json
import logging
import math
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

import gp_sources
from orbit import (
    WGS84_A,
    ecef_to_geodetic,
    element_age_hours,
    element_freshness,
    load_omm_json,
    load_tles,
    propagate_positions,
)
from server.main import app
from server.serializer import serialize_satellite_node

ROOT = Path(__file__).resolve().parent.parent
JSON_FIXTURE = ROOT / "tests" / "fixtures" / "celestrak_omm_sample.json"


class _FakeResponse:
    def __init__(self, payload: bytes, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        return None


def test_parse_omm_json_fixture_offline_and_data_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Offline test: parses stored JSON sample with no network access, including >99999 NORAD IDs."""
    def fail_network(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Network access is forbidden in offline JSON fixture test")

    monkeypatch.setattr(urllib.request, "urlopen", fail_network)

    sats = load_tles(JSON_FIXTURE, source="celestrak")
    assert list(sats) == ["25544", "44713", "44714", "100001", "654321"]
    assert sats["100001"].norad_id == 100001
    assert sats["654321"].norad_id == 654321
    assert sats["25544"].name == "ISS (ZARYA)"
    assert sats["25544"].source == "celestrak"

    # Verify freshness flag thresholds (72 hours)
    ref_fresh = sats["25544"].epoch + timedelta(hours=12)
    ref_stale = sats["25544"].epoch + timedelta(hours=80)
    assert element_freshness(element_age_hours(sats["25544"].epoch, ref_fresh)) == "fresh"
    assert element_freshness(element_age_hours(sats["25544"].epoch, ref_stale)) == "stale"

    # Verify proper_frame vs synthetic GMST both produce valid finite 3D positions
    t0 = sats["25544"].epoch
    t1 = t0 + timedelta(seconds=60)
    pos_synth = propagate_positions(sats, [t0, t1], proper_frame=False)
    pos_real = propagate_positions(sats, [t0, t1], proper_frame=True)
    for sid in sats:
        assert np.all(np.isfinite(pos_synth[sid]))
        assert np.all(np.isfinite(pos_real[sid]))
        assert not np.allclose(pos_real[sid][0], pos_real[sid][1])

    # Verify serialized satellite node carries all required data model fields
    node = serialize_satellite_node("25544", "ISS (ZARYA)", sats["25544"], pos_real["25544"][0], ref_stale)
    assert node is not None
    assert node["NORAD_CAT_ID"] == 25544
    assert node["OBJECT_NAME"] == "ISS (ZARYA)"
    assert node["EPOCH"] == "2026-12-18T13:05:57.703200Z"
    assert node["source"] == "celestrak"
    assert node["age_hours"] == 80.0
    assert node["freshness"] == "stale"
    assert node["is_stale"] is True
    assert "lat" in node and "lon" in node and "alt_km" in node

    # Even sampling across catalog
    sampled = load_omm_json(JSON_FIXTURE, max_sats=3, source="celestrak", sample_evenly=True)
    assert len(sampled) == 3
    assert "25544" in sampled and "654321" in sampled


def test_celestrak_cache_prevents_second_call_and_warm_startup(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Cache serves requests inside the 2h window with zero extra network calls."""
    raw_bytes = JSON_FIXTURE.read_bytes()
    calls = 0

    def fake_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        nonlocal calls
        calls += 1
        assert "FORMAT=json" in req.full_url
        assert "SATCOM-Mission-Control" in req.get_header("User-agent")
        return _FakeResponse(raw_bytes, status=200)

    t0 = datetime(2026, 12, 19, 8, 0, 0, tzinfo=timezone.utc)
    with caplog.at_level(logging.INFO, logger="satcom.gp_sources"):
        r1 = gp_sources.fetch_celestrak_gp(
            "starlink", cache_dir=tmp_path, now_utc=t0, opener_fn=fake_open
        )
    assert calls == 1
    assert r1.cache_hit is False
    assert r1.count == 5
    assert r1.http_status == 200
    assert "source=celestrak" in caplog.text
    assert "group=starlink" in caplog.text
    assert "count=5" in caplog.text
    assert "http_status=200" in caplog.text

    # 1h59m later -> served from cache, no second network call
    r2 = gp_sources.fetch_celestrak_gp(
        "starlink",
        cache_dir=tmp_path,
        now_utc=t0 + timedelta(hours=1, minutes=59),
        opener_fn=fake_open,
    )
    assert calls == 1
    assert r2.cache_hit is True
    assert r2.data_path == r1.data_path

    # Startup warm-load reads disk cache with zero network calls
    warmed = gp_sources.warm_cache_on_startup(
        "starlink",
        cache_dir=tmp_path,
        now_utc=t0 + timedelta(minutes=30),
    )
    assert "celestrak" in warmed
    assert warmed["celestrak"].cache_hit is True
    assert calls == 1

    # 2h01m later -> cache expired, re-fetches once
    r3 = gp_sources.fetch_celestrak_gp(
        "starlink",
        cache_dir=tmp_path,
        now_utc=t0 + timedelta(hours=2, minutes=1),
        opener_fn=fake_open,
    )
    assert calls == 2
    assert r3.cache_hit is False


def test_spacetrack_cookie_auth_missing_creds_and_class_rate_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Space-Track requires env credentials, authenticates via cookie session, and limits gp class to 1/hr."""
    monkeypatch.delenv("SPACETRACK_USER", raising=False)
    monkeypatch.delenv("SPACETRACK_PASS", raising=False)

    with pytest.raises(gp_sources.GPFetchError) as exc_info:
        gp_sources.fetch_spacetrack_gp("starlink", cache_dir=tmp_path)
    assert exc_info.value.status_code == 401
    assert "SPACETRACK_USER" in exc_info.value.message

    monkeypatch.setenv("SPACETRACK_USER", "test-user@example.com")
    monkeypatch.setenv("SPACETRACK_PASS", "test-secret")
    raw_bytes = JSON_FIXTURE.read_bytes()
    seen_urls: list[str] = []

    def fake_session_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        seen_urls.append(req.full_url)
        if "ajaxauth/login" in req.full_url:
            return _FakeResponse(b'{"Login":"Success"}', status=200)
        return _FakeResponse(raw_bytes, status=200)

    t0 = datetime(2026, 12, 19, 9, 0, 0, tzinfo=timezone.utc)
    res = gp_sources.fetch_spacetrack_gp(
        "starlink", cache_dir=tmp_path, now_utc=t0, opener_fn=fake_session_open
    )
    assert res.source == "spacetrack"
    assert res.count == 5
    assert any("ajaxauth/login" in u for u in seen_urls)
    assert any("class/gp" in u for u in seen_urls)

    # Cached starlink request within 1h hits cache
    res2 = gp_sources.fetch_spacetrack_gp(
        "starlink",
        cache_dir=tmp_path,
        now_utc=t0 + timedelta(minutes=30),
        opener_fn=fake_session_open,
    )
    assert res2.cache_hit is True
    assert len(seen_urls) == 2

    # Different group in same 'gp' class within 1h is rate-limited
    with pytest.raises(gp_sources.GPFetchError) as rate_exc:
        gp_sources.fetch_spacetrack_gp(
            "oneweb",
            cache_dir=tmp_path,
            now_utc=t0 + timedelta(minutes=30),
            opener_fn=fake_session_open,
        )
    assert rate_exc.value.status_code == 429
    assert "rate limit" in rate_exc.value.message.lower()


@pytest.mark.parametrize("status_code", [403, 429, 503])
def test_exponential_backoff_on_403_429_5xx(
    tmp_path: Path, status_code: int, caplog: pytest.LogCaptureFixture
) -> None:
    """Retryable upstream statuses trigger exponential backoff and persist cooldown."""
    delays: list[float] = []
    calls = 0

    def failing_open(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        nonlocal calls
        calls += 1
        raise urllib.error.HTTPError(
            req.full_url, status_code, f"HTTP {status_code}", hdrs=None, fp=None
        )

    t0 = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
    with caplog.at_level(logging.WARNING, logger="satcom.gp_sources"):
        with pytest.raises(gp_sources.GPFetchError) as exc_info:
            gp_sources.fetch_celestrak_gp(
                "starlink",
                cache_dir=tmp_path,
                now_utc=t0,
                opener_fn=failing_open,
                sleep_fn=delays.append,
                max_retries=2,
                base_backoff_s=1.0,
            )

    assert exc_info.value.status_code == status_code
    assert calls == 3
    assert delays == [1.0, 2.0]
    assert f"http_status={status_code}" in caplog.text

    # Immediate subsequent call is blocked by persisted cooldown without hitting network
    with pytest.raises(gp_sources.GPFetchError) as cooldown_exc:
        gp_sources.fetch_celestrak_gp(
            "starlink",
            cache_dir=tmp_path,
            now_utc=t0 + timedelta(seconds=5),
            opener_fn=failing_open,
            sleep_fn=delays.append,
        )
    assert calls == 3
    assert "backoff" in cooldown_exc.value.message.lower()


def test_live_iss_25544_altitude_and_motion(tmp_path: Path) -> None:
    """Live validation: fetches ISS (NORAD_CAT_ID 25544) from CelesTrak GP JSON."""
    try:
        cat = gp_sources.fetch_celestrak_gp(
            catnr=25544, cache_dir=tmp_path, max_retries=1, timeout_s=15.0
        )
    except gp_sources.GPFetchError as exc:
        pytest.skip(f"CelesTrak unavailable from test host: {exc.message}")

    sats = load_omm_json(cat.data_path, source=cat.source)
    assert "25544" in sats
    iss = sats["25544"]
    assert iss.norad_id == 25544
    assert "ISS" in iss.name.upper()

    t0 = iss.epoch
    times = [t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=300)]
    pos = propagate_positions({"25544": iss}, times, proper_frame=True)["25544"]
    assert pos.shape == (3, 3)
    assert np.all(np.isfinite(pos))

    # Mean spherical altitude above WGS-84 equatorial radius should be ~400–420 km
    # (geodetic altitude varies slightly higher at ±51.6° latitude due to Earth oblateness)
    for i in range(3):
        r_km = float(np.linalg.norm(pos[i]))
        mean_alt_km = r_km - WGS84_A
        lat, lon, geo_alt_km = ecef_to_geodetic(
            float(pos[i, 0]), float(pos[i, 1]), float(pos[i, 2])
        )
        assert -53.0 <= lat <= 53.0
        assert -180.0 <= lon <= 180.0
        assert 385.0 <= mean_alt_km <= 435.0
        assert 385.0 <= geo_alt_km <= 445.0

    # ISS moves at ~7.66 km/s: ~460 km in 60s and ~2300 km in 300s
    d_60 = float(np.linalg.norm(pos[1] - pos[0]))
    d_300 = float(np.linalg.norm(pos[2] - pos[0]))
    assert d_60 > 100.0
    assert d_300 > d_60


def test_api_real_mode_elements_frames_and_no_silent_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FastAPI serves real-mode elements/frames, preserves terminals, and surfaces errors explicitly."""
    monkeypatch.setenv("SATCOM_GP_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("SPACETRACK_USER", raising=False)
    monkeypatch.delenv("SPACETRACK_PASS", raising=False)

    # Seed CelesTrak cache for starlink from fixture (no network required)
    t_now = datetime.now(timezone.utc)
    fake_cat_path = tmp_path / "celestrak_starlink.json"
    fake_meta_path = tmp_path / "celestrak_starlink.json.meta.json"
    fake_cat_path.write_bytes(JSON_FIXTURE.read_bytes())
    fake_meta_path.write_text(
        json.dumps(
            {
                "source": "celestrak",
                "group": "starlink",
                "endpoint": "https://celestrak.org/NORAD/elements/gp.php?GROUP=starlink&FORMAT=json",
                "fetched_utc": t_now.isoformat().replace("+00:00", "Z"),
                "http_status": 200,
                "count": 5,
                "oldest_epoch_utc": "2026-12-18T12:00:00Z",
                "median_epoch_utc": "2026-12-18T12:00:00Z",
                "newest_epoch_utc": "2026-12-18T13:05:57.703200Z",
            }
        ),
        encoding="utf-8",
    )

    client = TestClient(app)

    # Synthetic default remains intact
    syn = client.get("/api/elements?scenario=mission_control.yaml&source=synthetic&max_sats=30")
    assert syn.status_code == 200
    assert syn.json()["source"] == "synthetic"
    assert len(syn.json()["sats"]) == 30

    # Real CelesTrak mode loads from cache, preserves ground terminals, and supports time_mode
    real_epoch = client.get(
        "/api/elements?scenario=mission_control.yaml&source=celestrak&group=starlink&max_sats=15&time_mode=epoch"
    )
    assert real_epoch.status_code == 200
    body = real_epoch.json()
    assert body["source"] == "celestrak"
    assert body["group"] == "starlink"
    assert body["cache_hit"] is True
    assert body["count"] == 5
    term_ids = {t["id"] for t in body["terminals"]}
    assert {"UT-PUNE", "UT-BLR", "GS-DEL", "UT-LON", "GS-NYC"}.issubset(term_ids)
    assert body["sats"][0]["NORAD_CAT_ID"] in {25544, 44713, 44714, 100001, 654321}
    assert body["sats"][0]["source"] == "celestrak"
    assert body["start_time_utc"].startswith("2026-12-18T12:00:00")

    # Space-Track without env credentials returns structured error (never falls back to synthetic)
    bad_st = client.get("/api/elements?scenario=mission_control.yaml&source=spacetrack&group=starlink")
    assert bad_st.status_code == 401
    detail = bad_st.json()["detail"]
    assert isinstance(detail, dict)
    assert "space-track.org" in detail["endpoint"]
    assert "SPACETRACK_USER" in detail["message"]

    # Run mission_control.yaml in real mode and poll same-origin /api/run/{id}/frames
    run_resp = client.post(
        "/api/run",
        json={
            "scenario": "mission_control.yaml",
            "protocol": "predictive",
            "max_sats": 15,
            "duration_s": 10,
            "time_step_s": 5,
            "seed": 42,
            "data_source": "celestrak",
            "sat_group": "starlink",
            "time_mode": "epoch",
        },
    )
    assert run_resp.status_code == 200
    run_data = run_resp.json()
    assert run_data["data_source"] == "celestrak"
    run_id = run_data["run_id"]

    # Poll until completed
    frames: list[dict[str, Any]] = []
    after = 0
    for _ in range(50):
        f_resp = client.get(f"/api/run/{run_id}/frames?after={after}")
        assert f_resp.status_code == 200
        f_json = f_resp.json()
        frames.extend(f_json["frames"])
        after = f_json["next_index"]
        if f_json["done"]:
            break
    assert len(frames) == 3
    assert frames[-1]["done"] is True
    assert frames[0]["source"] == "celestrak"
    assert frames[0]["sats"][0]["NORAD_CAT_ID"] in {25544, 44713, 44714, 100001, 654321}
    assert math.isfinite(frames[0]["sats"][0]["alt_km"])
