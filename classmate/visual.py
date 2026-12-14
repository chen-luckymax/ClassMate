from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .utils import imread_unicode


CODE_HINTS = (
    "func ", "package ", "import ", "var ", "const ", "fmt.", "def ", "class ",
    "return ", "print(", "console.log", "public static", "#include", "int main",
    "go run", "python ", "npm ", "pip ", "Traceback", "panic:", "error:", "nil",
    "fmt.Printf", ":= ", "&& ", "|| ", "{}", "();",
)
TERMINAL_HINTS = ("PS C:\\", "C:\\", "$ ", "> go ", "go: ", "panic:", "Traceback", "error:", "exit status")
FACE_CASCADE = None


@dataclass(slots=True)
class VisualFeatures:
    path: str
    width: int
    height: int
    sharpness: float
    brightness: float
    edge_density: float
    colorfulness: float
    face_ratio: float
    ocr_text: str
    ocr_lines: list[str]
    ocr_confidence: float
    ocr_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class OCRRunner:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._engine = None
        self._error = ""
        if enabled:
            try:
                from rapidocr_onnxruntime import RapidOCR

                self._engine = RapidOCR()
            except Exception as exc:
                self._error = f"{type(exc).__name__}: {exc}"
                self._engine = None

    @property
    def available(self) -> bool:
        return self._engine is not None

    @property
    def error(self) -> str:
        return self._error

    def run(self, path: str | Path) -> tuple[str, list[str], float, str]:
        if not self._engine:
            return "", [], 0.0, self._error or "OCR 未启用"
        try:
            result, _ = self._engine(str(path))
        except Exception as exc:
            return "", [], 0.0, f"{type(exc).__name__}: {exc}"
        lines: list[str] = []
        scores: list[float] = []
        for item in result or []:
            if not isinstance(item, (list, tuple)) or len(item) < 3:
                continue
            text = str(item[1]).strip()
            if text:
                lines.append(text)
                try:
                    scores.append(float(item[2]))
                except (TypeError, ValueError):
                    pass
        mean = sum(scores) / len(scores) if scores else 0.0
        return "\n".join(lines), lines, mean, ""


def _face_ratio(gray: np.ndarray) -> float:
    global FACE_CASCADE
    try:
        if FACE_CASCADE is None:
            FACE_CASCADE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        faces = FACE_CASCADE.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(40, 40))
    except Exception:
        return 0.0
    if len(faces) == 0:
        return 0.0
    h, w = gray.shape[:2]
    return max((fw * fh) / float(w * h) for (_, _, fw, fh) in faces)


def analyze_frame(path: str | Path, ocr: OCRRunner | None = None, run_ocr: bool = True) -> VisualFeatures:
    path = Path(path)
    image = imread_unicode(path)
    if image is None:
        raise ValueError(f"无法读取图片：{path}")
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness = float(gray.mean())
    edges = cv2.Canny(gray, 60, 160)
    edge_density = float((edges > 0).mean())
    colorfulness = float(np.mean(np.std(image.astype(np.float32), axis=(0, 1))))
    face_ratio = _face_ratio(gray)
    ocr_text, ocr_lines, ocr_conf, ocr_error = "", [], 0.0, ""
    if run_ocr and ocr is not None:
        ocr_text, ocr_lines, ocr_conf, ocr_error = ocr.run(path)
    return VisualFeatures(
        path=str(path),
        width=w,
        height=h,
        sharpness=round(sharpness, 2),
        brightness=round(brightness, 2),
        edge_density=round(edge_density, 5),
        colorfulness=round(colorfulness, 2),
        face_ratio=round(face_ratio, 4),
        ocr_text=ocr_text,
        ocr_lines=ocr_lines,
        ocr_confidence=round(ocr_conf, 4),
        ocr_error=ocr_error,
    )


def content_type_from_text(text: str, edge_density: float = 0.0) -> str:
    lower = (text or "").lower()
    if any(h.lower() in lower for h in TERMINAL_HINTS):
        return "terminal"
    if any(h.lower() in lower for h in CODE_HINTS):
        return "code"
    if text.strip():
        return "slide"
    if edge_density >= 0.02:
        return "diagram"
    return "none"


def local_curation(features: VisualFeatures, filename: str) -> dict[str, Any]:
    text = features.ocr_text.strip()
    text_len = len(text)
    content_type = content_type_from_text(text, features.edge_density)
    legible = features.ocr_confidence >= 0.50 and text_len >= 6
    has_content = bool(text_len >= 6 or features.edge_density >= 0.025)
    caption = " / ".join([line for line in features.ocr_lines[:2] if line])[:100]
    if features.width < 320 or features.height < 180:
        return _decision(filename, "retry", False, content_type, False, "截图分辨率过低，建议在附近重抽", "", "local_cv")
    if features.face_ratio >= 0.06 and text_len < 12:
        return _decision(filename, "drop", False, "none", False, f"人脸占比 {features.face_ratio:.2%}，没有可读教学内容", "", "local_cv")
    if not text and features.edge_density < 0.008 and features.sharpness < 80:
        return _decision(filename, "drop", False, "none", False, "画面接近空白/转场，且没有 OCR 文本", "", "local_cv")
    if text and features.ocr_confidence >= 0.55 and text_len >= 8:
        return _decision(filename, "keep", True, content_type, True, f"OCR 识别到 {len(features.ocr_lines)} 行、置信度 {features.ocr_confidence:.0%}：{caption}", caption, "local_cv")
    if text and features.ocr_confidence >= 0.38 and text_len >= 24:
        return _decision(filename, "keep", True, content_type, True, f"OCR 识别到成段文字，置信度 {features.ocr_confidence:.0%}：{caption}", caption, "local_cv")
    if not text and features.edge_density >= 0.03:
        return _decision(filename, "keep", True, "diagram", False, "OCR 未识别文字，但版面有明显结构/图形，保留为结构图", "结构图/界面，具体内容未能可靠识别", "local_cv")
    if text and features.ocr_confidence < 0.38:
        return _decision(filename, "retry", True, content_type, False, f"有文字但 OCR 置信度只有 {features.ocr_confidence:.0%}，可能在输入中或画面模糊", "", "local_cv")
    return _decision(filename, "drop", has_content, content_type, legible, "证据不足：没有可靠文字，版面也不像教学截图", "", "local_cv")


def _decision(filename: str, verdict: str, has_content: bool, content_type: str, legible: bool, reason: str, caption: str, mode: str) -> dict[str, Any]:
    return {
        "frame": filename,
        "verdict": verdict,
        "has_content": has_content,
        "content_type": content_type,
        "legible": legible,
        "duplicate_of": None,
        "is_face_or_transition": verdict == "drop" and not has_content,
        "reason": reason,
        "caption_hint": caption,
        "review_mode": mode,
    }
