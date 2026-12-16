"""Fixed-size shimmer placeholders used while GUI content is loading."""

from __future__ import annotations

import streamlit as st


_SIZES = {
    "kpi_card": (112, "KPI card"),
    "chart": (330, "Chart"),
    "table": (360, "Table"),
    "globe": (680, "Network globe"),
}


def render_skeleton(kind: str, count: int = 1) -> None:
    """Render one or more accessible skeletons matching final component sizes."""
    if kind not in _SIZES:
        raise ValueError(f"Unknown skeleton variant: {kind}")
    height, label = _SIZES[kind]
    blocks = "".join(f'<div class="satcom-skeleton satcom-skeleton-{kind}" style="height:{height}px" role="status" aria-label="Loading {label.lower()}"><span class="satcom-skeleton-label">Loading {label.lower()}…</span></div>' for _ in range(max(1, int(count))))
    st.markdown(blocks, unsafe_allow_html=True)


def render_run_skeleton() -> None:
    """Reserve the KPI, chart, and table space used by the post-run metrics view."""
    with st.container():
        cards = st.columns(4, gap="small")
        for column in cards:
            with column:
                render_skeleton("kpi_card")
        left, right = st.columns(2, gap="large")
        with left:
            render_skeleton("chart")
        with right:
            render_skeleton("chart")
        render_skeleton("table")
