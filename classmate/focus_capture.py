"""Screen-capture focus recognition: local OCR with optional VLM fallback.

The web classroom lets the learner point at a region of the video even when the
run has no usable subtitle track. This module receives a cropped PNG/JPEG,
recognizes the visible text, and reports which source actually produced it.

Behaviour rules (kept in step with the P2b acceptance criteria):

* When vision is not configured (``settings.vision_configured is False``), every
  request goes through the local OCR runner; the response carries a warning that
  no vision model is configured. A ``vlm`` request is rejected with a readable
  422 instead of silently pretending VLM ran.
* When vision is configured, ``auto``/``vlm`` first ask the VLM to transcribe
  visible text and code without guessing; a VLM failure falls back to OCR and
  records a warning, so the flow never blocks on the model.
* When neither source yields readable text, the response reports ``ok=False``
  with a readable error message; the frontend must not silently clear the focus
  or pretend a question was asked.

No API key or provider secret is logged or returned in any response field.
"""

from __future__ import annotations

import base64
import re
import tempfile
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import Settings
from .core import ClassMateError
from .llm import LLMError, OpenAICompatibleClient, vision_user_message
from .visual import OCRRunner

_MAX_DECODED_BYTES = 6 * 1024 * 1024  # 6MB cropped image ceiling
_MAX_RESULT_TEXT = 2000
_DATA_URL_RE = re.compile(r"^data:(image/[a-z]+);base64,", re.I)

_VLM_PROMPT = (
    "只转写画面中清晰可见的文字与代码，保持原样（包括符号、缩进和标点）；"
    "不要解释、不要补全画面里没有的内容，看不清的部分就省略。"
)

_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"RIFF", "image/webp"),
)


@lru_cache(maxsize=1)
def _ocr_runner() -> OCRRunner:
    return OCRRunner(enabled=True)


def _decode_capture_image(image: str) -> tuple[bytes, str]:
    """Decode a base64 crop (optionally a data URL) and validate magic bytes.

    Raises ``ClassMateError`` with a readable 422 message for empty payloads,
    undecodable base64, oversized images and unsupported formats.
    """
    raw_input = (image or "").strip()
    if not raw_input:
        raise ClassMateError("没有收到截图", code="validation_error", status_code=422, details={"image": "empty"})
    match = _DATA_URL_RE.match(raw_input)
    if match:
        mime = match.group(1).lower()
        raw_input = raw_input[match.end():]
    else:
        mime = ""
    try:
        raw = base64.b64decode(raw_input, validate=True)
    except (ValueError, TypeError) as exc:
        raise ClassMateError("截图不是有效的 base64 图片", code="validation_error", status_code=422, details={"image": "bad_base64"}) from exc
    if not raw:
        raise ClassMateError("截图内容为空", code="validation_error", status_code=422, details={"image": "empty"})
    if len(raw) > _MAX_DECODED_BYTES:
        raise ClassMateError(
            f"截图过大（{len(raw) // 1024}KB），请框选更小的区域",
            code="validation_error",
            status_code=422,
            details={"image": "too_large"},
        )
    detected = ""
    for magic, label in _MAGIC:
        if raw.startswith(magic):
            detected = label
            break
    if not detected:
        raise ClassMateError("图片格式不支持，请使用 PNG / JPEG / WebP 截图", code="validation_error", status_code=422, details={"image": "bad_format"})
    if mime and mime != detected:
        # Trust the actual bytes rather than the declared data URL type.
        mime = detected
    return raw, detected


def _save_temp_image(raw: bytes, data_dir: Any) -> Path:
    base = Path(str(data_dir)) if data_dir else Path.cwd()
    temp_dir = base / "tmp"
    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        temp_dir = Path.cwd()
    suffix = ".png"
    path = temp_dir / f"focus_capture_{uuid.uuid4().hex}{suffix}"
    path.write_bytes(raw)
    return path


def _ocr_image(path: Path) -> tuple[str, str]:
    """Run the local OCR runner; return ``(text, error)``."""
    runner = _ocr_runner()
    if not runner.available:
        return "", runner.error or "OCR 引擎不可用，请确认本地 OCR 依赖已安装"
    text, lines, _confidence, error = runner.run(path)
    text = str(text or "").strip()
    if not text and lines:
        text = "\n".join(str(line).strip() for line in lines if str(line).strip())
    if not text:
        return "", error or "没认出画面里的文字，请框紧一点、换一张，或改用笔记选区"
    return text, ""


def _vlm_transcribe(settings: Settings, path: Path, instruction: str) -> str:
    """Ask the configured vision model to transcribe the crop; raise LLMError on failure."""
    prompt = _VLM_PROMPT
    trimmed = (instruction or "").strip()
    if trimmed:
        prompt = f"{prompt}\n补充要求：{trimmed}"
    client = OpenAICompatibleClient.for_vision(settings)
    try:
        messages = [vision_user_message(prompt, [str(path)])]
        text = client.chat(
            messages,
            model=settings.vision_model,
            max_tokens=2000,
            temperature=0.0,
        )
    finally:
        client.close()
    return text.strip()


def capture_focus(settings: Settings, image: str, mode: str, instruction: str) -> dict[str, Any]:
    """Recognize the visible text in a cropped frame.

    Returns a plain dict matching ``FocusCaptureOut``. Recognition failures are
    reported as ``ok=False`` instead of raised, except for request validation
    problems (bad payload / unsupported mode / vision requested but not configured).
    """
    if mode not in {"auto", "ocr", "vlm"}:
        raise ClassMateError("识别模式不合法", code="validation_error", status_code=422, details={"mode": mode})

    vision_configured = bool(settings.vision_configured)
    warnings: list[str] = []
    raw, _mime = _decode_capture_image(image)
    path = _save_temp_image(raw, getattr(settings, "data_dir", None))

    text = ""
    source = "none"
    fallback = False
    error = ""

    try:
        if mode == "vlm" and not vision_configured:
            raise ClassMateError(
                "未配置视觉模型，当前只能用本地 OCR",
                code="vision_not_configured",
                status_code=422,
                details={"mode": mode},
            )

        use_vlm = vision_configured and mode in {"auto", "vlm"}
        if use_vlm:
            try:
                text = _vlm_transcribe(settings, path, instruction)
                if text:
                    source = "vlm"
            except LLMError as exc:
                fallback = True
                warnings.append(f"视觉模型识别失败，已回退本地 OCR：{exc}")

        if not text:
            ocr_text, ocr_error = _ocr_image(path)
            if ocr_error:
                error = ocr_error
            else:
                text = ocr_text
                if source == "none":
                    source = "ocr"

        if not vision_configured and source != "vlm":
            warnings.append("未配置视觉模型，本次用本地 OCR")

        return {
            "ok": not error and bool(text),
            "text": text[:_MAX_RESULT_TEXT],
            "source": source,
            "fallback": fallback,
            "warnings": warnings,
            "vision_configured": vision_configured,
            "mode": mode,
            "error": error,
        }
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
