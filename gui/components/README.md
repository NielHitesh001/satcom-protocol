# Component state matrix

| Component | Idle | Loading | Empty | Error | Success |
|---|---|---|---|---|---|
| KPI cards | No run selected; workspace header stays visible. | Four fixed-height KPI skeleton cards reserve the final row. | Missing metrics render an em dash and `NO DATA`, never zero. | Scenario validation shows a concise error toast and inline message. | Value, unit, threshold label, delta, and sparkline render in a bordered card. |
| Charts | Chart title and axes describe the expected measure. | Fixed-height chart skeleton reserves the plotting area. | `st.info` explains when a historical run has no snapshots. | Globe figure errors are caught by Streamlit and the prior run remains available. | Shared dark template, explicit protocol colors, units, and hover labels render. |
| Tables | Filter and export controls are available after a run. | Fixed-height table skeleton reserves the grid. | An info or empty-state message explains that no flow rows exist. | Scenario/reader errors are shown without a Python traceback. | AgGrid supports sorting, filtering, selection, dropped-flow tint, and CSV export. |
| Globe | Controls remain visible while a run is selected. | A 680px globe skeleton reserves the plot footprint while the figure is built. | A topology-specific message explains when no snapshots were captured. | Texture fallback uses a shaded sphere if a local asset cannot be read. | Textured Earth, starfield, satellites, links, route state, and playback are shown. |
