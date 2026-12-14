from __future__ import annotations

import hashlib
import json
from html import escape as html_escape
from html.parser import HTMLParser
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Sequence


def format_timestamp(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def parse_timestamp(value: str) -> float:
    value = value.strip().replace(",", ".")
    parts = value.split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        return float(value)
    except ValueError:
        return 0.0


def safe_slug(value: str, fallback: str = "video") -> str:
    value = unicodedata.normalize("NFKC", value or "").strip()
    value = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", value)
    value = value.strip("._-")
    return (value[:80] or fallback)


def safe_filename(value: str, fallback: str = "课堂笔记", max_len: int = 80) -> str:
    """A readable Windows filename: keep spaces and Chinese, replace illegal chars."""
    value = unicodedata.normalize("NFKC", value or "").strip()
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    return (value[:max_len].rstrip(" .") or fallback)


def short_course_title(title: str) -> str:
    """Turn '8小时... p15 15.结构体' into '15.结构体'.

    The reader already knows which playlist they are watching; repeating the
    whole course name in every note is noise. Keep a numbered lesson token when
    one exists, otherwise keep the title without the generic '课堂笔记' suffix.
    """
    text = re.sub(r"\s+", " ", title or "").strip()
    text = re.sub(r"\s*课堂笔记\s*$", "", text).strip()
    match = re.search(r"(?:^|\s)(\d+[.、]\s*[^\s]+)\s*$", text)
    if match:
        lesson = re.sub(r"\s*[（(].*?[）)]\s*$", "", match.group(1)).strip()
        return lesson or match.group(1).strip()
    return text or "本课"


def apply_term_fixes(text: str, fixes: dict[str, str] | None) -> str:
    """Replace known ASR name/term mistakes in generated prose and code."""
    value = text or ""
    for wrong, right in (fixes or {}).items():
        if wrong and right:
            value = value.replace(wrong, right)
    return value


def apply_cue_term_fixes(cues: Iterable[Any], fixes: dict[str, str] | None) -> list[Any]:
    """Apply transcript-only corrections without changing the subtitle parser.

    The cues are small dataclasses with a mutable ``text`` field. Keeping this
    helper here avoids teaching every caller about the correction rules.
    """
    out = list(cues)
    if not fixes:
        return out
    for cue in out:
        text = getattr(cue, "text", "")
        if text:
            cue.text = apply_term_fixes(text, fixes)
    return out


def atomic_write_text(path: str | Path, text: str, encoding: str = "utf-8") -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def atomic_write_json(path: str | Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def read_json(path: str | Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
        return default


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strip_subtitle_markup(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text or "")
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalize_compare_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = text.lower()
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[`\"'“”‘’]", "", text)
    return text


def contains_normalized(haystack: str, needle: str) -> bool:
    needle_norm = normalize_compare_text(needle)
    if not needle_norm:
        return True
    return needle_norm in normalize_compare_text(haystack)


def extract_json_object(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        raise ValueError("empty model response")
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S | re.I)
    if fenced:
        text = fenced.group(1).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object found")
    depth = 0
    in_string = False
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                candidate = text[start : idx + 1]
                obj = json.loads(candidate)
                if isinstance(obj, dict):
                    return obj
                break
    raise ValueError("invalid JSON object")


def truncate_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 20)] + "\n...[截断]"


def run_command(cmd: Sequence[str | os.PathLike[str]], cwd: str | Path | None = None, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    args = [str(c) for c in cmd]
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def command_display(cmd: Sequence[str | os.PathLike[str]]) -> str:
    return " ".join(str(c) for c in cmd)


def ensure_clean_dir(path: str | Path) -> Path:
    path = Path(path)
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def bvid_from_url(url: str) -> str:
    match = re.search(r"(BV[0-9A-Za-z]{10,})", url or "")
    return match.group(1) if match else ""


def video_duration_from_ffmpeg_output(text: str) -> float:
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not match:
        return 0.0
    return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))


_ALLOWED_HTML: dict[str, set[str]] = {
    "a": {"href", "class"},
    "img": {"src", "alt"},
    "span": {"class"},
}
_VOID_HTML = {"img"}
_DROP_CONTENT_HTML = {
    "script",
    "style",
    "iframe",
    "object",
    "embed",
    "svg",
    "math",
    "template",
    "noscript",
    "form",
    "textarea",
    "select",
    "button",
}
_SAFE_CLASSES = {"ts", "missing"}
_SAFE_IMAGE_DATA = re.compile(r"^data:image/(?:png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=\s]+$", re.I)


def _safe_href(value: str) -> bool:
    value = value.strip()
    if not value or any(ch in value for ch in "\r\n\t"):
        return False
    lowered = value.lower()
    if lowered.startswith(("http://", "https://")):
        return bool(re.match(r"^https?://[^/\s]+", value, flags=re.I))
    return value.startswith(("?", "#")) or (value.startswith("/") and not value.startswith("//"))


def _safe_image_src(value: str) -> bool:
    value = value.strip()
    return bool(_SAFE_IMAGE_DATA.match(value)) or _safe_href(value)


class _AllowlistHTMLSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self.stack: list[str] = []
        self.suppressed = 0

    def _attrs(self, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        cleaned: list[str] = []
        for raw_name, raw_value in attrs:
            name = raw_name.lower()
            if name not in _ALLOWED_HTML[tag]:
                continue
            value = raw_value or ""
            if name == "class":
                classes = [item for item in value.split() if item in _SAFE_CLASSES]
                if not classes:
                    continue
                value = " ".join(classes)
            elif name == "href" and not _safe_href(value):
                continue
            elif name == "src" and not _safe_image_src(value):
                continue
            cleaned.append(f'{name}="{html_escape(value, quote=True)}"')
        return (" " + " ".join(cleaned)) if cleaned else ""

    def _emit_start(self, tag: str, attrs: list[tuple[str, str | None]], self_closing: bool = False) -> None:
        if tag in _DROP_CONTENT_HTML:
            if not self_closing:
                self.suppressed += 1
            return
        if self.suppressed or tag not in _ALLOWED_HTML:
            return
        clean_attrs = self._attrs(tag, attrs)
        if tag in _VOID_HTML:
            self.parts.append(f"<{tag}{clean_attrs} />")
            return
        self.parts.append(f"<{tag}{clean_attrs}>")
        if self_closing:
            self.parts.append(f"</{tag}>")
        else:
            self.stack.append(tag)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._emit_start(tag.lower(), attrs)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._emit_start(tag.lower(), attrs, self_closing=True)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _DROP_CONTENT_HTML:
            if self.suppressed:
                self.suppressed -= 1
            return
        if self.suppressed or tag not in _ALLOWED_HTML or tag in _VOID_HTML:
            return
        while self.stack:
            open_tag = self.stack.pop()
            self.parts.append(f"</{open_tag}>")
            if open_tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if not self.suppressed:
            self.parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if not self.suppressed:
            self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if not self.suppressed:
            self.parts.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        return

    def handle_decl(self, decl: str) -> None:
        return

    def handle_pi(self, data: str) -> None:
        return

    def unknown_decl(self, data: str) -> None:
        return

    def get_sanitized(self) -> str:
        self.close()
        while self.stack:
            self.parts.append(f"</{self.stack.pop()}>")
        return "".join(self.parts)


def sanitize_html(text: str) -> str:
    """Keep only the small HTML subset generated by the note/chat renderer."""
    parser = _AllowlistHTMLSanitizer()
    parser.feed(text or "")
    return parser.get_sanitized()


def chunked(items: Iterable[Any], size: int) -> Iterable[list[Any]]:
    bucket: list[Any] = []
    for item in items:
        bucket.append(item)
        if len(bucket) >= size:
            yield bucket
            bucket = []
    if bucket:
        yield bucket


def imread_unicode(path: str | Path, flags: int | None = None) -> Any:
    """Read images through a byte buffer so Windows non-ASCII paths work."""
    import cv2
    import numpy as np

    data = np.fromfile(str(path), dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR if flags is None else flags)


def imwrite_unicode(path: str | Path, image: Any, params: list[int] | None = None) -> bool:
    """Write images through a byte buffer so Windows non-ASCII paths work."""
    import cv2

    path = Path(path)
    ext = path.suffix.lower() or ".jpg"
    ok, buf = cv2.imencode(ext, image, params or [])
    if not ok:
        return False
    buf.tofile(str(path))
    return True


def escape_model_html(text: str) -> str:
    """Escape model-controlled HTML while leaving Markdown characters intact."""
    return (text or "").replace("&", "&amp;").replace("<", "&lt;")


def chat_link(text: str, run_id: str) -> str:
    """Escape model text, then link only parsed [mm:ss] timestamps."""
    text = escape_model_html(text)

    def repl(match: re.Match[str]) -> str:
        stamp = match.group(1)
        seconds = int(parse_timestamp(stamp))
        safe_run = html_escape(run_id or "", quote=True)
        return f'<a class="ts" href="?run={safe_run}&t={seconds}">{stamp}</a>'

    text = re.sub(r"\[(?:跳到\s*)?([0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?)\]", repl, text)
    return sanitize_html(text)
