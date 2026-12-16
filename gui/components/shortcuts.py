"""Keyboard shortcut help and document-level key bindings."""

from __future__ import annotations

import streamlit as st
import streamlit.components.v1 as components


def render_shortcuts() -> None:
    """Install lightweight keyboard navigation and expose a help dialog."""
    components.html("""<script>
    (() => {
      const doc = window.parent.document;
      if (doc.__satcomKeysInstalled) return;
      doc.__satcomKeysInstalled = true;
      const patchAccessibility = () => {
        doc.querySelectorAll('[data-testid="stNumberInputStepUp"]').forEach(el => el.setAttribute('aria-label', 'Increase value'));
        doc.querySelectorAll('[data-testid="stNumberInputStepDown"]').forEach(el => el.setAttribute('aria-label', 'Decrease value'));
        doc.querySelectorAll('[data-testid="stFileUploaderDropzoneInput"]').forEach(el => el.setAttribute('aria-label', 'Upload a YAML scenario'));
        doc.querySelectorAll('.stSidebar[aria-expanded]').forEach(el => el.removeAttribute('aria-expanded'));
        doc.querySelectorAll('[aria-haspopup="true"]').forEach(el => {
          if (el.querySelector('button')) { el.removeAttribute('aria-expanded'); el.removeAttribute('aria-haspopup'); el.removeAttribute('role'); el.removeAttribute('tabindex'); }
        });
        doc.querySelectorAll('div, section').forEach(el => {
          const style = getComputedStyle(el);
          if ((style.overflowY === 'auto' || style.overflowY === 'scroll' || style.overflowX === 'auto' || style.overflowX === 'scroll') && (el.scrollHeight > el.clientHeight + 2 || el.scrollWidth > el.clientWidth + 2) && !el.hasAttribute('tabindex')) el.setAttribute('tabindex', '0');
        });
      };
      patchAccessibility();
      new MutationObserver(patchAccessibility).observe(doc.documentElement, {subtree:true, childList:true, attributes:true, attributeFilter:['aria-expanded']});
      doc.addEventListener('keydown', (event) => {
        if (event.__satcomForwarded) return;
        if (event.target && /INPUT|TEXTAREA|SELECT/.test(event.target.tagName)) return;
        const buttons = [...doc.querySelectorAll('button[data-testid^="stBaseButton-segmented_control"]')];
        if (/^[1-6]$/.test(event.key) && buttons[Number(event.key)-1]) buttons[Number(event.key)-1].click();
        if (event.key === '/') { event.preventDefault(); const input = doc.querySelector('[data-testid="stTextInput"] input'); if (input) input.focus(); }
        if (event.key === '?') { const help = [...doc.querySelectorAll('.stPopover button[data-testid="stPopoverButton"]')].find(button => button.querySelector('p')?.textContent.trim() === '?'); if (help) help.click(); }
        if (event.code === 'Space') { const gd=doc.querySelector('.js-plotly-plot'); const buttons=[...doc.querySelectorAll('.plotly .updatemenu-button')]; const label=gd && gd._transitionData && gd._transitionData._animating ? /Pause/ : /Play/; const action=buttons.find(el=>label.test(el.textContent)); if (action) { event.preventDefault(); action.click(); } }
        if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') { const slider = doc.querySelector('[data-testid="stSlider"] [role="slider"]'); if (slider) { slider.focus(); const forwarded = new KeyboardEvent('keydown', {key:event.key,bubbles:true}); Object.defineProperty(forwarded, '__satcomForwarded', {value:true}); slider.dispatchEvent(forwarded); } }
      });
    })();
    </script>""", height=0, width=0)
    with st.popover("?", help="Keyboard shortcuts", use_container_width=False):
        st.markdown("**Keyboard shortcuts**\n\n- `Space` — play or pause the globe\n- `←` / `→` — step the time slider\n- `1`–`6` — Scenario, Globe, Metrics, Compare, History, Live\n- `/` — focus the flow search\n- `?` — open this shortcut list")
