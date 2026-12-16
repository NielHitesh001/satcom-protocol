# GUI Polish Audit

**Date:** 2026-12-10  
**Scope:** Streamlit and Plotly presentation only. Simulator logic and metric definitions are unchanged.

Baseline screenshots captured from `streamlit run gui/app.py` at 1440 × 1000:

- [Scenario / empty state](gui_before/scenario-empty.png)
- [Globe / empty state](gui_before/globe-empty.png)
- [Metrics / empty state](gui_before/metrics-empty.png)
- [Compare / empty state](gui_before/compare-empty.png)
- [Run history](gui_before/history.png)

## Findings and status

| Status | Finding | Resolution |
|---|---|---|
| [x] | Streamlit default dark theme has charcoal surfaces and no SATCOM visual identity. | Added a shared navy palette, typography, spacing, component styles, and Plotly template. |
| [x] | Scenario editor occupies the sidebar, forcing a long narrow scroll before navigation. | Moved the editor into the main Scenario workspace and kept the sidebar compact. |
| [x] | Navigation is a default vertical radio group and the page names differ from the requested workspace model. | Added icon-led horizontal page navigation: Scenario, Globe, Metrics, Compare, History. |
| [x] | Empty states are generic blue notices with no clear next step. | Added concise empty-state copy and a direct navigation action. |
| [x] | Metrics are rendered as default Streamlit metrics; long values wrap and there is no protocol context. | Added compact custom KPI cards with threshold status, units, and protocol comparison deltas when available. |
| [x] | Charts use Plotly defaults, mixed hard-coded colors, generic titles, and incomplete axis units. | Added a default `satcom_dark` template, fixed protocol palette, takeaway titles, and labeled axes. |
| [x] | Globe sphere is a plain smooth blue surface with fixed-size satellites, no context controls, and unrelated link colors. | Added an atmospheric shell, deterministic starfield, degree-scaled markers, fixed protocol colors, and compact controls. |
| [x] | Per-flow table offers basic Streamlit filtering only and dropped/latency states are not visually emphasized. | Added AgGrid sorting/filtering, a pinned flow ID, dropped-flow tint, latency bar, and CSV export. |
| [x] | Scenario inputs expose raw field names and most have no help or visible units. | Added collapsible topic sections, clearer labels, help copy, and unit suffixes. |
| [x] | Ground-site editor has no geographic preview. | Added a live 2D scattergeo preview beside the editable table. |
| [x] | Run progress is a generic progress bar and errors are shown as unstructured messages. | Added staged status messaging, safe user-facing errors, and completion/saved toasts. |
| [x] | Header omits the active scenario, seed, TLE snapshot, config hash, and run status. | Added compact metadata chips and a status pill. |
| [ ] | Loading skeletons, complete responsive validation at 1280 and 1920 px, animated route direction, and smooth-scrub measurement at 200 satellites need a browser performance pass. | Not claimed as complete; see limitations in the final report. |
| [x] | Comparison and single-run views lacked richer analytical charts. | Added normalized grouped bars, radar comparison, shared-hover delivery series, mirrored topology churn, and latency histogram with box and percentile overlays. |

## Pass 2 — open items closed with evidence

| Status | Item | Evidence / resolution |
|---|---|---|
| [x] | A1 · Loading skeletons for run and figure work. | Shared variants live in `gui/components/skeleton.py`; the run and globe cold-load captures are [loading-run.png](gui_after/loading-run.png) and [loading-globe.png](gui_after/loading-globe.png). Shimmer is disabled for reduced motion. |
| [x] | A2 · Responsive layout at three widths, empty and post-run. | Playwright checks all five pages at 1280×800, 1440×1000, and 1920×1080. It asserts document width, KPI overflow, and header chip overlap. Screenshot grids: [1280](gui_after/1280/), [1440](gui_after/1440/), [1920](gui_after/1920/). Captures are also stored in `tests/gui/baselines/`; later runs fail above 1% changed pixels. |
| [x] | A3 · Route direction and broken route state. | Globe Plotly frames advance positions, topology links, route segments, and a packet marker. Scrubbing rebuilds against the selected recorded topology epoch; missing routes show a dashed red ghost. Reduced-motion mode disables playback and leaves a static marker. |
| [x] | A4 · 200-satellite scrub benchmark. | `scripts/bench_globe.py`: 200 satellites, 8 snapshots, 29 frames; figure construction 279.85 ms; median frame payload 61,350 B, maximum 61,435 B; full initial figure 2,928,650 B; browser scrub-to-paint median 82.6 ms, p95 91.8 ms across 25 steps. The per-frame payload and p95 scrub targets pass. |
| [x] | B1 · Optional routing state observer contract. | `routing_state` is added only to the observer state. Each built-in protocol reads existing state through a read-only accessor; the GUI shows entry and byte counts in satellite hover and a time series. `tests/test_engine_hooks.py` checks accessors. With `on_step=None`, both example outputs are byte-identical (hashes below). |
| [x] | B2 · Smooth presentation positions. | `gui/orbits.py` uses spherical interpolation of direction plus orbital-radius interpolation; ground sites remain fixed. The globe caption reports that positions are interpolated and topology updates at the captured Δt. Unit tests cover radius and discrete topology. |
| [x] | B3 · Offline day/night Earth. | Bundled NASA Blue Marble and 2016 Black Marble JPEGs are 226 KB and 135 KB. Sources and credits are in [CREDITS.md](../gui/assets/CREDITS.md); the plain shaded sphere remains the fallback. |
| [x] | C · Number formatting and component state matrix. | Metrics use tabular numerals, grouped values, three significant digits, smaller units, and latency auto-scaling between ms and s. [Component state matrix](../gui/components/README.md) documents idle/loading/empty/error/success for KPI, charts, tables, and globe. |
| [x] | C · Interaction feedback, keyboard, and cross-links. | Focus-visible, pressed, disabled, and reduced-motion styles are in `gui/styles.css`. Space, arrows, 1–5, `/`, and `?` shortcuts are installed in `gui/components/shortcuts.py`. Flow selection carries `flow`, `time`, and `page` in URL parameters; satellite selection carries `satellite` and filters Metrics. |
| [x] | C · Comparison summary and report export. | Compare computes factual highest delivery-ratio and lowest p95-latency lines from run data. Metrics exports a standalone HTML report with inline static PNG charts, KPIs, scenario config, seed, TLE, hash, and flow table. |
| [x] | D · Automated quality gates. | Playwright captures and checks the responsive matrix, runs axe-core 4.10.3 on each page in empty and post-run states (zero serious/critical issues), checks keyboard search/help, and compares screenshots against baselines with a 1% threshold. Ruff and mypy checks are clean. `PYTHONPATH=. pytest tests/ -q` completed with **101 passed in 47.53 s**; this includes the responsive screenshot, axe-core, keyboard, and visual-baseline checks. |

