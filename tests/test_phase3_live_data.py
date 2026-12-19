"""Phase 3 live satellite data tests (saved fixtures and mocked network only)."""

from __future__ import annotations

from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent
OMM_FIXTURE = ROOT / "tests" / "fixtures" / "celestrak_omm_sample.csv"


# ---------------------------------------------------------------------------
# Item 7: Write generated TLE files to a temporary directory, not data/
# ---------------------------------------------------------------------------


def test_load_profile_and_constellation_tests_do_not_write_to_data_dir() -> None:
    """constellation.load_profile must write synthetic TLEs to a temporary directory, not data/."""
    import constellation

    data_dir = ROOT / "data"
    before = {p.name for p in data_dir.iterdir()}
    sats = constellation.load_profile(constellation.PRESETS["walker_50"])
    after = {p.name for p in data_dir.iterdir()}
    assert len(sats) == 50
    assert after == before


# ---------------------------------------------------------------------------
# Items 2 & 3: OMM CSV loading & NORAD ID keying (Alpha-5 + 6-digit IDs)
# ---------------------------------------------------------------------------


def test_parse_norad_id_accepts_standard_alpha5_and_6digit() -> None:
    """parse_norad_id and canonical_norad_id support standard, Alpha-5, and 6-digit IDs."""
    from orbit import canonical_norad_id, parse_norad_id

    assert parse_norad_id("44713") == 44713
    assert parse_norad_id("044713") == 44713
    assert parse_norad_id("A0000") == 100000
    assert parse_norad_id("A0001") == 100001
    assert parse_norad_id("J0001") == 180001
    assert parse_norad_id("P0001") == 230001
    assert parse_norad_id("Z9999") == 339999
    assert parse_norad_id("100001") == 100001
    assert parse_norad_id("654321") == 654321

    assert canonical_norad_id("044713") == "44713"
    assert canonical_norad_id("A0001") == "100001"
    assert canonical_norad_id("654321") == "654321"

    for bad in ("I0001", "O0001", "0", "-5", "1234567", "ABCDE", ""):
        with pytest.raises(ValueError):
            parse_norad_id(bad)


def test_load_omm_csv_keys_by_norad_id_preserves_labels_and_propagates() -> None:
    """OMM CSV loads via sgp4.omm, keys by NORAD ID, keeps labels, and propagates."""
    from datetime import datetime, timezone
    import numpy as np
    from orbit import load_omm_csv, load_tles, propagate_positions

    sats_direct = load_omm_csv(OMM_FIXTURE)
    sats = load_tles(OMM_FIXTURE)
    assert list(sats_direct) == ["44713", "44714", "44715", "44716", "100001", "654321"]
    assert list(sats) == ["44713", "44714", "44715", "44716", "100001", "654321"]

    # Duplicate OBJECT_NAME entries do not overwrite each other
    assert sats["44715"].name == "STARLINK-DUP"
    assert sats["44716"].name == "STARLINK-DUP"
    assert sats["100001"].norad_id == 100001
    assert sats["100001"].name == "ALPHA5-SAT"
    assert sats["654321"].norad_id == 654321
    assert sats["654321"].name == "SIXDIGIT-HIGH"

    t0 = datetime(2026, 1, 1, 0, 1, 0, tzinfo=timezone.utc)
    pos = propagate_positions(sats, [t0])
    assert set(pos) == set(sats)
    for arr in pos.values():
        assert arr.shape == (1, 3)
        assert np.all(np.isfinite(arr))


def test_load_tles_existing_format_and_alpha5_tle(tmp_path: Path) -> None:
    """Existing TLE files key by NORAD ID, preserve labels, and accept Alpha-5 + filtering."""
    from orbit import load_tles

    sats = load_tles(ROOT / "data" / "starlink_sample.tle", max_sats=3)
    assert list(sats) == ["44713", "44714", "44715"]
    assert sats["44713"].name == "STARLINK-1007"
    assert sats["44713"].norad_id == 44713

    filtered = load_tles(ROOT / "data" / "starlink_sample.tle", name_filter=["STARLINK-1007"])
    assert list(filtered) == ["44713"]

    tle_file = tmp_path / "alpha5.tle"
    tle_file.write_text(
        "ALPHA5-TEST\n"
        "1 A0001U 25001A   26001.00000000  .00001234  00000-0  98765-4 0  9992\n"
        "2 A0001  53.0541  10.0000 0001500  90.0000 270.0000 15.06400000 00009\n",
        encoding="utf-8",
    )
    a5 = load_tles(tle_file, name_filter=["A0001"])
    assert list(a5) == ["100001"]
    assert a5["100001"].norad_id == 100001
    assert a5["100001"].name == "ALPHA5-TEST"


