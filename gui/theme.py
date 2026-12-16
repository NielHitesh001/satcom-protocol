"""Shared visual tokens and Plotly styling for the SATCOM GUI."""

from __future__ import annotations

from pathlib import Path
import math
from typing import Any

import plotly.graph_objects as go
import plotly.io as pio


COLORS = {
    "background": "#0A0E17",
    "panel": "#111827",
    "panel_raised": "#151F30",
    "border": "#1F2937",
    "text": "#E5EDF7",
    "muted": "#94A3B8",
    "accent": "#22D3EE",
    "warning": "#F59E0B",
    "good": "#34D399",
    "bad": "#FB7185",
    "aodv": "#22D3EE",
    "olsr": "#A78BFA",
    "predictive": "#F59E0B",
}

PROTOCOL_COLORS = {
    "aodv": COLORS["aodv"],
    "olsr": COLORS["olsr"],
    "predictive": COLORS["predictive"],
    "practical_predictive": "#67E8F9",
}

FONT_UI = "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
FONT_MONO = "'JetBrains Mono', 'SFMono-Regular', Consolas, monospace"
SPACING_PX = (4, 8, 12, 16, 24, 32)
RADIUS_CARD_PX = 10
RADIUS_INPUT_PX = 6
STYLES_PATH = Path(__file__).with_name("styles.css")


def _make_template() -> go.layout.Template:
    """Build the shared dark Plotly template with fixed protocol colors."""
    template = go.layout.Template()
    template.layout = go.Layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": FONT_UI, "color": COLORS["text"], "size": 12},
        title={"font": {"family": FONT_UI, "size": 16, "color": COLORS["text"]}, "x": 0.02, "xanchor": "left"},
        colorway=list(PROTOCOL_COLORS.values()),
        hoverlabel={"bgcolor": COLORS["panel_raised"], "bordercolor": COLORS["border"], "font": {"family": FONT_MONO, "color": COLORS["text"], "size": 11}},
        legend={"bgcolor": "rgba(0,0,0,0)", "font": {"color": COLORS["muted"]}},
        margin={"l": 48, "r": 20, "t": 52, "b": 44},
        xaxis={"gridcolor": "rgba(148,163,184,0.12)", "zerolinecolor": "rgba(148,163,184,0.2)", "linecolor": COLORS["border"], "ticks": "outside", "tickcolor": COLORS["border"], "title": {"font": {"color": COLORS["muted"]}}},
        yaxis={"gridcolor": "rgba(148,163,184,0.12)", "zerolinecolor": "rgba(148,163,184,0.2)", "linecolor": COLORS["border"], "ticks": "outside", "tickcolor": COLORS["border"], "title": {"font": {"color": COLORS["muted"]}}},
    )
    return template


SATCOM_DARK = _make_template()
pio.templates["satcom_dark"] = SATCOM_DARK
pio.templates.default = "satcom_dark"


def protocol_color(protocol: str) -> str:
    """Return the stable color for a protocol identifier."""
    return PROTOCOL_COLORS.get(protocol.lower(), COLORS["accent"])


def format_number(value: Any, significant_digits: int = 3) -> str:
    """Format a number with grouping and a stable number of significant digits."""
    number = float(value)
    if number == 0:
        return "0"
    magnitude = abs(number)
    if magnitude >= 1000:
        decimals = significant_digits - 1 - int(math.floor(math.log10(magnitude)))
        rounded = round(number, decimals)
        return f"{rounded:,.{max(0, decimals)}f}"
    return f"{number:.{significant_digits}g}"


def delivery_status(value: Any) -> tuple[str, str]:
    """Return an accessible status label and color for a delivery ratio."""
    if value is None:
        return "NO DATA", COLORS["muted"]
    try:
        ratio = float(value)
    except (TypeError, ValueError):
        return "NO DATA", COLORS["muted"]
    if ratio >= 0.9:
        return "STRONG", COLORS["good"]
    if ratio >= 0.6:
        return "WATCH", COLORS["warning"]
    return "LOW", COLORS["bad"]