### Simulator output parity

Ran `scenarios/example.yaml` with `on_step=None` before and after the observer extension. Both generated files compare byte-for-byte:

| Output | Before SHA-256 | After SHA-256 | Comparison |
|---|---|---|---|
| `example_small_predictive_42_flows.csv` | `f72d91bc2507ae17ab8e068c870f5b8b46dd0635de261b88cd5b3b731a6afa12` | `f72d91bc2507ae17ab8e068c870f5b8b46dd0635de261b88cd5b3b731a6afa12` | identical |
| `example_small_predictive_42_manifest.json` | `7c9e0c6231afb37d1479ae67def6c1166b9b514377243b47daaf1a7b522633ee` | `7c9e0c6231afb37d1479ae67def6c1166b9b514377243b47daaf1a7b522633ee` | identical |

### Remaining limits

- The 2.93 MB initial figure includes the Earth mesh and all animation frames. The measured incremental frame payload is about 61 KB; this benchmark stays below the requested **per-frame** 2 MB limit.
- The 200-satellite measurement uses a deterministic synthetic 8-epoch topology and the locally installed Chrome build. Different hardware and link density can change timings.
- The Playwright accessibility test loads pinned axe-core 4.10.3 from its CDN URL, so that browser test needs network access. `CHROME_BIN` can point at another installed Chromium build.
- Orbit interpolation is presentation-only. Link and route state continues to use captured simulator epochs.

## Pass 3 — diagnosis before fixes

### Issue 1 · Header slice reproduction

Captured the running pre-fix GUI at 1280×800, 1440×1000, and 1920×1080 in `docs/gui_before_pass3/header-*-before.png`. At all widths the header wrapper was in normal flow (`position: static`, `overflow: visible`, 90.1 px tall), with no fixed height. The context chips fit on one row in the empty state, and there is no safe-area or sticky offset rule.

**Root cause:** Streamlit's `header[data-testid="stHeader"]` occupies y=0–60 px and remains `display:flex; visibility:visible`. The custom `.satcom-header` begins at y=38.4 px because `.block-container` has `padding-top:1.4rem`; the eyebrow's glyph box enters the last ~3 px of Streamlit's fixed toolbar, which overlays it. Thus the text is sliced even though `.satcom-header` itself is not overflow-clipped. The current `.satcom-header` has no minimum height but is not fixed-height; `.satcom-context` already wraps, but low-priority chips do not collapse at laptop widths.

### Issue 2 · Globe diagnosis

The globe uses a single `st.plotly_chart` per Globe page (one Plotly/WebGL canvas), and `uirevision="satcom-globe"` is constant. The Earth texture is loaded server-side from `gui/assets/` through Pillow, then embedded as Plotly surface data; it is not a browser URL and does not require Streamlit static serving. `_earth_traces` is cached with `st.cache_resource`, while `build_globe_figure` serializes the Earth traces and frames again on each figure build. The prior synthetic 200-satellite benchmark measured 2,928,650 bytes for the complete figure JSON and a maximum 61,435 bytes per animation frame.

The previous browser screenshot test only covered the empty Globe state. Runtime console, payload, non-finite positions, and canvas pixels were not yet asserted for an example run. `_frame_traces` accepted every non-ground position without checking finiteness or SGP4 radius, and a missing texture silently selected the shaded fallback. Those are the code-level defects addressed below; before/after runtime evidence is added after the fixes.
