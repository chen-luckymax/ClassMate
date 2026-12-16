from classmate import runner
from classmate.config import Settings


def _settings(tmp_path):
    return Settings(data_dir=tmp_path, llm_base_url="http://x/v1", llm_api_key="k", text_model="t")


def test_parse_progress_uses_last_line():
    log = "[  3.0%] 读取视频和字幕\n[ 28.0%] 抽到 12 张候选帧\n[ 62.0%] 审核完成：3 张可用图\n"
    message, value = runner.parse_progress(log)
    assert message == "审核完成：3 张可用图"
    assert abs(value - 0.62) < 1e-6


def test_parse_progress_ignores_noise():
    message, value = runner.parse_progress("Traceback (most recent call last):\nwhatever\n")
    assert message == ""
    assert value == 0.0


def test_start_job_builds_full_run_command(monkeypatch, tmp_path):
    captured = {}

    class FakeProc:
        pid = 4242

    def fake_popen(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(runner.subprocess, "Popen", fake_popen)
    settings = _settings(tmp_path)
    job = runner.start_job(settings, r"D:\course\lesson.mp4", subtitle=r"D:\course\lesson.srt", cookies=r"D:\cookies.txt")
    args = captured["args"]
    assert args[1:4] == ["-m", "classmate.cli", "run"]
    assert r"D:\course\lesson.mp4" in args
    assert "--subtitle" in args and r"D:\course\lesson.srt" in args
    assert "--cookies" in args
    assert "--run-id" in args
    assert job["pid"] == 4242
    assert job["mode"] == "full"
    assert captured["kwargs"]["cwd"] == str(settings.root)


def test_start_job_builds_quick_command(monkeypatch, tmp_path):
    captured = {}

    class FakeProc:
        pid = 7

    monkeypatch.setattr(runner.subprocess, "Popen", lambda args, **kw: (captured.update(args=args, kw=kw), FakeProc())[1])
    settings = _settings(tmp_path)
    runner.start_job(settings, "https://www.bilibili.com/video/BV1xx", quick={"start": "05:30", "minutes": 3})
    args = captured["args"]
    assert args[1:4] == ["-m", "classmate.cli", "quick"]
    assert "--start" in args and "05:30" in args
    assert "--minutes" in args and "3" in args


def test_start_job_uses_unique_run_ids_and_browser_cookies(monkeypatch, tmp_path):
    captured = {}

    class FakeProc:
        pid = 7

    def fake_popen(args, **kw):
        captured["args"] = args
        return FakeProc()

    monkeypatch.setattr(runner.subprocess, "Popen", fake_popen)
    settings = _settings(tmp_path)
    first = runner.start_job(settings, "https://www.bilibili.com/video/BV1xx", cookies_from_browser="edge")
    second = runner.start_job(settings, "https://www.bilibili.com/video/BV1xx", cookies_from_browser="edge")
    more = {runner.start_job(settings, "https://www.bilibili.com/video/BV1xx", cookies_from_browser="edge")["run_id"] for _ in range(4)}
    assert len({first["run_id"], second["run_id"]} | more) == 6  # Windows 时钟粒度很粗，连续启动也不能撞 ID
    assert first["cookies_from_browser"] == "edge"
    assert "--cookies-from-browser" in captured["args"]
    assert "edge" in captured["args"]


def test_job_status_reads_run_json_and_log(tmp_path):
    settings = _settings(tmp_path)
    run_id = "20260101_000000_demo"
    work = tmp_path / "videos" / run_id
    work.mkdir(parents=True)
    (work / "run.json").write_text('{"status": "failed", "error": "boom"}', encoding="utf-8")
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / f"{run_id}.log").write_text("[ 12.0%] 抽帧\n", encoding="utf-8")
    status = runner.job_status(settings, run_id)
    assert status["status"] == "failed"
    assert status["state"]["error"] == "boom"
    assert status["message"] == "抽帧"
    assert abs(status["progress"] - 0.12) < 1e-6


def test_job_status_infers_failure_when_state_is_missing(tmp_path):
    settings = _settings(tmp_path)
    run_id = "dead_job"
    jobs = tmp_path / "jobs"
    jobs.mkdir(parents=True)
    (jobs / f"{run_id}.json").write_text('{"run_id": "dead_job", "pid": 99999999}', encoding="utf-8")
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / f"{run_id}.log").write_text("RUN FAILED: RuntimeError: 模型没配\n", encoding="utf-8")
    status = runner.job_status(settings, run_id)
    assert status["status"] == "failed"
    assert "模型没配" in status["state"]["error"]


def test_start_live_job_builds_live_command(monkeypatch, tmp_path):
    captured = {}

    class FakeProc:
        pid = 5252

    monkeypatch.setattr(runner.subprocess, "Popen", lambda args, **kw: (captured.update(args=args, kw=kw), FakeProc())[1])
    settings = _settings(tmp_path)
    job = runner.start_live_job(settings, subject="Go", chunk_seconds=90, device="Speakers")

    assert job["pid"] == 5252
    assert job["mode"] == "live"
    assert job["subject"] == "Go"
    args = captured["args"]
    assert args[1:4] == ["-m", "classmate.cli", "live"]
    assert "--stop-file" in args
    assert "--out" in args
    assert "Speakers" in args


def test_live_status_reads_chunks_and_stop_file(tmp_path):
    settings = _settings(tmp_path)
    out = tmp_path / "live" / "live_1"
    out.mkdir(parents=True)
    (out / "chunk_01_120000.txt").write_text("第一段内容", encoding="utf-8")
    (out / "live_state.json").write_text(
        '{"status": "running", "chunks": [{"index": 1, "seconds": 90}]}',
        encoding="utf-8",
    )
    info = runner.live_status(settings, out)
    assert info["status"] == "stopped"  # no pid, so it is not actually running
    assert info["chunks"] == 1
    assert "第一段内容" in info["latest"]

    assert runner.stop_live_job(out) is True
    assert (out / "STOP").exists()
    assert (out / "STOP").read_text(encoding="utf-8") == "note"

    assert runner.stop_live_job(out, note=False) is True
    assert (out / "STOP").read_text(encoding="utf-8") == "stop"


def test_start_live_note_job_builds_live_note_command(monkeypatch, tmp_path):
    captured = {}

    class FakeProc:
        pid = 6262

    monkeypatch.setattr(runner.subprocess, "Popen", lambda args, **kw: (captured.update(args=args, kw=kw), FakeProc())[1])
    settings = _settings(tmp_path)
    out = tmp_path / "live" / "live_1"
    job = runner.start_live_note_job(settings, out_dir=out, subject="Go", scenario="course")

    assert job["pid"] == 6262
    assert (out / "note_job.json").exists()
    args = captured["args"]
    assert args[1:4] == ["-m", "classmate.cli", "live-note"]
    assert str(out) in args
    assert "course" in args


def test_live_status_reports_note_building_from_note_job(tmp_path):
    settings = _settings(tmp_path)
    out = tmp_path / "live" / "live_2"
    out.mkdir(parents=True)
    (out / "note_job.json").write_text('{"pid": 99999999, "log": ""}', encoding="utf-8")
    info = runner.live_status(settings, out)
    assert info["note_building"] is False  # fake pid is not alive

