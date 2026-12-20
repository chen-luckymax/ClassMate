"""Chat transcript HTML rendering for the desktop ask card.

Kept separate from ``pet_card`` so the card widget class stays under the
code-audit line budget. These are pure functions of the controller snapshot:
no widget state lives here.
"""

from __future__ import annotations

import html
import re
import secrets
import shutil
import time

from pathlib import Path

from .utils import format_timestamp, parse_timestamp


def persist_chat_image(data_dir: str | Path, run_id: str, source: str) -> str:
    """Copy a sent screenshot into a small chat thumbnail that outlives the temp crop."""
    try:
        src = Path(str(source or ""))
        if not src.is_file():
            return ""
        safe_run = "".join(ch for ch in str(run_id or "") if ch.isalnum() or ch in "-_")[:64] or "chat"
        folder = Path(data_dir) / "chat_images" / safe_run
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"shot_{int(time.time() * 1000)}_{secrets.token_hex(4)}"
        dst = folder / f"{stem}.png"
        try:
            from PIL import Image

            with Image.open(src) as image:
                image.thumbnail((640, 480))
                if image.mode not in ("RGB", "RGBA"):
                    image = image.convert("RGBA")
                image.save(dst, format="PNG")
        except Exception:
            suffix = src.suffix.lower() if src.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} else ".png"
            dst = folder / f"{stem}{suffix}"
            shutil.copyfile(src, dst)
        return str(dst)
    except Exception:
        return ""


def render_answer_html(text: str) -> str:
    raw = html.escape((text or "").strip()).replace("\r\n", "\n")
    raw = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", raw)
    raw = re.sub(r"`([^`]+)`", r'<span style="background-color:#F0E5D7;">\1</span>', raw)

    def link_ts(match: re.Match[str]) -> str:
        stamp = match.group(1)
        try:
            seconds = float(parse_timestamp(stamp))
        except Exception:
            seconds = 0.0
        return (
            f'<a href="classmate-ts:{seconds:.1f}" '
            f'style="color:#C1542F; text-decoration:underline;">[{stamp}]</a>'
        )

    raw = re.sub(r"\[(?:跳到\s*)?(\d{1,2}:\d{2}(?::\d{2})?)\]", link_ts, raw)
    return raw.replace("\n", "<br>")


def build_chat_html(controller) -> str:
    context = controller.context_payload()
    messages = controller.current_chat()
    parts = [
        '<html><body style="font-family:\'Microsoft YaHei\'; font-size:13px; '
        'color:#3B2E26; margin:2px 1px;">'
    ]
    if not context.get("has_run"):
        parts.append(
            '<p style="color:#7E6D5E; line-height:1.55; margin:8px 4px;">'
            "还没有接上课程。点右上角「打开网页」导入或生成一节课，小页就能陪着你问。</p>"
        )
    elif not messages:
        course = html.escape(str(context.get("course") or "这节课"))
        parts.append(
            '<p style="color:#7E6D5E; line-height:1.55; margin:8px 4px;">'
            f"已接上《{course}》。<br>哪里没懂，直接打字或点「语音」问小页；"
            "小页只看你当前这一段字幕，不翻整节课。</p>"
        )
    for message in messages[-24:]:
        role = str(message.get("role") or "")
        content = str(message.get("content") or "")
        if role == "user":
            stamp = message.get("t")
            label = "你" + (f" · {format_timestamp(float(stamp))}" if stamp is not None else "")
            parts.append(
                f'<p style="margin:5px 0 2px 0; color:#B06C52; font-size:11px;">{label}</p>'
            )
            image_html = ""
            image_path = str(message.get("image") or "").strip()
            if image_path:
                try:
                    if Path(image_path).is_file():
                        uri = Path(image_path).resolve().as_uri()
                        image_html = (
                            f'<p style="margin:0 0 4px 0;"><img src="{html.escape(uri, quote=True)}" '
                            'width="190"></p>'
                        )
                except Exception:
                    image_html = ""
            parts.append(
                '<table width="100%" cellpadding="5" cellspacing="0"><tr>'
                f'<td bgcolor="#FCE7DC"><p style="margin:0; line-height:1.45;">'
                f"{image_html}{html.escape(content).replace(chr(10), '<br>')}</p></td></tr></table>"
            )
        else:
            error = bool(message.get("error"))
            source = str(message.get("source") or "")
            if error:
                label = "提示"
            else:
                label = "小页" + (f" · {html.escape(source)}" if source else "")
            color = "#B05A45" if error else "#2E8B84"
            bg = "#FBEAE4" if error else "#F7F0E7"
            parts.append(
                f'<p style="margin:5px 0 2px 0; color:{color}; font-size:11px;">{label}</p>'
            )
            streaming = bool(message.get("streaming"))
            if streaming and not content:
                body = '<span style="color:#8D7D6E;">正在想…</span>'
            else:
                body = render_answer_html(content)
                if streaming:
                    body += '<span style="color:#C1542F;">▍</span>'
            parts.append(
                '<table width="100%" cellpadding="5" cellspacing="0"><tr>'
                f'<td bgcolor="{bg}"><p style="margin:0; line-height:1.45;">'
                f"{body}</p></td></tr></table>"
            )
    streaming_visible = any(
        str(message.get("role") or "") == "assistant" and message.get("streaming")
        for message in messages[-24:]
    )
    if controller.busy and not streaming_visible:
        parts.append(
            '<p style="margin:8px 4px; color:#8D7D6E;">小页正在看字幕和笔记…</p>'
        )
    parts.append("</body></html>")
    return "".join(parts)
