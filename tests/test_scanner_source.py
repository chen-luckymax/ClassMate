"""Source preparation: file detection, subtitle discovery, yt-dlp flag coverage."""

from pathlib import Path

from classmate.config import Settings
from classmate.scanner import _local_source, _ytdlp_args, prepare_source


def test_local_source_finds_sibling_subtitles(tmp_path):
    video = tmp_path / "15.结构体.mp4"
    video.write_bytes(b"x")
    (tmp_path / "15.结构体.srt").write_text("1\n", encoding="utf-8")
    (tmp_path / "15.结构体.vtt").write_text("WEBVTT\n", encoding="utf-8")

    got = _local_source(video, None, [])

    assert got["local_source"] == str(video.resolve())
    assert got["source_url"] == ""
    assert sorted(Path(p).suffix for p in got["subtitle_files"]) == [".srt", ".vtt"]


def test_local_source_honours_an_explicit_subtitle(tmp_path):
    video = tmp_path / "lesson.mp4"
    video.write_bytes(b"x")
    provided = tmp_path / "custom.srt"
    provided.write_text("1\n", encoding="utf-8")

    got = _local_source(video, provided, [])

    assert got["subtitle_files"] == [str(provided)]


def test_prepare_source_returns_the_local_shape(tmp_path):
    video = tmp_path / "lesson.mp4"
    video.write_bytes(b"x")

    got = prepare_source(str(video), tmp_path / "work", Settings(ffmpeg=""))

    assert got["video_id"]
    assert got["source_url"] == ""
    assert Path(got["video_path"]).exists()


def test_ytdlp_args_with_subs_and_ffmpeg(tmp_path, monkeypatch):
    import classmate.scanner as scanner

    monkeypatch.setattr(scanner, "ffmpeg_available", lambda settings: True)
    args = _ytdlp_args(
        Settings(ffmpeg=""),
        "https://example.com/v",
        tmp_path,
        subtitle_path=None,
        cookies=None,
        cookies_from_browser="edge",
        download_sections=None,
    )

    assert "--write-subs" in args
    assert "--write-auto-subs" in args
    assert args[args.index("-f") + 1] == "bv*[height<=720]+ba/b[height<=720]/b"
    assert args[args.index("-f") + 2] == "--merge-output-format"
    assert "--cookies-from-browser" in args
    assert args[-1] == "https://example.com/v"


def test_ytdlp_args_without_subs_and_without_ffmpeg(tmp_path, monkeypatch):
    import classmate.scanner as scanner

    monkeypatch.setattr(scanner, "ffmpeg_available", lambda settings: False)
    args = _ytdlp_args(
        Settings(ffmpeg=""),
        "https://example.com/v",
        tmp_path,
        subtitle_path="D:/a.srt",
        cookies="D:/cookies.txt",
        cookies_from_browser=None,
        download_sections="*05:30-08:30",
    )

    assert "--no-write-subs" in args
    assert "--write-subs" not in args
    assert "--merge-output-format" not in args
    assert args[args.index("-f") + 1] == "b[height<=720]/b"
    assert "--download-sections" in args
    assert "--force-keyframes-at-cuts" in args
    assert "--cookies" in args
    assert "--cookies-from-browser" not in args
