"""Browser-level responsive and visual regression checks for the Streamlit GUI."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageStat
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
WIDTHS = [(1280, 800), (1440, 1000), (1920, 1080)]
PAGES = [("Scenario", "◈  Scenario"), ("Globe", "◎  Globe"), ("Metrics", "▦  Metrics"), ("Compare", "⇄  Compare"), ("History", "◷  History"), ("Live", "⌁  Live")]
BROWSER = os.environ.get("CHROME_BIN", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _assert_accessibility(page) -> None:
    violations = page.evaluate("""async () => (await axe.run(document, {runOnly: {type:'tag', values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}})).violations.filter(v => ['critical','serious'].includes(v.impact))""")
    assert not violations, violations


def _capture_page(page, width: int, height: int, state: str, name: str) -> None:
    page.set_viewport_size({"width": width, "height": height})
    page.evaluate("document.querySelector('[data-testid=stMain]').scrollTo(0, 0)")
    page.wait_for_timeout(700)
    diagnostics = page.evaluate("""() => {
      const chips = [...document.querySelectorAll('.satcom-chip, .satcom-status')].map(x => x.getBoundingClientRect());
      const overlap = chips.some((a, i) => chips.slice(i+1).some(b => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top));
      const kpis = [...document.querySelectorAll('.satcom-kpi-value')].map(x => x.scrollWidth > x.clientWidth);
      const header = document.querySelector('.satcom-header');
      const segBtn = [...document.querySelectorAll('button')].find(b => b.innerText.includes('Scenario'));
      const nav = document.querySelector('[data-testid*=segmented_controlActive]')?.closest('[role=radiogroup]') || segBtn?.closest('[data-testid]') || segBtn?.parentElement?.parentElement || header;
      const hr = header.getBoundingClientRect(), nr = nav.getBoundingClientRect();
      const main = document.querySelector('[data-testid="stMain"]');
      const mr = main.getBoundingClientRect();
      const documentHeaderTop = hr.top - mr.top + main.scrollTop, documentHeaderBottom = hr.bottom - mr.top + main.scrollTop;
      const headerVisible = hr.top >= mr.top && hr.bottom <= mr.bottom && documentHeaderTop >= 0;
      const toolbarHidden = getComputedStyle(document.querySelector('header[data-testid="stHeader"]')).display === 'none';
      const overflowChildren = [...header.querySelectorAll('*')].filter(x => x.scrollHeight > x.clientHeight + 1).length;
      return {docWidth: document.documentElement.scrollWidth, viewWidth: innerWidth, overlap, kpis, headerVisible, toolbarHidden, headerNavOverlap: hr.bottom > nr.top, overflowChildren, headerHeight: hr.height, headerTop: documentHeaderTop, headerBottom: documentHeaderBottom};
    }""")
    assert diagnostics["docWidth"] <= diagnostics["viewWidth"], diagnostics
    assert not diagnostics["overlap"], diagnostics
    assert not any(diagnostics["kpis"]), diagnostics
    assert diagnostics["headerVisible"] and diagnostics["toolbarHidden"] and not diagnostics["headerNavOverlap"], diagnostics
    assert diagnostics["overflowChildren"] == 0, diagnostics
    out = ROOT / "docs" / "gui_after_pass3" / str(width)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{state}-{name.lower()}.png"
    page.screenshot(path=str(path), full_page=True, animations="disabled")
    baseline = ROOT / "tests" / "gui" / "baselines_pass3" / str(width) / f"{state}-{name.lower()}.png"
    baseline.parent.mkdir(parents=True, exist_ok=True)
    if os.environ.get("UPDATE_GUI_BASELINES") == "1" or not baseline.exists():
        shutil.copy2(path, baseline)
    else:
        actual, expected = Image.open(path).convert("RGBA"), Image.open(baseline).convert("RGBA")
        assert actual.size == expected.size, f"Screenshot dimensions changed: {path}"
        diff = ImageChops.difference(actual, expected)
        changed = sum(1 for pixel in diff.getdata() if pixel != (0, 0, 0, 0))
        assert changed / (actual.width * actual.height) <= 0.01, f"Visual regression >1%: {path} ({changed / (actual.width * actual.height):.2%})"


@pytest.mark.skipif(not Path(BROWSER).exists(), reason="Google Chrome is not installed")
def test_responsive_pages_and_axe(tmp_path):
    port = _free_port()
    env = dict(os.environ, PYTHONPATH=str(ROOT), SATCOM_OUTPUT_DIR=str(tmp_path / "outputs"))
    proc = subprocess.Popen([sys.executable, "-m", "streamlit", "run", "gui/app.py", "--server.headless=true", f"--server.port={port}"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        import urllib.request
        for _ in range(90):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1).close()
                break
            except Exception:
                if proc.poll() is not None:
                    raise RuntimeError("Streamlit exited before startup")
                time.sleep(1)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=BROWSER)
            page = browser.new_page(viewport={"width": 1440, "height": 1000}, reduced_motion="reduce")
            console_errors = []
            page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: console_errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{port}", wait_until="networkidle", timeout=120000)
            page.get_by_text("SATCOM PROTOCOL LAB", exact=False).first.wait_for()
            page.add_script_tag(url="https://cdnjs.cloudflare.com/ajax/libs/axe-core/4.10.3/axe.min.js")
            for width, height in WIDTHS:
                for name, label in PAGES:
                    page.get_by_role("button", name=label).click()
                    page.wait_for_timeout(250)
                    _capture_page(page, width, height, "empty", name)
            page.get_by_role("button", name="◈  Scenario").click()
            duration = page.get_by_label("Duration · s")
            duration.fill("15")
            page.get_by_text("all three", exact=True).click()
            page.get_by_role("button", name="▶  Run simulation").click(no_wait_after=True)
            loading_path = ROOT / "docs" / "gui_after_pass3" / "loading-run.png"
            try:
                page.locator(".satcom-skeleton-kpi_card").first.wait_for(timeout=3000)
                loading_path.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(loading_path), full_page=True, animations="disabled")
            except Exception:
                pass
            page.get_by_text("Simulation complete", exact=False).wait_for(timeout=240000)
            for width, height in WIDTHS:
                for name, label in PAGES:
                    page.get_by_role("button", name=label).click()
                    if name == "Globe":
                        try:
                            page.locator(".satcom-skeleton-globe").first.wait_for(timeout=5000)
                            page.screenshot(path=str(ROOT / "docs" / "gui_after_pass3" / "loading-globe.png"), full_page=True, animations="disabled")
                        except Exception:
                            pass
                    page.wait_for_timeout(500)
                    if name == "Globe" and width == 1280:
                        page.locator(".js-plotly-plot canvas").first.wait_for(timeout=60000)
                        assert page.locator(".js-plotly-plot").count() == 1
                        info = page.evaluate("""() => {const gd=document.querySelector('.js-plotly-plot');return {canvases:gd.querySelectorAll('canvas').length,bytes:new TextEncoder().encode(JSON.stringify({data:gd.data,frames:gd._transitionData?gd._transitionData._frames:[]})).length,traceCount:gd.data.length}}""")
                        assert info["canvases"] == 1 and info["bytes"] > 1000 and info["traceCount"] > 3, info
                        canvas_path = ROOT / "docs" / "gui_after_pass3" / "globe-example-1280.png"
                        canvas_path.parent.mkdir(parents=True, exist_ok=True)
                        page.locator(".js-plotly-plot").screenshot(path=str(canvas_path), animations="disabled")
                        canvas_image = Image.open(canvas_path).convert("RGB")
                        left, top = int(canvas_image.width * .2), int(canvas_image.height * .1)
                        right, bottom = int(canvas_image.width * .8), int(canvas_image.height * .9)
                        variance = sum(ImageStat.Stat(canvas_image.crop((left, top, right, bottom))).var)
                        assert variance > 300, f"Globe render area appears blank (variance={variance})"
                        assert page.get_by_text("Rendering 14 satellites", exact=False).count() == 1
                        (ROOT / "docs" / "gui_after_pass3" / "globe-diagnostics.json").write_text(json.dumps({**info, "canvas_pixel_variance": variance, "screenshot": canvas_path.name}, indent=2), encoding="utf-8")
                    if width == 1280:
                        _assert_accessibility(page)
                    _capture_page(page, width, height, "post-run", name)
            page.get_by_role("button", name="▦  Metrics").click()
            page.keyboard.press("/")
            assert page.evaluate("""document.activeElement.matches('input') && !!document.activeElement.closest('[data-testid="stTextInput"]')""")
            page.evaluate("document.activeElement.blur()")
            page.keyboard.press("?")
            page.get_by_text("Keyboard shortcuts", exact=True).last.wait_for(timeout=5000)
            page.keyboard.press("?")
            page.keyboard.press("1")
            page.get_by_text("Scenario configuration", exact=True).wait_for(timeout=5000)
            page.keyboard.press("6")
            page.get_by_text("Live satellite catalog", exact=True).wait_for(timeout=5000)
            live_cap = page.get_by_role("slider", name="Satellite cap")
            live_cap.focus()
            for _ in range(5):
                page.keyboard.press("ArrowRight")
            assert live_cap.get_attribute("aria-valuenow") == "1000"
            page.get_by_text(re.compile(r"Rendering (?:9\d\d|1,000) satellites"), exact=False).wait_for(timeout=90000)
            page.locator(".js-plotly-plot canvas").first.wait_for(timeout=60000)
            live_info = page.evaluate("""() => {const plots=[...document.querySelectorAll('.js-plotly-plot')].filter(p=>p.getClientRects().length);const p=plots[0];return {visible_plots:plots.length,visible_canvases:plots.reduce((n,p)=>n+p.querySelectorAll('canvas').length,0),traces:p.data.length,figure_json_bytes:new TextEncoder().encode(JSON.stringify({data:p.data,frames:p._transitionData?._frames||[]})).length}}""")
            assert live_info["visible_plots"] == 1 and live_info["visible_canvases"] == 1 and live_info["traces"] >= 5, live_info
            live_canvas_path = ROOT / "docs" / "gui_after_pass3" / "live-1000.png"
            live_canvas_path.parent.mkdir(parents=True, exist_ok=True)
            page.locator(".js-plotly-plot:visible").first.screenshot(path=str(live_canvas_path), animations="disabled", timeout=60000)
            live_image = Image.open(live_canvas_path).convert("RGB")
            live_variance = sum(ImageStat.Stat(live_image.crop((int(live_image.width * .2), int(live_image.height * .1), int(live_image.width * .8), int(live_image.height * .9)))).var)
            assert live_variance > 300, "1,000-satellite live canvas appears blank"
            (ROOT / "docs" / "gui_after_pass3" / "live-1000-diagnostics.json").write_text(json.dumps({**live_info, "canvas_pixel_variance": live_variance, "screenshot": live_canvas_path.name}, indent=2), encoding="utf-8")
            page.keyboard.press("2")
            page.get_by_text("Network globe", exact=True).wait_for(timeout=5000)
            slider = page.get_by_role("slider", name="Time scrubber · interpolated positions")
            previous_time = slider.get_attribute("aria-valuenow")
            slider.focus()
            page.keyboard.press("ArrowRight")
            page.wait_for_function("({selector, previous}) => document.querySelector(selector)?.getAttribute('aria-valuenow') !== previous", arg={"selector": '[data-testid="stSlider"] [aria-label^="Time scrubber"]', "previous": previous_time}, timeout=5000)
            assert not console_errors, console_errors
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
