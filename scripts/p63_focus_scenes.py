"""P6.3 classroom focus scenes for the web self-check.

Holds the P0-2 popover viewport probe, the P0-3 server-screenshot flow (with a
``getDisplayMedia`` call counter) and the excerpt/screenshot coexist scene.
Kept in a sibling module so ``web_p63_classroom_check.py`` stays under the
code_audit large-file limit. The CDP client is duck-typed as ``Any`` to avoid
a circular import with the entry script.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

_CHIP_JS = """
(() => {
  const c = document.querySelector('.focus-chip');
  if (!c) return null;
  return {preview: c.querySelector('.focus-chip-text')?.textContent?.trim() || '',
    more: c.querySelector('.focus-more')?.textContent?.trim() || ''};
})()
"""

_MENU_ITEMS_JS = """
(() => [...document.querySelectorAll('.focus-menu-item:not(.focus-menu-clear)')].map(i => ({
  text: i.querySelector('.focus-menu-text')?.textContent?.trim() || '',
  removable: !!i.querySelector('.focus-menu-remove')})))()
"""

_PICK_THREE_JS = """
(() => [...document.querySelectorAll('.note-markdown p, .note-markdown li')].slice(0, 3).map(el => {
  const range = document.createRange(); range.selectNodeContents(el);
  const s = window.getSelection(); s.removeAllRanges(); s.addRange(range);
  document.dispatchEvent(new MouseEvent('mouseup', {bubbles: true}));
  return (s.toString() || '').trim();
}))()
"""

_POPOVER_FIRST_JS = """
(() => {
  const menu = document.querySelector('.focus-menu');
  if (!menu) return null;
  const items = [...menu.querySelectorAll('.focus-menu-item:not(.focus-menu-clear)')];
  const first = items[0];
  if (!first) return {count: items.length};
  const r = first.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  const visible = Math.min(r.bottom, window.innerHeight) - Math.max(r.top, 0);
  return {count: items.length, text: first.querySelector('.focus-menu-text')?.textContent?.trim() || '',
    top: r.top, bottom: r.bottom, left: r.left, right: r.right, vw: window.innerWidth, vh: window.innerHeight,
    hitInItem: !!(hit && (first.contains(hit) || hit === first)),
    visibleRatio: r.height > 0 ? visible / r.height : 0};
})()
"""

_FOCUS_TOOLS_JS = "(() => [...document.querySelectorAll('.focus-row .quick-btn')].map(b => (b.textContent || '').trim()))()"

_GDM_INSTALL_JS = """
(() => {
  window.__gdmCalls = 0;
  const md = navigator.mediaDevices;
  if (md && typeof md.getDisplayMedia === 'function') {
    md.getDisplayMedia = () => { window.__gdmCalls += 1; return Promise.reject(new DOMException('blocked', 'NotAllowedError')); };
  }
  return true;
})()
"""

_GDM_CALLS_JS = "(() => window.__gdmCalls || 0)()"

_PANEL_STAGE_JS = """
(() => {
  if (document.querySelector('.capture-error-layer')) return 'error';
  if (document.querySelector('.capture-overlay')) return 'frame';
  return 'closed';
})()
"""

_CAPTURE_OBSERVER_JS = """
(() => {
  window.__captureEvents = [];
  const record = () => {
    const seen = window.__captureEvents;
    if (document.querySelector('.capture-capturing-layer') && !seen.includes('capturing')) seen.push('capturing');
    if (document.querySelector('.capture-overlay') && !seen.includes('overlay')) seen.push('overlay');
  };
  window.__captureObs = new MutationObserver(record);
  window.__captureObs.observe(document.body, {childList: true, subtree: true});
  record();
  return true;
})()
"""

_CAPTURE_EVENTS_JS = "(() => window.__captureEvents || [])()"

_CANCEL_CHECK_JS = """
(() => {
  const top = document.querySelector('.capture-top-cancel');
  const bottom = document.querySelector('.capture-bar .capture-cancel');
  const probe = (el) => {
    if (!el) return {present: false};
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return {present: true, text: (el.textContent || '').trim(), top: r.top, bottom: r.bottom,
      left: r.left, right: r.right, vw: innerWidth, vh: innerHeight,
      inViewport: r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth,
      hit: !!(hit && (hit === el || el.contains(hit)))};
  };
  return {top: probe(top), bottom: probe(bottom)};
})()
"""

_OVERLAY_CANCEL_JS = "(() => { document.querySelector('.capture-bar .capture-cancel')?.click(); return true; })()"


def wait_panel_stage(cdp: Any, session_id: str, stage: str, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cdp.eval(session_id, _PANEL_STAGE_JS) == stage:
            return True
        time.sleep(0.3)
    return False


def click_row_button(cdp: Any, session_id: str, label: str) -> bool:
    js = (
        "(() => { const b=[...document.querySelectorAll('.focus-row .quick-btn')]"
        f".find(x => (x.textContent||'').trim() === {json.dumps(label)});"
        " if (!b) return false; b.click(); return true; })()"
    )
    return bool(cdp.eval(session_id, js))


def click_panel_primary(cdp: Any, session_id: str) -> None:
    cdp.eval(session_id, "(() => { document.querySelector('.capture-bar .capture-send')?.click(); return true; })()")


def scene_focus_popover(
    cdp: Any, session_id: str, out_dir: Path, evidence: dict[str, Any], wait_for: Any
) -> None:
    """Pick three excerpts, open the +N popover, snapshot the fully visible first item."""
    cdp.eval(
        session_id,
        "(() => { const b=[...document.querySelectorAll('.capture-entry')].find(x=>(x.textContent||'').trim()==='划词'); if(b) b.click(); return true; })()",
    )
    time.sleep(0.3)
    cdp.eval(session_id, _PICK_THREE_JS)
    cdp.eval(session_id, "(() => { document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true})); return true; })()")
    time.sleep(0.2)
    evidence["focus_chip"] = cdp.eval(session_id, _CHIP_JS) or {}
    cdp.eval(session_id, "(() => { document.querySelector('.focus-more')?.click(); return true; })()")
    wait_for(cdp, session_id, ".focus-menu")
    evidence["popover_first"] = cdp.eval(session_id, _POPOVER_FIRST_JS) or {}
    evidence["focus_tools"] = cdp.eval(session_id, _FOCUS_TOOLS_JS) or []
    evidence["excerpt_list"] = cdp.eval(session_id, _MENU_ITEMS_JS) or []
    (out_dir / "p63-focus-popover.png").write_bytes(cdp.screenshot(session_id))
    # Keep the existing single-delete regression: one item drops, the rest stay.
    cdp.eval(session_id, "(() => { document.querySelector('.focus-menu-remove')?.click(); return true; })()")
    time.sleep(0.2)
    evidence["excerpt_list_after_delete"] = cdp.eval(session_id, _MENU_ITEMS_JS) or []
    cdp.eval(session_id, "(() => { document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true})); return true; })()")
    time.sleep(0.2)


_DRAG_CROP_JS = """
(() => {
  const wrap = document.querySelector('.capture-overlay');
  if (!wrap) return false;
  const r = wrap.getBoundingClientRect();
  try { wrap.setPointerCapture = () => {}; } catch (e) {}
  const fire = (type, x, y) => wrap.dispatchEvent(new PointerEvent(type, {
    bubbles: true, clientX: x, clientY: y, pointerId: 7, pointerType: 'mouse', isPrimary: true, button: 0,
  }));
  fire('pointerdown', r.left + r.width * 0.18, r.top + r.height * 0.18);
  fire('pointermove', r.left + r.width * 0.72, r.top + r.height * 0.66);
  fire('pointerup', r.left + r.width * 0.72, r.top + r.height * 0.66);
  return true;
})()
"""

_SELECTION_READY_JS = """
(() => {
  const b = document.querySelector('.capture-bar .capture-send');
  return !!(document.querySelector('.capture-selbox') && b && !b.disabled
    && (b.textContent || '').includes('就这块问小页'));
})()
"""


def scene_screenshot(cdp: Any, session_id: str, out_dir: Path, evidence: dict[str, Any]) -> bool:
    """Click 截图 → immediate capturing prompt → auto grab → page-only overlay → drag crop → send.

    Also verifies the overlay's cancel controls are on top (visible + hit-testable),
    cancel closes it, and a second screenshot opens again before the final send.
    """
    cdp.eval(session_id, _GDM_INSTALL_JS)
    cdp.eval(session_id, _CAPTURE_OBSERVER_JS)
    click_row_button(cdp, session_id, "截图")
    # The overlay appears only once the server screen shot has arrived.
    reached_frame = wait_panel_stage(cdp, session_id, "frame", 20.0)
    stage = cdp.eval(session_id, _PANEL_STAGE_JS)
    events = cdp.eval(session_id, _CAPTURE_EVENTS_JS) or []
    gdm = int(cdp.eval(session_id, _GDM_CALLS_JS) or 0)
    selection_required = False
    direct_image_sent = False
    full_viewport = False
    no_old_modal = False
    cancel_info: dict[str, Any] = {}
    cancel_closed = False
    second_capture_ok = False
    if reached_frame:
        full_viewport = bool(
            cdp.eval(
                session_id,
                "(() => { const o=document.querySelector('.capture-overlay'); if(!o) return false;"
                " const r=o.getBoundingClientRect(); const s=document.querySelector('.capture-shot');"
                " const de=document.documentElement; const vw=de.clientWidth, vh=de.clientHeight;"
                " const sr=s?s.getBoundingClientRect():null;"
                " window.__shotRect = {overlay:[r.width,r.height], viewport:[vw,vh],"
                " shot: sr?[sr.width,sr.height]:null, css: s?getComputedStyle(s).position:null};"
                " return r.width>=vw-1 && r.height>=vh-1 && !!sr"
                "   && (sr.width>=vw*0.95 || sr.height>=vh*0.95); })()",
            )
        )
        evidence["screenshot_rect"] = cdp.eval(session_id, "window.__shotRect")
        no_old_modal = not bool(
            cdp.eval(session_id, "!!document.querySelector('.capture-panel, .capture-preview, .capture-frame-wrap')")
        )
        cancel_info = cdp.eval(session_id, _CANCEL_CHECK_JS) or {}
        cdp.eval(session_id, _OVERLAY_CANCEL_JS)
        cancel_closed = wait_panel_stage(cdp, session_id, "closed", 5.0)
        click_row_button(cdp, session_id, "截图")
        second_capture_ok = wait_panel_stage(cdp, session_id, "frame", 20.0)
        # Before any drag there must be no send button at all (cannot send whole page).
        before_has_send = bool(
            cdp.eval(session_id, "!!document.querySelector('.capture-bar .capture-send')")
        )
        selection_required = (not before_has_send) and cdp.eval(session_id, _PANEL_STAGE_JS) == "frame"
        if second_capture_ok:
            cdp.eval(session_id, _DRAG_CROP_JS)
            deadline = time.monotonic() + 3.0
            ready = False
            while time.monotonic() < deadline:
                if cdp.eval(session_id, _SELECTION_READY_JS):
                    ready = True
                    break
                time.sleep(0.15)
            if ready:
                click_panel_primary(cdp, session_id)
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline:
                    closed = cdp.eval(session_id, _PANEL_STAGE_JS) == "closed"
                    has_image = bool(cdp.eval(session_id, "!!document.querySelector('.msg.user .msg-shot')"))
                    if closed and has_image:
                        direct_image_sent = True
                        break
                    time.sleep(0.25)
    evidence["screenshot"] = {
        "stage": stage,
        "capture_events": events,
        "capturing_feedback": "capturing" in events,
        "reached_frame": reached_frame,
        "gdm_calls": gdm,
        "selection_required": selection_required,
        "direct_image_sent": direct_image_sent,
        "full_viewport": full_viewport,
        "no_old_modal": no_old_modal,
        "cancel": cancel_info,
        "cancel_closed": cancel_closed,
        "second_capture_ok": second_capture_ok,
        "capture_confirmed": direct_image_sent,
    }
    (out_dir / "p63-screenshot-no-share.png").write_bytes(cdp.screenshot(session_id))
    return direct_image_sent


def scene_coexist(cdp: Any, session_id: str, out_dir: Path, evidence: dict[str, Any]) -> None:
    """List both source labels in the focus popover and snapshot them together."""
    cdp.eval(session_id, "(() => { document.querySelector('.focus-more')?.click(); return true; })()")
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if cdp.eval(session_id, "!!document.querySelector('.focus-menu')"):
            break
        time.sleep(0.3)
    evidence["coexist_items"] = cdp.eval(session_id, _MENU_ITEMS_JS) or []
    (out_dir / "p63-focus-coexist.png").write_bytes(cdp.screenshot(session_id))
    cdp.eval(session_id, "(() => { document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true})); return true; })()")
    time.sleep(0.2)
