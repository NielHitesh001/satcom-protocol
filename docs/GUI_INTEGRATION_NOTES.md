# GUI Integration Notes

## Recorded baseline and default-path check

Before GUI changes, `PYTHONPATH=. pytest tests/ -q` passed **90 tests**. The
`PYTHONPATH=. python run_example.py` baseline produced predictive **39/39**,
OLSR **38/39**, and AODV **39/39** packet deliveries (zero residual packets for
those runs). After adding the optional observer, all six example flow CSV and
manifest files had byte-identical SHA-256 hashes to that baseline when running
with the default `on_step=None` path.

## `run_scenario` and returned metrics

Current signature:

```python
run_scenario(
    path: str | Path | dict[str, Any] | Scenario,
    output_dir: str | Path | None = None,
    on_step: Callable[[float, dict[str, Any]], None] | None = None,
) -> RunMetrics
```

The first argument accepts a YAML/JSON path, a config mapping, or a validated
`Scenario`. An optional output directory receives the existing flow CSV and
manifest. `on_step` is called at each topology epoch as
`on_step(time_s, state)`. Its state contains satellite and ground-site ECEF
positions in km, all active links `(a, b, range_km)`, the subset of ground
links, sent/delivered/dropped flow counts accumulated since the previous
epoch, and actual protocol next-hop paths for configured flows when a path is
available. The callback is observational; the default `None` path does not
collect or copy positions.

`RunMetrics.summary_dict()` exposes the run summary as a dictionary:

- Identity and workload: `scenario`, `protocol`, `seed`, `tle_id`, `duration_s`.
- Packet outcomes: `packets_sent`, `packets_delivered`, `packets_dropped`,
  `packets_residual`, `delivery_ratio`, `loss_ratio`.
- Performance: mean/median/p95/p99 latency, `mean_hops`, `goodput_bps`,
  `data_bytes_injected`, and `data_bytes_delivered`.
- Control cost: `control_sent`, `control_recv`, generated and airtime bytes,
  airtime transmissions, control losses, serialization time, estimates,
  counts/bytes by type, control model, and ratios.
- Routing: `route_changes`, `mean_discovery_s`, `peak_state_bytes_total`.
- Runtime: `events_processed`.

Missing latency, hop, discovery, and undefined ratio values remain `None`.
`RunMetrics.flows` maps flow IDs to `FlowMetrics`, with packet fate counts,
per-delivery `latencies_s` and `hop_counts`, plus delivery/loss ratios and
latency/hop summary properties. `to_csv()` writes the per-flow summaries;
`write_manifest()` writes `summary_dict()` as JSON.

## Scenario YAML schema

The schema is `Scenario.from_dict()` plus the nested dataclasses in
`config.py`. “Required” means no default in the loader/dataclass.

| YAML key | Type | Default / notes |
|---|---|---|
| `name` | string | `unnamed` |
| `start_time_utc` | string | Required; engine parses ISO-8601 timestamps with `datetime.fromisoformat()` |
| `duration_s` | number | Required |
| `time_step_s` | number | `10.0` |
| `tle_path` | string | Required |
| `tle_snapshot_id` | string | `unknown` |
| `ground_sites` | list of mappings | `[]`; each site below |
| `traffic` | list of mappings | `[]`; each flow below |
| `link` | mapping | `{}`; omitted members use defaults below |
| `protocol` | string | `aodv`; accepted values are declared in `config.SUPPORTED_PROTOCOLS` |
| `seed` | integer | `42` |
| `sat_subset` | list of strings or null | `null` |
| `max_sats` | positive integer or null | `50` |
| `control_sizes` | mapping or null | `null`; omitted size-model keys use model defaults |

`ground_sites` row fields:

| Field | Type | Default |
|---|---|---|
| `name` | string | Required |
| `lat_deg` | number | Required |
| `lon_deg` | number | Required |
| `alt_m` | number | `0.0` |

`traffic` row fields:

| Field | Type | Default |
|---|---|---|
| `flow_id` | string | Required |
| `source` | string | Required |
| `destination` | string | Required |
| `start_s` | number | Required |
| `duration_s` | number | Required |
| `rate_pps` | number | Required |
| `packet_size_bytes` | integer | `512` |

`link` fields:

| Field | Type | Default |
|---|---|---|
| `max_range_km` | number | `5000.0` |
| `min_elevation_deg` | number | `25.0` |
| `capacity_mbps` | number | `100.0` |
| `loss_prob` | number in `[0, 1]` | `0.0` |
| `queue_limit` | non-negative integer | `64` |

`Scenario.to_dict()` and `dump_scenario()` provide normalized mapping/YAML
round-tripping. Validation is performed by `Scenario.from_dict()` and is not
reimplemented in the GUI.

## Runtime state and GUI-only gaps

- Satellite states are loaded on `Simulator.satellites`; propagated ECEF
  positions are computed for the `time_step_s` grid during construction.
- Ground ECEF coordinates are on `Simulator.ground_positions`.
- The complete precomputed topology list is `Simulator.snapshots`; the current
  graph during an event is `_current_snapshot`, with adjacency in `.adj` and
  O(1) range/delay lookup in `.edge_index`.
- Protocol state is in `Simulator.protocol`. Protocols expose `next_hop()` and
  `state_size()`; routing tables are protocol-specific. Oracle predictive has
  future schedules, while practical predictive uses its current graph and
  range-rate estimate.
- Before this integration, `run_scenario()` did not expose per-epoch state and
  only accepted a file path. The optional observer and mapping input provide
  the positions, links, and flow deltas required by the globe and charts.
- Route paths are observed per configured flow at each topology epoch. The
  engine does not expose a full deep-copied route table history or individual
  packet path history. Between topology epochs, positions and links are not
  interpolated; this follows the simulator’s existing sampled-topology model.
- Observer flow counts are deltas at topology events. Events after the last
  topology epoch are included in final summary metrics, but do not create an
  additional topology snapshot.
- The existing flow CSV contains aggregate per-flow latency/hop statistics,
  not packet-level samples. The GUI labels histograms of those values as flow
  mean distributions.