def test_simulator_routes_by_norad_id_alpha5_and_unambiguous_label_and_rejects_ambiguous_label() -> None:
    """Simulator accepts NORAD IDs, Alpha-5 IDs, and unique labels, but rejects duplicate labels."""
    from config import Scenario
    from engine import Simulator

    base = {
        "name": "omm_sim",
        "start_time_utc": "2026-01-01T00:00:00Z",
        "duration_s": 20.0,
        "time_step_s": 10.0,
        "tle_path": str(OMM_FIXTURE),
        "tle_snapshot_id": "omm-fixture",
        "max_sats": 6,
        "protocol": "predictive",
        "seed": 42,
        "ground_sites": [],
        "link": {"max_range_km": 5000.0, "capacity_mbps": 100.0},
    }

    scn = Scenario.from_dict(
        {
            **base,
            "traffic": [
                {
                    "flow_id": "by_id",
                    "source": "44713",
                    "destination": "44714",
                    "start_s": 1.0,
                    "duration_s": 5.0,
                    "rate_pps": 1.0,
                },
                {
                    "flow_id": "by_alpha5",
                    "source": "A0001",
                    "destination": "SIXDIGIT-HIGH",
                    "start_s": 1.0,
                    "duration_s": 5.0,
                    "rate_pps": 1.0,
                },
            ],
        }
    )
    metrics = Simulator(scn).run()
    s = metrics.summary_dict()
    assert s["packets_sent"] == s["packets_delivered"] + s["packets_dropped"] + s["packets_residual"]
    assert metrics.flows["by_id"].delivered > 0

    ambiguous = Scenario.from_dict(
        {
            **base,
            "traffic": [
                {
                    "flow_id": "dup",
                    "source": "STARLINK-DUP",
                    "destination": "44713",
                    "start_s": 1.0,
                    "duration_s": 5.0,
                    "rate_pps": 1.0,
                }
            ],
        }
    )
    with pytest.raises(ValueError, match="STARLINK-DUP"):
        Simulator(ambiguous)


# ---------------------------------------------------------------------------
# Items 1 & 4: scripts/fetch_tles.py OMM CSV, --group, 2h cache, no retries
# ---------------------------------------------------------------------------


