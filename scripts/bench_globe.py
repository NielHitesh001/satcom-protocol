"""Benchmark 200-satellite globe construction and browser scrub-to-paint latency."""

from __future__ import annotations

import json
import math
import os
import statistics
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from gui.views.globe import build_globe_figure

ROOT = Path(__file__).resolve().parents[1]
CHROME = os.environ.get("CHROME_BIN", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def synthetic_snapshots(satellites: int = 200, epochs: int = 30) -> list[dict]:
    """Return deterministic snapshots on a rotating orbital shell."""
    nodes = [f"SAT-{index:03d}" for index in range(satellites)]
    snapshots = []
    for epoch in range(epochs):
        positions = {}
        for index, node in enumerate(nodes):
            angle = 2 * math.pi * index / satellites + epoch * 0.006
            inclination = 0.42 * math.sin(index * 0.13 + epoch * 0.001)
            radius = 6920 + 6 * math.sin(epoch * 0.02 + index)
            positions[node] = (radius * math.cos(angle), radius * math.sin(angle), radius * inclination)
        links = [(nodes[i], nodes[(i + 1) % satellites], 900.0) for i in range(satellites)]
        snapshots.append({"time_s": epoch * 10.0, "positions": positions, "links": links, "ground_links": [], "ground_sites": [], "route_paths": {"bench-flow": nodes[:10]}, "routing_state": {node: {"entries": 8, "bytes": 512} for node in nodes}})
    return snapshots


def main() -> None:
    snapshots = synthetic_snapshots(epochs=8)
    before = time.perf_counter()
    figure = build_globe_figure(snapshots, "aodv", "bench-flow", "Traffic route", True, True, False, False, "Plain", 0, False, "2026-01-01T00:00:00Z", 1)
    build_seconds = time.perf_counter() - before
    frame_times = []
    for frame in figure.frames:
        started = time.perf_counter()
        json.dumps(frame.to_plotly_json(), separators=(",", ":"))
        frame_times.append((time.perf_counter() - started) * 1000)
    frame_payloads = [len(json.dumps(frame.to_plotly_json(), separators=(",", ":")).encode()) for frame in figure.frames]
    complete = figure.to_json()
    payload_bytes = len(complete.encode())
    html = figure.to_html(full_html=True, include_plotlyjs=True, config={"displayModeBar": False})
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as handle:
        handle.write(html)
        html_path = Path(handle.name)
    browser_samples = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=CHROME)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(html_path.as_uri(), wait_until="load", timeout=180000)
        page.wait_for_function("window.Plotly && document.querySelector('.js-plotly-plot') && document.querySelector('.js-plotly-plot').data", timeout=180000)
        page.wait_for_timeout(1500)
        names = page.evaluate("document.querySelector('.js-plotly-plot')._transitionData._frames.map(frame => frame.name)")
        sample_names = names[:: max(1, len(names) // 25)][:25]
        for name in sample_names:
            elapsed = page.evaluate("""async name => {
              const gd=document.querySelector('.js-plotly-plot');
              const start=performance.now();
              await Plotly.animate(gd, [name], {frame:{duration:0,redraw:true},transition:{duration:0},mode:'immediate'});
              await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
              return performance.now()-start;
            }""", name)
            browser_samples.append(float(elapsed))
        browser.close()
    html_path.unlink(missing_ok=True)
    report = {
        "satellites": 200, "snapshots": len(snapshots), "frames": len(figure.frames),
        "figure_build_ms": round(build_seconds * 1000, 2),
        "frame_json_encode_ms_median": round(statistics.median(frame_times), 2),
        "frame_payload_bytes_median": int(statistics.median(frame_payloads)),
        "frame_payload_bytes_max": max(frame_payloads), "full_figure_payload_bytes": payload_bytes,
        "browser_scrub_to_paint_ms_median": round(statistics.median(browser_samples), 2),
        "browser_scrub_to_paint_ms_p95": round(sorted(browser_samples)[math.ceil(.95 * len(browser_samples)) - 1], 2),
        "browser_scrub_steps_measured": len(browser_samples),
    }
    report["targets"] = {"scrub_under_100ms": report["browser_scrub_to_paint_ms_p95"] < 100, "frame_under_2mb": report["frame_payload_bytes_max"] < 2 * 1024 * 1024}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
