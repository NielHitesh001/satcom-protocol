"""Tests for the optional engine observer and config mapping input."""

from __future__ import annotations

import json
from pathlib import Path

from config import Scenario, dump_scenario, load_scenario
from engine import Simulator, run_scenario
from gui.runner import run_gui_scenario
from gui.views.run_history import load_run_history


ROOT = Path(__file__).resolve().parents[1]


def _small_config() -> dict:
    """Return a short, reproducible scenario mapping for GUI hook tests."""
    scenario = load_scenario(ROOT / "scenarios" / "example.yaml")
    config = scenario.to_dict()
    config.update({"name": "gui_hook_test", "duration_s": 30, "time_step_s": 15, "max_sats": 8, "protocol": "predictive"})
    config["traffic"] = []
    return config


def test_config_dict_yaml_round_trip(tmp_path):
    config = _small_config()
    yaml_path = tmp_path / "scenario.yaml"
    dump_scenario(config, yaml_path)
    loaded = load_scenario(yaml_path)
    assert loaded.to_dict() == Scenario.from_dict(config).to_dict()


def test_run_scenario_accepts_config_mapping_and_collects_epochs(tmp_path):
    config = _small_config()
    observed = []
    metrics = run_scenario(config, on_step=lambda time_s, state: observed.append((time_s, state)))
    assert len(observed) == 3
    assert [time for time, _ in observed] == [0.0, 15.0, 30.0]
    time_s, state = observed[0]
    assert time_s == 0.0
    assert state["positions"]
    assert isinstance(state["links"], list)
    assert isinstance(state["ground_links"], list)
    assert set(state["flow_counts"]) == set()
    assert set(state["routing_state"]) == set(state["positions"])
    assert all(set(value) == {"entries", "bytes"} for value in state["routing_state"].values())
    assert all(value["entries"] >= 0 and value["bytes"] >= 0 for value in state["routing_state"].values())
    assert metrics.summary_dict()["packets_sent"] == 0


def test_protocol_routing_state_accessor_matches_existing_tables():
    """Read-only snapshots report the existing route count and byte estimate."""
    config = _small_config()
    for protocol in ("aodv", "olsr", "predictive", "practical_predictive"):
        config["protocol"] = protocol
        simulator = Simulator(Scenario.from_dict(config))
        for node in simulator.nodes:
            state = simulator.protocol.routing_state(node, 0.0)
            assert state["bytes"] == simulator.protocol.state_size(node)
            if hasattr(simulator.protocol, "routing_table"):
                assert state["entries"] == len(simulator.protocol.routing_table[node])
            else:
                assert state["entries"] == len(simulator.protocol.schedules[0.0].get(node, {}))


def test_gui_runner_collects_expected_snapshot_count(tmp_path):
    result = run_gui_scenario(_small_config(), "predictive", tmp_path, snapshot_every=1)
    assert len(result["snapshots"]) == 3
    assert [item["time_s"] for item in result["snapshots"]] == [0.0, 15.0, 30.0]


def test_manifest_loader_reads_run_example_style_artifacts(tmp_path):
    config = _small_config()
    run_scenario(config, output_dir=tmp_path)
    loaded = load_run_history(tmp_path)
    assert len(loaded) == 1
    assert loaded[0]["summary"]["scenario"] == "gui_hook_test"
    assert Path(loaded[0]["manifest"]).exists()
    assert Path(loaded[0]["flow_csv"]).exists()
    manifest = json.loads(Path(loaded[0]["manifest"]).read_text())
    assert manifest["protocol"] == "predictive"