def test_fetch_tles_requests_omm_csv_and_supports_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """fetch_tles must request CelesTrak FORMAT=csv (OMM) and support --group."""
    import urllib.request
    from orbit import load_tles
    from scripts import fetch_tles

    raw_bytes = OMM_FIXTURE.read_bytes()
    seen_urls: list[str] = []

    class FakeResp:
        def __init__(self, data: bytes) -> None:
            self._data = data

        def read(self) -> bytes:
            return self._data

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

    def fake_urlopen(req, timeout=30.0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        seen_urls.append(url)
        return FakeResp(raw_bytes)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    out_csv = tmp_path / "out" / "oneweb.csv"
    rc = fetch_tles.main(
        ["--group", "oneweb", "--cache-dir", str(tmp_path / "cache"), "--out", str(out_csv), "--max", "4"]
    )
    assert rc == 0
    assert len(seen_urls) == 1
    assert "GROUP=oneweb" in seen_urls[0]
    assert "FORMAT=csv" in seen_urls[0]
    assert "FORMAT=tle" not in seen_urls[0]

    sats = load_tles(out_csv)
    assert list(sats) == ["44713", "44714", "44715", "44716"]
    meta = out_csv.with_name(out_csv.name + ".meta.json")
    assert meta.exists()


def test_fetch_tles_caches_for_at_least_two_hours(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Downloads are cached for at least 2 hours before refreshing."""
    from datetime import datetime, timedelta, timezone
    import urllib.request
    from scripts import fetch_tles

    raw_bytes = OMM_FIXTURE.read_bytes()
    calls = 0

    class FakeResp:
        def read(self) -> bytes:
            return raw_bytes

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

    def fake_urlopen(req, timeout=30.0):
        nonlocal calls
        calls += 1
        return FakeResp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    t0 = datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc)
    cache_dir = tmp_path / "cache"

    p1 = fetch_tles.fetch_group_omm("starlink", cache_dir=cache_dir, now_utc=t0)
    assert calls == 1
    assert p1.exists()

    # 1h59m later -> served from cache without network call
    p2 = fetch_tles.fetch_group_omm(
        "starlink", cache_dir=cache_dir, now_utc=t0 + timedelta(hours=1, minutes=59)
    )
    assert calls == 1
    assert p2 == p1

    # 2h01m later -> cache expired, re-fetches once
    p3 = fetch_tles.fetch_group_omm(
        "starlink", cache_dir=cache_dir, now_utc=t0 + timedelta(hours=2, minutes=1)
    )
    assert calls == 2
    assert p3.exists()


def test_fetch_tles_stops_immediately_on_http_error_without_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HTTP errors must fail immediately without retry loops."""
    from datetime import datetime, timedelta, timezone
    import urllib.error
    import urllib.request
    from scripts import fetch_tles

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    stale_csv = cache_dir / "starlink.csv"
    stale_csv.write_bytes(OMM_FIXTURE.read_bytes())
    stale_meta = fetch_tles.meta_path_for(stale_csv)
    old_ts = datetime(2026, 12, 16, 0, 0, 0, tzinfo=timezone.utc)
    stale_meta.write_text(
        f'{{"group": "starlink", "fetched_utc": "{old_ts.isoformat()}"}}\n',
        encoding="utf-8",
    )

    calls = 0

    def failing_urlopen(req, timeout=30.0):
        nonlocal calls
        calls += 1
        url = req.full_url if hasattr(req, "full_url") else str(req)
        raise urllib.error.HTTPError(url, 503, "Service Unavailable", hdrs=None, fp=None)

    monkeypatch.setattr(urllib.request, "urlopen", failing_urlopen)

    with pytest.raises(urllib.error.HTTPError):
        fetch_tles.fetch_group_omm(
            "starlink",
            cache_dir=cache_dir,
            now_utc=old_ts + timedelta(hours=3),
        )
    assert calls == 1


# ---------------------------------------------------------------------------
# Items 5 & 6: Manifest fetch_time & element_epoch, >7-day warning, live UTC
# ---------------------------------------------------------------------------


def test_manifest_records_fetch_time_and_element_epoch(tmp_path: Path) -> None:
    """Run manifest must record fetched_utc and element_epoch_utc."""
    import json
    from engine import run_scenario

    csv_copy = tmp_path / "starlink.csv"
    csv_copy.write_bytes(OMM_FIXTURE.read_bytes())
    meta_copy = tmp_path / "starlink.csv.meta.json"
    meta_copy.write_text(
        json.dumps({"group": "starlink", "fetched_utc": "2026-01-02T12:34:56+00:00"}),
        encoding="utf-8",
    )

    scn_path = tmp_path / "scn.yaml"
    scn_path.write_text(
        "\n".join(
            [
                "name: manifest_meta",
                'start_time_utc: "2026-01-03T00:00:00Z"',
                "duration_s: 10",
                "time_step_s: 10",
                f"tle_path: {csv_copy}",
                "tle_snapshot_id: live-omm",
                "max_sats: 4",
                "protocol: predictive",
                "seed: 42",
                "ground_sites: []",
                "traffic: []",
            ]
        ),
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    run_scenario(scn_path, output_dir=out_dir)
    manifest_file = next(out_dir.glob("*_manifest.json"))
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest["fetched_utc"] == "2026-01-02T12:34:56+00:00"
    assert manifest["element_epoch_utc"] == "2026-01-01T00:00:00+00:00"


def test_warns_when_element_epoch_older_than_7_days() -> None:
    """Simulator must warn when any loaded element epoch is older than 7 days."""
    import warnings
    from config import Scenario
    from engine import Simulator

    base = {
        "name": "epoch_age",
        "duration_s": 10.0,
        "time_step_s": 10.0,
        "tle_path": str(OMM_FIXTURE),
        "max_sats": 4,
        "protocol": "predictive",
        "ground_sites": [],
        "traffic": [],
    }

    fresh_scn = Scenario.from_dict({**base, "start_time_utc": "2026-01-06T00:00:00Z"})
    with warnings.catch_warnings(record=True) as caught_fresh:
        warnings.simplefilter("always")
        Simulator(fresh_scn)
    assert not [w for w in caught_fresh if "days old" in str(w.message)]

    stale_scn = Scenario.from_dict({**base, "start_time_utc": "2026-01-10T00:00:00Z"})
    with pytest.warns(UserWarning, match="days old"):
        Simulator(stale_scn)


def test_live_runs_default_to_current_utc_time(tmp_path: Path) -> None:
    """Live scenarios default start_time_utc to the current UTC time."""
    from datetime import datetime, timedelta, timezone
    from config import Scenario
    from engine import Simulator

    now_dt = datetime.now(timezone.utc)
    epoch_str = now_dt.replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M:%S.%f")
    fresh_csv = tmp_path / "fresh.csv"
    fresh_csv.write_text(
        "OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,"
        "RA_OF_ASC_NODE,ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,"
        "CLASSIFICATION_TYPE,NORAD_CAT_ID,ELEMENT_SET_NO,REV_AT_EPOCH,"
        "BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT\n"
        f"LIVE-SAT-1,2026-001A,{epoch_str},15.064,0.00015,53.0,10.0,90.0,270.0,0,U,44713,999,1,0.0001,0.00001,0\n",
        encoding="utf-8",
    )

    before = datetime.now(timezone.utc)
    scn_flag = Scenario.from_dict(
        {
            "name": "live_flag",
            "live": True,
            "duration_s": 10.0,
            "time_step_s": 10.0,
            "tle_path": str(fresh_csv),
            "max_sats": 1,
            "protocol": "predictive",
            "ground_sites": [],
            "traffic": [],
        }
    )
    sim_flag = Simulator(scn_flag)
    after = datetime.now(timezone.utc)
    assert before - timedelta(seconds=2) <= sim_flag.start_utc <= after + timedelta(seconds=2)

    before2 = datetime.now(timezone.utc)
    scn_kw = Scenario.from_dict(
        {
            "name": "live_kw",
            "start_time_utc": "live",
            "duration_s": 10.0,
            "time_step_s": 10.0,
            "tle_path": str(fresh_csv),
            "max_sats": 1,
            "protocol": "predictive",
            "ground_sites": [],
            "traffic": [],
        }
    )
    sim_kw = Simulator(scn_kw)
    after2 = datetime.now(timezone.utc)
    assert before2 - timedelta(seconds=2) <= sim_kw.start_utc <= after2 + timedelta(seconds=2)
