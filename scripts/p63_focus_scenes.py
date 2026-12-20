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
  const p = document.querySelector('.capture-panel');
  if (!p) return 'closed';
  if (p.querySelector('.capture-frame-wrap')) return 'frame';
  if (p.querySelector('.capture-field textarea')) return 'done';
  if (p.querySelector('.capture-error')) return 'error';
  if (p.querySelector('.capture-source')) return 'source';
  return 'other';
})()
"""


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
    cdp.eval(session_id, "(() => { document.querySelector('.capture-panel .capture-primary')?.click(); return true; })()")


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
  const wrap = document.querySelector('.capture-frame-wrap');
  if (!wrap) return false;
  const r = wrap.getBoundingClientRect();
  try { wrap.setPointerCapture = () => {}; } catch (e) {}
  const fire = (type, x, y) => wrap.dispatchEvent(new PointerEvent(type, {
    bubbles: true, clientX: x, clientY: y, pointerId: 7, pointerType: 'mouse', isPrimary: true,
  }));
  fire('pointerdown', r.left + r.width * 0.18, r.top + r.height * 0.18);
  fire('pointermove', r.left + r.width * 0.72, r.top + r.height * 0.66);
  fire('pointerup', r.left + r.width * 0.72, r.top + r.height * 0.66);
  return true;
})()
"""

_SELECTION_READY_JS = """
(() => {
  const b = document.querySelector('.capture-actions .capture-primary');
  return !!(document.querySelector('.capture-sel') && b && !b.disabled
    && (b.textContent || '').includes('就这块问小页'));
})()
"""


def scene_screenshot(cdp: Any, session_id: str, out_dir: Path, evidence: dict[str, Any]) -> bool:
    """Server-side screenshot path: require a learner-drawn crop and send that crop directly."""
    cdp.eval(session_id, _GDM_INSTALL_JS)
    click_row_button(cdp, session_id, "截图")
    if not wait_panel_stage(cdp, session_id, "source", 8.0):
        evidence["screenshot"] = {"stage": "panel_not_open", "reached_frame": False, "gdm_calls": 0, "capture_confirmed": False}
        return False
    click_panel_primary(cdp, session_id)
    reached_frame = wait_panel_stage(cdp, session_id, "frame", 20.0)
    stage = cdp.eval(session_id, _PANEL_STAGE_JS)
    gdm = int(cdp.eval(session_id, _GDM_CALLS_JS) or 0)
    selection_required = False
    direct_image_sent = False
    if reached_frame:
        # No crop yet: the primary button must be disabled (can't send the whole screen).
        before_click = cdp.eval(
            session_id,
            "(() => { const b=document.querySelector('.capture-actions .capture-primary');"
            " const wasDisabled=!!b?.disabled; b?.click(); return wasDisabled; })()",
        )
        selection_required = bool(before_click) and cdp.eval(session_id, _PANEL_STAGE_JS) == "frame"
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
        "reached_frame": reached_frame,
        "gdm_calls": gdm,
        "selection_required": selection_required,
        "direct_image_sent": direct_image_sent,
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
