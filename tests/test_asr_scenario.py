"""ASR vocabulary must follow the scenario.

The hotword prompt and post-transcription term fixes were built for a Go
lecture. Under a meeting scenario they would rewrite real names and systems
(封封→枫枫, 构源→Go语言), so both are disabled unless the scenario owns them.
"""

from classmate.config import Settings
from classmate.scanner import _asr_language_args, load_subtitles
from classmate.scenarios import COURSE, MEETING, TRAINING


def _settings(tmp_path, **overrides):
    overrides.setdefault("asr_language", "zh")
    overrides.setdefault(
        "whisper_hotwords", "Go语言，goroutine，枫枫"
    )
    overrides.setdefault("asr_term_fixes", {"jason": "json", "封封": "枫枫"})
    return Settings(data_dir=tmp_path / "data", **overrides)


def test_meeting_gets_no_course_hotwords(tmp_path):
    language, prompt = _asr_language_args(_settings(tmp_path), MEETING)
    assert language == "zh"
    assert prompt is None


def test_training_gets_no_course_hotwords(tmp_path):
    _, prompt = _asr_language_args(_settings(tmp_path), TRAINING)
    assert prompt is None


def test_course_keeps_hotwords(tmp_path):
    _, prompt = _asr_language_args(_settings(tmp_path), COURSE)
    assert prompt and "goroutine" in prompt


def _srt(tmp_path, text: str) -> str:
    path = tmp_path / "meeting.srt"
    path.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n" + text + "\n",
        encoding="utf-8",
    )
    return str(path)


def test_meeting_subtitles_skip_course_term_fixes(tmp_path):
    srt = _srt(tmp_path, "这个 jason 和封封的问题")
    cues, meta = load_subtitles({"subtitle_files": [srt]}, _settings(tmp_path), scenario=MEETING)

    assert "jason" in cues[0].text
    assert "封封" in cues[0].text
    assert "json" not in cues[0].text
    assert meta["asr_course_terms"] is False


def test_course_subtitles_still_apply_term_fixes(tmp_path):
    srt = _srt(tmp_path, "这个 jason 和封封的问题")
    cues, meta = load_subtitles({"subtitle_files": [srt]}, _settings(tmp_path), scenario=COURSE)

    assert "json" in cues[0].text
    assert "枫枫" in cues[0].text
    assert meta["asr_course_terms"] is True


def test_load_subtitles_defaults_to_the_configured_scenario(tmp_path):
    srt = _srt(tmp_path, "jason")
    settings = _settings(tmp_path, note_scenario="meeting")
    cues, _ = load_subtitles({"subtitle_files": [srt]}, settings)
    assert "jason" in cues[0].text
