"""
Benchmark all four routing protocols on synthetic Walker constellations.

Default matrix:
  - Protocols: predictive, practical_predictive, aodv, olsr
  - Sizes: N = 50, 100, 200 satellites
  - Simulated duration: 30 s
  - Per-case wall-clock timeout: 60 s

Usage:
  PYTHONPATH=. python scripts/bench_protocols.py
  PYTHONPATH=. python scripts/bench_protocols.py --out outputs/phase0_baseline
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import platform
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from constellation import write_walker_tle_file  # noqa: E402
from engine import run_scenario  # noqa: E402

DEFAULT_PROTOCOLS = ("predictive", "practical_predictive", "aodv", "olsr")
DEFAULT_SIZES = (50, 100, 200)
DEFAULT_DURATION_S = 30.0
DEFAULT_TIME_STEP_S = 10.0
DEFAULT_TIMEOUT_S = 60.0
DEFAULT_PLANES = 10
DEFAULT_MAX_RANGE_KM = 5000.0
DEFAULT_RATE_PPS = 0.5
DEFAULT_SEED = 42


def _env_info() -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "cpus": os.cpu_count(),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    try:
        import psutil  # type: ignore[import-untyped]

        info["ram_gb"] = round(psutil.virtual_memory().total / 1e9, 2)
    except ImportError:
        info["ram_gb"] = None
    return info


def _effective_planes(n_sats: int, requested_planes: int) -> int:
    planes = max(1, min(requested_planes, n_sats))
    if n_sats % planes == 0:
        return planes
    divisor = math.gcd(n_sats, planes)
    return divisor if divisor >= 1 else 1


def _build_scenario_dict(
    tle_path: Path,
    n_sats: int,
    planes: int,
    protocol: str,
    seed: int,
    duration_s: float,
    time_step_s: float,
    max_range_km: float,
    rate_pps: float,
) -> Dict[str, Any]:
    if n_sats < 2:
        raise ValueError("n_sats must be at least 2")
    src = "SYN-LEO-90001"
    dst = f"SYN-LEO-{90000 + max(2, n_sats // 2)}"
    start_s = min(2.0, duration_s * 0.2)
    flow_duration_s = max(0.5, duration_s - start_s - min(2.0, duration_s * 0.1))
    return {
        "name": f"bench_{protocol}_n{n_sats}_s{seed}",
        "start_time_utc": "2026-01-01T00:00:00Z",
        "duration_s": float(duration_s),
        "time_step_s": float(time_step_s),
        "tle_path": str(tle_path.resolve()),
        "tle_snapshot_id": f"synthetic_walker_n{n_sats}_p{planes}",
        "max_sats": int(n_sats),
        "protocol": protocol,
        "seed": int(seed),
        "ground_sites": [],
        "link": {
            "max_range_km": float(max_range_km),
            "min_elevation_deg": 25.0,
            "capacity_mbps": 100.0,
            "loss_prob": 0.0,
            "queue_limit": 64,
        },
        "traffic": [
            {
                "flow_id": "f0",
                "source": src,
                "destination": dst,
                "start_s": float(start_s),
                "duration_s": float(flow_duration_s),
                "rate_pps": float(rate_pps),
                "packet_size_bytes": 512,
            }
        ],
    }


def _run_worker(scenario_path: Path, result_path: Path) -> None:
    t0 = time.perf_counter()
    metrics = run_scenario(scenario_path)
    wall_s = time.perf_counter() - t0
    summary = metrics.summary_dict()
    conservation_ok = (
        summary["packets_sent"]
        == summary["packets_delivered"] + summary["packets_dropped"] + summary["packets_residual"]
    )
    payload = {
        "sim_wall_s": wall_s,
        "conservation_ok": conservation_ok,
        "summary": summary,
    }
    result_path.write_text(json.dumps(payload), encoding="utf-8")


def run_benchmark(
    sizes: Sequence[int] = DEFAULT_SIZES,
    protocols: Sequence[str] = DEFAULT_PROTOCOLS,
    duration_s: float = DEFAULT_DURATION_S,
    time_step_s: float = DEFAULT_TIME_STEP_S,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    planes: int = DEFAULT_PLANES,
    max_range_km: float = DEFAULT_MAX_RANGE_KM,
    rate_pps: float = DEFAULT_RATE_PPS,
    seed: int = DEFAULT_SEED,
    out_dir: Optional[str | Path] = None,
    quiet: bool = False,
) -> List[Dict[str, Any]]:
    """Execute the protocol benchmark matrix with an isolated subprocess timeout per case."""
    results: List[Dict[str, Any]] = []
    child_env = dict(os.environ)
    existing_pp = child_env.get("PYTHONPATH", "")
    child_env["PYTHONPATH"] = f"{ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(ROOT)

    if not quiet:
        print(
            f"{'protocol':22s} {'N':>5} {'status':>9} {'wall_s':>9} "
            f"{'deliv':>7} {'sent':>6} {'ctrl_tx':>9} {'events':>9}"
        )

    with tempfile.TemporaryDirectory(prefix="satcom_bench_") as tmp:
        tmp_dir = Path(tmp)
        for n in sizes:
            eff_planes = _effective_planes(n, planes)
            tle_path = tmp_dir / f"walker_{n}.tle"
            write_walker_tle_file(tle_path, n_sats=n, n_planes=eff_planes)

            for proto in protocols:
                scn_dict = _build_scenario_dict(
                    tle_path=tle_path,
                    n_sats=n,
                    planes=eff_planes,
                    protocol=proto,
                    seed=seed,
                    duration_s=duration_s,
                    time_step_s=time_step_s,
                    max_range_km=max_range_km,
                    rate_pps=rate_pps,
                )
                scn_path = tmp_dir / f"scn_{proto}_{n}.json"
                res_path = tmp_dir / f"res_{proto}_{n}.json"
                scn_path.write_text(json.dumps(scn_dict), encoding="utf-8")
                if res_path.exists():
                    res_path.unlink()

                cmd = [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--_worker-scenario",
                    str(scn_path),
                    "--_worker-result",
                    str(res_path),
                ]

                t0 = time.perf_counter()
                row: Dict[str, Any] = {
                    "protocol": proto,
                    "protocol_role": (
                        "benchmark_only"
                        if proto
                        in {
                            "predictive",
                            "instantaneous_shortest_path",
                            "oracle",
                            "predictive_oracle",
                        }
                        else "candidate"
                    ),
                    "n_sats": int(n),
                    "n_planes": int(eff_planes),
                    "duration_s": float(duration_s),
                    "time_step_s": float(time_step_s),
                    "timeout_s": float(timeout_s),
                    "seed": int(seed),
                    "status": "unknown",
                    "timed_out": False,
                    "wall_s": None,
                    "proc_wall_s": None,
                    "packets_sent": None,
                    "packets_delivered": None,
                    "packets_dropped": None,
                    "packets_residual": None,
                    "delivery_ratio": None,
                    "mean_latency_s": None,
                    "control_sent": None,
                    "control_bytes_sent": None,
                    "control_airtime_tx": None,
                    "control_airtime_bytes": None,
                    "peak_state_bytes_total": None,
                    "events_processed": None,
                    "conservation_ok": None,
                    "error": None,
                }
                try:
                    proc = subprocess.run(
                        cmd,
                        env=child_env,
                        timeout=timeout_s,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    proc_wall_s = time.perf_counter() - t0
                    row["proc_wall_s"] = proc_wall_s
                    if proc.returncode != 0:
                        row["status"] = "error"
                        row["wall_s"] = proc_wall_s
                        row["error"] = (proc.stderr or proc.stdout).strip()
                    else:
                        worker = json.loads(res_path.read_text(encoding="utf-8"))
                        summary = worker["summary"]
                        row["status"] = "ok"
                        row["wall_s"] = float(worker["sim_wall_s"])
                        row["conservation_ok"] = bool(worker["conservation_ok"])
                        for key in (
                            "packets_sent",
                            "packets_delivered",
                            "packets_dropped",
                            "packets_residual",
                            "delivery_ratio",
                            "mean_latency_s",
                            "control_sent",
                            "control_bytes_sent",
                            "control_airtime_tx",
                            "control_airtime_bytes",
                            "peak_state_bytes_total",
                            "events_processed",
                        ):
                            row[key] = summary.get(key)
                except subprocess.TimeoutExpired:
                    elapsed = time.perf_counter() - t0
                    row["status"] = "timeout"
                    row["timed_out"] = True
                    row["wall_s"] = elapsed
                    row["proc_wall_s"] = elapsed
                    row["error"] = f"Timed out after {timeout_s:g}s"

                results.append(row)
                if not quiet:
                    deliv_str = (
                        f"{row['delivery_ratio']:7.3f}"
                        if isinstance(row["delivery_ratio"], (int, float))
                        else f"{'—':>7}"
                    )
                    sent_str = (
                        f"{row['packets_sent']:6d}"
                        if isinstance(row["packets_sent"], int)
                        else f"{'—':>6}"
                    )
                    ctrl_str = (
                        f"{row['control_sent']:9d}"
                        if isinstance(row["control_sent"], int)
                        else f"{'—':>9}"
                    )
                    ev_str = (
                        f"{row['events_processed']:9d}"
                        if isinstance(row["events_processed"], int)
                        else f"{'—':>9}"
                    )
                    wall_val = row["wall_s"] if row["wall_s"] is not None else 0.0
                    print(
                        f"{proto:22s} {n:5d} {row['status']:>9} {wall_val:9.3f} "
                        f"{deliv_str} {sent_str} {ctrl_str} {ev_str}",
                        flush=True,
                    )

    if out_dir is not None:
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        csv_path = out_path / "bench_protocols.csv"
        if results:
            fieldnames = list(results[0].keys())
            with csv_path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(results)
        json_payload = {
            "environment": _env_info(),
            "parameters": {
                "sizes": [int(n) for n in sizes],
                "protocols": list(protocols),
                "duration_s": float(duration_s),
                "time_step_s": float(time_step_s),
                "timeout_s": float(timeout_s),
                "planes": int(planes),
                "max_range_km": float(max_range_km),
                "rate_pps": float(rate_pps),
                "seed": int(seed),
            },
            "disclaimer": (
                "Synthetic Walker constellation; simplified routing models. "
                "predictive is a zero-control benchmark, not a deployable baseline."
            ),
            "results": results,
        }
        (out_path / "bench_protocols.json").write_text(
            json.dumps(json_payload, indent=2) + "\n", encoding="utf-8"
        )

    return results


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark routing protocols on synthetic Walker")
    parser.add_argument("--sizes", default=",".join(str(n) for n in DEFAULT_SIZES))
    parser.add_argument("--protocols", default=",".join(DEFAULT_PROTOCOLS))
    parser.add_argument("--duration", type=float, default=DEFAULT_DURATION_S)
    parser.add_argument("--time-step", type=float, default=DEFAULT_TIME_STEP_S)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--planes", type=int, default=DEFAULT_PLANES)
    parser.add_argument("--max-range", type=float, default=DEFAULT_MAX_RANGE_KM)
    parser.add_argument("--rate", type=float, default=DEFAULT_RATE_PPS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", default=None, help="Optional directory to save CSV/JSON outputs")
    parser.add_argument("--_worker-scenario", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--_worker-result", default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args._worker_scenario is not None:
        if args._worker_result is None:
            raise ValueError("--_worker-result is required with --_worker-scenario")
        _run_worker(Path(args._worker_scenario), Path(args._worker_result))
        return 0

    sizes = [int(item) for item in args.sizes.split(",") if item.strip()]
    protocols = [item.strip() for item in args.protocols.split(",") if item.strip()]
    run_benchmark(
        sizes=sizes,
        protocols=protocols,
        duration_s=args.duration,
        time_step_s=args.time_step,
        timeout_s=args.timeout,
        planes=args.planes,
        max_range_km=args.max_range,
        rate_pps=args.rate,
        seed=args.seed,
        out_dir=args.out,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
