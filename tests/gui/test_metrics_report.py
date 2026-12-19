import pandas as pd

from gui.theme import format_number
from gui.views.metrics_view import _fmt, _report_html


def test_metric_formatting_groups_large_numbers_and_scales_latency():
    assert format_number(12_345) == "12,300"
    assert _fmt(0.00123, " s") == "1.23 ms"
    assert _fmt(1.2345, " s") == "1.23 s"
    assert _fmt(None) == "—"


def test_report_contains_inline_static_images_and_run_context():
    run = {
        "summary": {"scenario": "sample", "protocol": "aodv", "seed": 7, "tle_id": "tle-7", "delivery_ratio": 0.75, "mean_latency_s": 0.02, "p95_latency_s": 0.04, "control_airtime_bytes": 1200},
        "config_hash": "abc123",
        "config": {"duration_s": 10},
    }
    snapshots = [{"time_s": 0, "links": [], "flow_counts": {"f": {"sent": 1, "delivered": 0}}, "routing_state": {"sat": {"entries": 2, "bytes": 64}}}, {"time_s": 10, "links": [], "flow_counts": {"f": {"sent": 1, "delivered": 1}}, "routing_state": {"sat": {"entries": 3, "bytes": 96}}}]
    flows = pd.DataFrame([{"flow_id": "f", "mean_latency_s": 0.02, "mean_hops": 3}])
    report = _report_html(run, snapshots, flows)
    assert "data:image/png;base64," in report
    assert "abc123" in report and "tle-7" in report and "sample" in report
    assert "cdn.plot.ly" not in report and "plotly.js" not in report
