from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from .config import Settings
from .llm import OpenAICompatibleClient, image_data_url
from .profile import ProfileStore
from .utils import parse_timestamp, run_command


def _progress(message: str, value: float) -> None:
    print(f"[{value * 100:5.1f}%] {message}", file=sys.stderr, flush=True)


def _check_command(cmd: list[str], timeout: float = 20) -> dict[str, Any]:
    try:
        proc = run_command(cmd, timeout=timeout)
        return {"ok": proc.returncode == 0, "detail": (proc.stdout or proc.stderr or "")[:300]}
    except Exception as exc:
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}


def _probe_vision(settings: Settings) -> dict[str, Any]:
    """Send one generated image to the vision endpoint and verify it can read it.

    Costs one tiny request. This is the only way to prove that the visual review
    path is actually live instead of merely configured in .env.
    """
    if not settings.vision_configured:
        return {"ok": False, "detail": "视觉模型未配置，跳过探测"}
    try:
        from PIL import Image, ImageDraw
    except Exception as exc:  # pragma: no cover - Pillow is a hard dependency
        return {"ok": False, "detail": f"缺少 Pillow：{exc}"}
    with tempfile.TemporaryDirectory(prefix="classmate_vision_probe_") as tmp:
        path = Path(tmp) / "probe.png"
        image = Image.new("RGB", (640, 240), "white")
        draw = ImageDraw.Draw(image)
        draw.text((40, 90), "CLASSMATE 2026", fill="black")
        image.save(path)
        client = OpenAICompatibleClient.for_vision(settings)
        try:
            text = client.chat(
                [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "读出图中的英文单词和数字，只回复原文。"},
                            {"type": "image_url", "image_url": {"url": image_data_url(str(path))}},
                        ],
                    }
                ],
                model=settings.vision_model,
                max_tokens=120,
                temperature=0.0,
                timeout=max(30.0, settings.curator_timeout),
                retries=0,
            )
        except Exception as exc:
            return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
        finally:
            client.close()
    ok = "CLASSMATE" in text.upper().replace(" ", "")
    return {"ok": ok, "detail": f"模型回复：{text[:160]}"}


