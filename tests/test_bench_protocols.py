"""Tests for scripts/bench_protocols.py baseline benchmark runner."""

from __future__ import annotations

from pathlib import Path

from scripts.bench_protocols import DEFAULT_PROTOCOLS, run_benchmark


def test_bench_protocols_all_four_small_walker(tmp_path: Path) -> None:
    data_before = set(Path("data").glob("*"))
    results = run_benchmark(
        sizes=[8],
        protocols=list(DEFAULT_PROTOCOLS),
        duration_s=6.0,
        time_step_s=3.0,
        timeout_s=20.0,
        planes=2,
        out_dir=tmp_path,
    )
    data_after = set(Path("data").glob("*"))
    assert data_after == data_before

    assert len(results) == 4
    seen_protocols = [row["protocol"] for row in results]
    assert seen_protocols == ["predictive", "practical_predictive", "aodv", "olsr"]
    for row in results:
        assert row["status"] == "ok"
        assert row["timed_out"] is False
        assert row["n_sats"] == 8
        assert row["duration_s"] == 6.0
        assert isinstance(row["wall_s"], float) and row["wall_s"] > 0.0
        assert row["conservation_ok"] is True
        assert (
            row["packets_sent"]
            == row["packets_delivered"] + row["packets_dropped"] + row["packets_residual"]
        )

    assert (tmp_path / "bench_protocols.json").exists()
    assert (tmp_path / "bench_protocols.csv").exists()


def test_bench_protocols_enforces_per_case_timeout(tmp_path: Path) -> None:
    results = run_benchmark(
        sizes=[50],
        protocols=["olsr"],
        duration_s=30.0,
        time_step_s=10.0,
        timeout_s=0.001,
        planes=5,
        out_dir=tmp_path,
    )
    assert len(results) == 1
    row = results[0]
    assert row["protocol"] == "olsr"
    assert row["n_sats"] == 50
    assert row["timed_out"] is True
    assert row["status"] == "timeout"
    assert isinstance(row["wall_s"], float) and row["wall_s"] >= 0.001
