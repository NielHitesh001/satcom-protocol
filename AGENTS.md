# Agent.md – Coding Agent Instructions for satcom-protocol
**Version:** 2026-12-10 (post Phase 2 / 4 / 5 completion)

**Repository:** satcom-protocol  
**Purpose:** Strict operating rules for any coding agent working on this codebase.

---

## 0. Current Project State (Read First)

As of the latest work:

- Discrete-event engine with real propagation + serialization delays is in place.
- Packet conservation invariant is enforced:  
  `sent == delivered + dropped + residual`
- AODV has intermediate RREP, precursor tracking, and RERR.
- OLSR has topology/neighbor expiry (`hold_time_s`) and bounded `seen_tc`.
- Spatial hash + `edge_index` O(1) lookup exist.
- Connectivity-aware traffic generation and fair multi-protocol matrix (Phase 5) exist.
- Scale profiling and full-scale synthetic Walker runners exist.
- Test suite is green (currently ~44+ tests).

**Do not re-implement what already works.** Extend it carefully.

---

## 1. Non-Negotiable Invariants

1. **Packet conservation**  
   At the end of every run:  
   `sent == delivered + dropped + residual`  
   Residual = packets still buffered (AODV) or in-flight when the simulation ends.  
   Never collapse residual into dropped.

2. **Oracle vs Practical**  
   - `PredictiveProtocol` (oracle) = perfect future knowledge, zero control cost → **benchmark only**.  
   - `PracticalPredictiveProtocol` = only current topology + range-rate lifetime.  
   Never give the practical protocol future snapshots.

3. **Discrete-event semantics**  
   - Keep the chronological `heapq` event queue.  
   - Never force propagation delay to 0.  
   - Respect existing event priority order.

4. **Honest documentation**  
   - Label all protocols as simplified.  
   - Never claim RFC compliance or “flight software”.  
   - Update `docs/AUDIT.md` / relevant `PHASE*.md` when behaviour changes.

5. **Tests are mandatory**  
   Every behavioural change requires tests.  
   Final command before finishing:  
   ```bash
   PYTHONPATH=. pytest tests/ -q
   ```

---

## 2. Architecture Rules

### Core files – treat as high-sensitivity

| File                    | Rule |
|-------------------------|------|
| `engine.py`             | Highest sensitivity. Prefer minimal, targeted edits. |
| `links.py`              | Keep `edge_index` and spatial-hash correctness. |
| `routing/base.py`       | Do not break the `RoutingProtocol` interface. |
| `metrics.py`            | Missing latency values must stay `None`, never `0.0`. |
| `config.py`             | Strict validation is intentional – do not weaken it. |

### Protocol contract (must implement)

```python
on_link_change(time_s, u, v, up)
on_packet(time_s, node, packet) -> Optional[str]   # next hop or None
next_hop(node, destination, time_s) -> Optional[str]
state_size(node) -> int
```

All control messages must go through `account_control(...)`.

---

## 3. How to Extend the Codebase Safely

### Adding or improving a routing protocol
1. Inherit from `RoutingProtocol`.
2. Register in `engine._make_protocol`.
3. Add to the allowed protocol list in `config.py`.
4. Use `account_control` for every control message.
5. Write dedicated tests (see existing `test_routing_phase2.py` style).
6. Document simplifications.

### Changing the engine
- Prefer small, surgical patches.
- When touching queues, TTL, or residual accounting, add or extend tests in `test_engine_invariants.py`.
- Always keep the conservation check at the end of `Simulator.run()`.

### Topology / scale work
- Spatial hash must remain equivalent to brute force (existing tests).
- New scale scripts belong under `experiments/`.
- For N ≥ 200 prefer spatial index; keep the auto-threshold logic.

### Metrics & experiments
- New metrics must handle the empty-observation case with `None`.
- Multi-seed / matrix runners must verify workload fingerprints when claiming “fair comparison”.
- Report sample size and confidence intervals honestly.

---

## 4. Coding Style

- Clarity over cleverness.
- Type hints required on new public functions.
- Deterministic behaviour (seeded RNG, sorted iteration when order matters).
- Deep-copy packets when forwarding.
- New features should be opt-in (scenario YAML or constructor flags).
- Prefer small, reviewable changes over large rewrites.

---

## 5. Forbidden Actions

- Do **not** remove residual packet accounting.
- Do **not** force propagation delay to zero.
- Do **not** make the oracle look like a practical baseline in result tables without clear labelling.
- Do **not** silently change default scenario behaviour.
- Do **not** add heavy new dependencies without strong justification.
- Do **not** rewrite the entire engine “for cleanliness” unless explicitly asked.
- Do **not** claim the simulator models real Starlink RF, MAC, or flight software.
- Do **not** leave tests failing.

---

## 6. Required Workflow

**Before coding**
1. Read `docs/AUDIT.md` and the relevant `PHASE*.md`.
2. Identify which tests cover the area you will touch.
3. Confirm the change does not violate any invariant above.

**While coding**
- Make the smallest change that achieves the goal.
- Keep the packet conservation invariant intact at all times.
- Prefer extending existing helpers over inventing parallel mechanisms.

**After coding**
```bash
PYTHONPATH=. pytest tests/ -q
PYTHONPATH=. python run_example.py   # optional sanity check
```
- Update documentation if behaviour or results change.
- If you fixed a correctness bug, briefly describe the previous wrong behaviour in the docs or commit message.

---

## 7. Decision Hierarchy (when trade-offs appear)

1. Correctness of event model + packet accounting  
2. Scientific honesty (oracle vs practical, residual vs drop)  
3. Test coverage  
4. Clarity and maintainability  
5. Performance  
6. Feature completeness  

---

## 8. Useful Commands

```bash
pip install -r requirements.txt
PYTHONPATH=. pytest tests/ -q
PYTHONPATH=. python run_example.py

# Multi-seed / matrix style
PYTHONPATH=. python -m experiments.runner ...
PYTHONPATH=. python -m experiments.phase5_matrix ...
PYTHONPATH=. python -m experiments.scale_profile --sizes 50,100,200
```

---

**End of Instructions**

Follow these rules strictly.  
When the user requests a feature that would violate an invariant, propose a compliant alternative instead of implementing the violation.