def cmd_doctor(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    from . import __version__

    result: dict[str, Any] = {"version": __version__, "settings": settings.public_dict(), "checks": {}}
    ffmpeg = [settings.ffmpeg] if isinstance(settings.ffmpeg, str) else list(settings.ffmpeg)
    result["checks"]["ffmpeg"] = _check_command(ffmpeg + ["-version"], 15)
    ytdlp = [settings.ytdlp] if isinstance(settings.ytdlp, str) else list(settings.ytdlp)
    result["checks"]["yt_dlp"] = _check_command(ytdlp + ["--version"], 20)
    result["checks"]["opencv"] = {"ok": importlib.util.find_spec("cv2") is not None, "detail": "OpenCV fallback for frame extraction"}
    result["checks"]["streamlit"] = {"ok": importlib.util.find_spec("streamlit") is not None, "detail": "UI runtime"}
    pyside_ok = importlib.util.find_spec("PySide6") is not None
    if pyside_ok:
        desktop_ok = True
        desktop_detail = "PySide6 desktop pet; transparent overlay + global hotkey"
    else:
        desktop_ok = False
        desktop_detail = "PySide6 missing; desktop pet unavailable (install requirements.txt)"
    if os.name != "nt":
        desktop_ok = False
        desktop_detail += " (desktop assistant is Windows-only)"
    result["checks"]["desktop"] = {"ok": desktop_ok, "detail": desktop_detail}
    result["checks"]["desktop_url"] = {
        "ok": importlib.util.find_spec("uiautomation") is not None,
        "detail": "browser address-bar detection" if importlib.util.find_spec("uiautomation") is not None else "optional; title matching still works",
    }
    result["checks"]["go"] = {"ok": shutil.which("go") is not None, "detail": shutil.which("go") or "not found"}
    try:
        from rapidocr_onnxruntime import RapidOCR

        result["checks"]["rapidocr"] = {"ok": True, "detail": "installed"}
    except Exception as exc:
        result["checks"]["rapidocr"] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
    try:
        import av
        import faster_whisper

        av_major = int(str(av.__version__).split(".", 1)[0])
        asr_ok = av_major < 16
        asr_detail = f"faster-whisper {faster_whisper.__version__}; PyAV {av.__version__}"
        if not asr_ok:
            asr_detail += " (incompatible; install av>=15,<16)"
        result["checks"]["faster_whisper"] = {"ok": asr_ok, "detail": asr_detail}
    except Exception:
        result["checks"]["faster_whisper"] = {
            "ok": importlib.util.find_spec("faster_whisper") is not None,
            "detail": "optional ASR fallback; run pip install -r requirements-asr.txt to enable",
        }
    try:
        import ctranslate2

        from .scanner import _add_nvidia_dll_dirs, _asr_runtime, cuda_runtime_status

        _add_nvidia_dll_dirs()
        cuda_count = int(ctranslate2.get_cuda_device_count())
        device, compute = _asr_runtime(settings)
        dlls = cuda_runtime_status()
        missing = [name for name, present in dlls.items() if not present]
        asr_ok = cuda_count > 0 and not missing
        detail = f"{cuda_count} CUDA device(s); device={device}, compute={compute}"
        if cuda_count > 0 and missing:
            detail += f"; 缺少 {', '.join(missing)} DLL，会回退 CPU；运行 .\\setup.ps1 -Gpu 补齐"
        result["checks"]["asr_cuda"] = {"ok": asr_ok, "detail": detail}
    except Exception as exc:
        result["checks"]["asr_cuda"] = {"ok": False, "detail": f"not available: {type(exc).__name__}: {exc}"}
    result["checks"]["llm"] = {"ok": settings.llm_configured, "detail": "configured" if settings.llm_configured else "missing CLASSMATE_LLM_BASE_URL / CLASSMATE_LLM_API_KEY"}
    if settings.vision_configured:
        scope = "共用文本端点" if settings.vision_shared_with_text else f"独立端点 {settings.vision_base}"
        result["checks"]["vision"] = {"ok": True, "detail": f"{settings.vision_model}（{scope}）"}
    else:
        detail = "未启用（CLASSMATE_ENABLE_VISION=false）" if not settings.enable_vision else "缺少 CLASSMATE_VISION_MODEL，或缺少视觉端点/密钥"
        result["checks"]["vision"] = {"ok": False, "detail": detail}
    profile = ProfileStore(settings)
    result["checks"]["profile_service"] = {"ok": profile.health(), "detail": settings.profile_url}
    profile.close()
    if args.probe_llm and settings.llm_configured:
        client = OpenAICompatibleClient(settings)
        try:
            text = client.chat(
                [{"role": "user", "content": "只回复两个字：可用"}],
                max_tokens=160,
                timeout=60,
                retries=0,
            )
            result["checks"]["llm_probe"] = {"ok": True, "detail": text[:100]}
        except Exception as exc:
            result["checks"]["llm_probe"] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
        finally:
            client.close()
    if args.probe_vision:
        result["checks"]["vision_probe"] = _probe_vision(settings)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"ClassMate doctor {result['version']}")
        for key, value in result["checks"].items():
            print(f"- {key}: {'OK' if value.get('ok') else 'MISSING'}  {value.get('detail', '')}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from .orchestrator import Orchestrator

    overrides = {"note_scenario": args.scenario} if getattr(args, "scenario", None) else None
    settings = Settings.from_env(overrides=overrides)
    orch = Orchestrator(settings, progress=_progress)
    try:
        result = orch.run(args.source, subtitle_path=args.subtitle, cookies=args.cookies, cookies_from_browser=args.cookies_from_browser, run_id=args.run_id)
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"RUN FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        orch.close()


def cmd_quick(args: argparse.Namespace) -> int:
    from .orchestrator import Orchestrator

    overrides = {"note_scenario": args.scenario} if getattr(args, "scenario", None) else None
    settings = Settings.from_env(overrides=overrides)
    orch = Orchestrator(settings, progress=_progress)
    try:
        result = orch.run_quick(
            args.source,
            start=parse_timestamp(args.start),
            duration=float(args.minutes) * 60.0,
            cookies=args.cookies,
            cookies_from_browser=args.cookies_from_browser,
            run_id=args.run_id,
        )
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"QUICK FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        orch.close()


def cmd_live(args: argparse.Namespace) -> int:
    from .live import build_note, run_live

    overrides = {"note_scenario": args.scenario} if getattr(args, "scenario", None) else None
    settings = Settings.from_env(overrides=overrides)
    out = Path(args.out) if args.out else settings.data_dir / "live"
    state = run_live(
        chunk_seconds=float(args.chunk),
        subject=str(args.subject),
        out_dir=out,
        settings=settings,
        device_name=args.device,
        max_chunks=args.chunks,
        stop_file=args.stop_file,
    )
    if state.error:
        print(f"LIVE FAILED: {state.error}", file=sys.stderr)
        return 1
    print(json.dumps({"chunks": state.chunks, "out": str(out), "status": state.status}, ensure_ascii=False, indent=2))
    # `build_note` is False when the UI asked for "stop only"; chunks are kept
    # and `live-note` can build the note later from them.
    if any(state.chunks) and not args.no_note and state.build_note:
        print("[live] 录制结束，开始出笔记…", file=sys.stderr)
        try:
            result = build_note(out_dir=out, settings=settings, subject=str(args.subject))
        except Exception as exc:
            # Without this the CLI prints a traceback and the UI shows a dead
            # process with no error line, which is exactly the v0.3 failure mode.
            print(f"LIVE NOTE FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("ok") and result.get("note"):
            state.note = str(result["note"])
            try:
                from .live import _write_state

                _write_state(out, state)
            except Exception:
                pass
        return 0 if result.get("ok") else 1
    return 0


def cmd_live_note(args: argparse.Namespace) -> int:
    """Build the note later from chunks a "stop only" session already saved."""
    from .live import _read_state, build_note
    from .utils import atomic_write_json

    overrides = {"note_scenario": args.scenario} if getattr(args, "scenario", None) else None
    settings = Settings.from_env(overrides=overrides)
    out = Path(args.out)
    try:
        result = build_note(out_dir=out, settings=settings, subject=str(args.subject))
    except Exception as exc:
        print(f"LIVE NOTE FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result.get("ok"):
        print(f"LIVE NOTE FAILED: {result.get('error', '生成失败')}", file=sys.stderr)
        return 1
    try:
        state = _read_state(out)
        state["note"] = str(result.get("note") or "")
        atomic_write_json(out / "live_state.json", state)
    except Exception:
        pass
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    from .orchestrator import list_runs

    settings = Settings.from_env()
    print(json.dumps(list_runs(settings), ensure_ascii=False, indent=2))
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    store = ProfileStore(settings)
    try:
        if args.profile_action == "show":
            print(json.dumps(store.get(), ensure_ascii=False, indent=2))
        elif args.profile_action == "add-concept":
            print(json.dumps(store.add_learned_concept(args.concept), ensure_ascii=False, indent=2))
        elif args.profile_action == "add-pitfall":
            print(json.dumps(store.add_pitfall(args.error, args.cause), ensure_ascii=False, indent=2))
        elif args.profile_action == "set":
            data = json.loads(Path(args.file).read_text(encoding="utf-8"))
            store.save(data)
            print(json.dumps(store.get(), ensure_ascii=False, indent=2))
        return 0
    finally:
        store.close()


def _show_launch_error(title: str, message: str) -> None:
    """Surface startup failures even when launched with pythonw (no console)."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
    except Exception:
        pass


def cmd_desktop(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    from .single_instance import acquire_single_instance

    guard = acquire_single_instance(settings, purpose="desktop")
    if guard is None:
        from .desktop_runs import write_desktop_command

        try:
            write_desktop_command(settings, "show")
        except Exception:
            pass
        return 0
    try:
        try:
            from .pet_app import run_pet
        except Exception as exc:
            print(
                f"[desktop] 桌面课伴「小页」不可用（PySide6 未安装或加载失败）：{type(exc).__name__}: {exc}\n"
                "请先执行 .\\setup.ps1 或 pip install -r requirements.txt 安装 PySide6-Essentials。",
                file=sys.stderr,
            )
            return 1
        return run_pet(settings, hotkey_spec=args.hotkey, hidden=bool(args.hidden))
    finally:
        guard.release()


def cmd_open_web(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    from .launcher import open_web_result

    result = open_web_result(settings, run_id=args.run_id, t=args.t)
    if not result.ok:
        _show_launch_error("课伴网页", result.error or "网页没有打开")
        return 1
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    from .maintenance import cleanup_workspace, workspace_summary

    settings = Settings.from_env()
    before = workspace_summary(settings)
    result = cleanup_workspace(
        settings,
        keep_recent_runs=max(0, int(args.keep_runs)),
        dry_run=bool(args.dry_run),
    )
    after = workspace_summary(settings)
    payload = {
        "before": before,
        "after": after,
        "result": result,
        "note": "笔记、图片、画像、时间线、报告都不会被删除；只清可重建的中间产物。",
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        action = "将释放" if args.dry_run else "已释放"
        print(f"清理完成（{'预演' if args.dry_run else '实际'}）：{action} {result['freed']}")
        print(f"data 目录：{before['total']} → {after['total']}")
        print(payload["note"])
        if result.get("deleted"):
            for path in result["deleted"][:20]:
                print(f"- {path}")
            if len(result["deleted"]) > 20:
                print(f"- ... 另有 {len(result['deleted']) - 20} 项")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="classmate", description="ClassMate 课伴：带截图审核循环的学习笔记")
    sub = parser.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser("doctor", help="检查运行环境")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--probe-llm", action="store_true")
    doctor.add_argument("--probe-vision", action="store_true", help="发一张测试图给视觉模型，验证真的能看图")
    doctor.set_defaults(func=cmd_doctor)
    run = sub.add_parser("run", help="处理一个本地视频或 B 站链接")
    run.add_argument("source")
    run.add_argument("--subtitle", default=None)
    run.add_argument("--cookies", default=None)
    run.add_argument("--cookies-from-browser", default=None, help="从浏览器读取 cookies，如 edge / chrome / firefox")
    run.add_argument("--run-id", default=None)
    run.add_argument("--scenario", default=None, choices=["course", "general", "meeting", "training"], help="产出类型：Go 编程课 / 通用课程 / 会议纪要 / 培训手册")
    run.set_defaults(func=cmd_run)
    quick = sub.add_parser("quick", help="只处理当前几分钟，适合边看边记")
    quick.add_argument("source")
    quick.add_argument("--start", default="00:00", help="开始时间，如 05:30")
    quick.add_argument("--minutes", type=int, default=3, help="处理几分钟，默认 3，最多 15")
    quick.add_argument("--cookies", default=None)
    quick.add_argument("--cookies-from-browser", default=None, help="从浏览器读取 cookies，如 edge / chrome / firefox")
    quick.add_argument("--run-id", default=None)
    quick.add_argument("--scenario", default=None, choices=["course", "general", "meeting", "training"], help="产出类型：Go 编程课 / 通用课程 / 会议纪要 / 培训手册")
    quick.set_defaults(func=cmd_quick)
    live = sub.add_parser("live", help="不听链接：直接听电脑正在放的声音，边听边出笔记")
    live.add_argument("--chunk", type=float, default=90.0, help="每多少秒出一节，默认 90")
    live.add_argument("--subject", default="Go", help="课程名，用于热词和归档")
    live.add_argument("--scenario", default=None, choices=["course", "general", "meeting", "training"], help="产出类型：Go 编程课 / 通用课程 / 会议纪要 / 培训手册")
    live.add_argument("--device", default=None, help="指定扬声器的环回设备名，默认跟随系统默认输出")
    live.add_argument("--out", default=None, help="输出目录，默认 data/live")
    live.add_argument("--chunks", type=int, default=None, help="只跑几节就停，用于试跑")
    live.add_argument("--stop-file", default=None, help="出现这个文件就收尾；内容为 stop 时只停不出笔记，UI 用")
    live.add_argument("--no-note", action="store_true", help="只录音不生成笔记")
    live.set_defaults(func=cmd_live)
    live_note = sub.add_parser("live-note", help="用旁听已经转写好的段落生成笔记（停止后还能补出笔记）")
    live_note.add_argument("--out", required=True, help="旁听会话目录（里面有 chunk_*.txt）")
    live_note.add_argument("--subject", default="旁听", help="课程名或主题")
    live_note.add_argument("--scenario", default=None, choices=["course", "general", "meeting", "training"], help="产出类型：Go 编程课 / 通用课程 / 会议纪要 / 培训手册")
    live_note.set_defaults(func=cmd_live_note)
    clean = sub.add_parser("clean", help="清理可重建的缓存，不碰笔记和画像")
    clean.add_argument("--keep-runs", type=int, default=3, help="最近几次运行保留候选帧和下载视频，默认 3")
    clean.add_argument("--dry-run", action="store_true", help="只报告将释放多少空间，不删")
    clean.add_argument("--json", action="store_true")
    clean.set_defaults(func=cmd_clean)
    desktop = sub.add_parser("desktop", help="桌面课伴「小页」：悬浮提问 + 语音输入，自动识别当前视频段落")
    desktop.add_argument("--hotkey", default=os.environ.get("CLASSMATE_HOTKEY", "ctrl+alt+c"), help="默认 ctrl+alt+c")
    desktop.add_argument("--hidden", action="store_true", help="启动时只显示桌宠小页，不展开问答卡")
    desktop.set_defaults(func=cmd_desktop)
    web = sub.add_parser("open-web", help="启动本地服务并打开课伴网页（无终端窗口）")
    web.add_argument("--run-id", default=None)
    web.add_argument("--t", type=float, default=None)
    web.set_defaults(func=cmd_open_web)
    lst = sub.add_parser("list", help="列出历史运行")
    lst.set_defaults(func=cmd_list)
    prof = sub.add_parser("profile", help="查看/更新学习者画像")
    psub = prof.add_subparsers(dest="profile_action", required=True)
    show = psub.add_parser("show")
    show.set_defaults(func=cmd_profile)
    concept = psub.add_parser("add-concept")
    concept.add_argument("concept")
    concept.set_defaults(func=cmd_profile)
    pitfall = psub.add_parser("add-pitfall")
    pitfall.add_argument("error")
    pitfall.add_argument("--cause", default="")
    pitfall.set_defaults(func=cmd_profile)
    setp = psub.add_parser("set")
    setp.add_argument("file")
    setp.set_defaults(func=cmd_profile)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
