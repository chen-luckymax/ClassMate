import cv2
import numpy as np

from classmate.config import Settings
from classmate.models import FrameCandidate, SubtitleCue
from classmate.scanner import (
    _asr_candidates,
    _asr_language_args,
    _asr_runtime,
    load_subtitles,
    make_sections,
    merge_cues,
    parse_srt_vtt,
    quality_and_dedupe,
)
from classmate.utils import imwrite_unicode


def test_parse_srt():
    text = """1
00:00:01,000 --> 00:00:03,000
你好

2
00:00:04,000 --> 00:00:05,000
世界
"""
    cues = parse_srt_vtt(text)
    assert len(cues) == 2
    assert cues[0].start == 1
    assert cues[1].text == "世界"


def test_merge_and_sections():
    cues = [SubtitleCue(i, i + 1, f"line {i}") for i in range(400)]
    merged = merge_cues(cues, gap=2)
    sections = make_sections(merged, target_seconds=150, max_seconds=240)
    assert sections
    assert sections[0].start == 0
    assert sections[-1].end <= 400
from classmate.scanner import parse_json_subtitle


def test_json3_events_segs():
    cues = parse_json_subtitle('{"events":[{"tStartMs":0,"dDurationMs":2000,"segs":[{"utf8":"你好"},{"utf8":"世界"}]}]}')
    assert len(cues) == 1
    assert cues[0].text == "你好世界"
    assert cues[0].start == 0
    assert cues[0].end == 2


def test_load_subtitles_prefers_chinese_and_applies_asr_fixes(tmp_path):
    zh = tmp_path / "lesson.zh-Hans.srt"
    zh.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n这里是一个 strat\n\n"
        "2\n00:00:04,000 --> 00:00:06,000\n它表示结构体\n",
        encoding="utf-8",
    )
    en = tmp_path / "lesson.en.srt"
    en.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nThis is a struct\n\n"
        "2\n00:00:04,000 --> 00:00:06,000\nIt is a type\n\n"
        "3\n00:00:07,000 --> 00:00:09,000\nMore English text\n\n"
        "4\n00:00:10,000 --> 00:00:12,000\nEven more English text\n",
        encoding="utf-8",
    )
    settings = Settings(data_dir=tmp_path, asr_language="zh", asr_term_fixes={"strat": "struct"})
    cues, meta = load_subtitles(
        {"subtitle_files": [str(en), str(zh)]},
        settings,
    )
    assert meta["path"].endswith("lesson.zh-Hans.srt")
    assert "strat" not in cues[0].text
    assert "struct" in cues[0].text


def test_prefilter_keeps_bright_slide_with_visible_content(tmp_path):
    image = np.full((360, 640, 3), 255, dtype=np.uint8)
    for y in range(80, 280, 40):
        cv2.line(image, (60, y), (560, y), (0, 80, 180), 3)
    cv2.rectangle(image, (50, 50), (590, 310), (30, 30, 30), 2)
    path = tmp_path / "bright_slide.jpg"
    assert imwrite_unicode(path, image)
    candidate = FrameCandidate(path=str(path), t=10)
    result = quality_and_dedupe([candidate])[0]
    assert result.kept is True
    assert result.brightness > 238
    assert result.edge_density >= 0.006


def test_prefilter_drops_blank_white_frame(tmp_path):
    image = np.full((360, 640, 3), 255, dtype=np.uint8)
    path = tmp_path / "blank.jpg"
    assert imwrite_unicode(path, image)
    candidate = FrameCandidate(path=str(path), t=10)
    result = quality_and_dedupe([candidate])[0]
    assert result.kept is False
    assert result.prefilter_reason


def test_asr_language_auto_has_no_chinese_prompt():
    settings = Settings(asr_language="auto", whisper_hotwords="Go语言，数组，切片")
    assert _asr_language_args(settings) == (None, None)


def test_asr_language_zh_keeps_hotwords():
    settings = Settings(asr_language="zh", whisper_hotwords="Go语言，数组，切片")
    assert _asr_language_args(settings) == ("zh", "Go语言，数组，切片")


def test_asr_language_en_does_not_get_chinese_prompt():
    settings = Settings(asr_language="en", whisper_hotwords="Go语言，数组，切片")
    assert _asr_language_args(settings) == ("en", None)


def test_asr_runtime_cpu_defaults():
    settings = Settings(asr_device="cpu", asr_compute_type="auto")
    assert _asr_runtime(settings) == ("cpu", "int8")
    assert _asr_candidates(settings) == [("cpu", "int8")]


def test_asr_runtime_cuda_has_cpu_fallback():
    settings = Settings(asr_device="cuda", asr_compute_type="int8_float16")
    assert _asr_runtime(settings) == ("cuda", "int8_float16")
    assert _asr_candidates(settings) == [("cuda", "int8_float16"), ("cpu", "int8")]




