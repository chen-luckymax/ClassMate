r"""课伴交付前自检：把「用户上次踩过的坑」变成每次都跑的硬检查。

默认跑完四层：
1. 全量 pytest
2. 笔记数据不变量（重复结果/代码截图是否已去重、规范化是否幂等）
3. 真实新端网页 E2E（Chrome CDP，内置临时 API）：今日页、导入抽屉、设置页与本地服务状态
4. 真实桌面课伴（Windows）：进程/DPI、桌宠小页逐像素透明置顶窗口、真动画、真鼠标点击能开关问答卡、问答卡不挡小页且不出屏、全局热键能开关、截图留证

用法：
    .\.venv\Scripts\python.exe scripts\self_check.py

可选参数：
    --skip-pytest     只跑快速 UI/桌面实测（改版式时用）
    --no-desktop      没有桌面会话（CI/远程）时跳过桌面进程实测（卡片真实窗口自检仍会跑）
    --no-web          跳过 Chrome 网页实测
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if TYPE_CHECKING:
    from classmate.config import Settings

OUT_DIR = ROOT / "artifacts" / "self-check" / "latest"
CHROME_CANDIDATES = (
    os.environ.get("CHROME_PATH", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


def _ensure_venv() -> None:
    """requests/websockets/PIL 都装在 .venv 里；被系统 python 启动时自动重入。"""
    venv_py = ROOT / ".venv" / "Scripts" / "python.exe"
    if (
        platform.system() == "Windows"
        and venv_py.exists()
        and Path(sys.executable).resolve() != venv_py.resolve()
        and os.environ.get("CLASSMATE_SELF_CHECK_REEXEC") != "1"
    ):
        env = dict(os.environ)
        env["CLASSMATE_SELF_CHECK_REEXEC"] = "1"
        raise SystemExit(subprocess.run([str(venv_py), str(Path(__file__).resolve()), *sys.argv[1:]], cwd=ROOT, env=env).returncode)


class Report:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, name: str, ok: bool, detail: str = "", *, skipped: bool = False) -> bool:
        status = "SKIP" if skipped else ("PASS" if ok else "FAIL")
        self.items.append({"name": name, "ok": bool(ok), "skipped": bool(skipped), "status": status, "detail": detail})
        print(f"[{status}] {name}" + (f" — {detail}" if detail else ""), flush=True)
        return bool(ok)

    @property
    def ok(self) -> bool:
        return all(i["ok"] for i in self.items)

    def failed(self) -> list[dict]:
        return [i for i in self.items if not i["ok"]]


# --------------------------------------------------------------------- pytest
def check_pytest(rep: Report) -> None:
    started = time.time()
    try:
        env = dict(os.environ)
        # Unit tests run headless; otherwise Qt tests instantiate real Windows
        # windows while the desktop pet may be running and occasionally crash
        # the interpreter on teardown. Desktop checks below explicitly pop this
        # variable and use the real platform.
        env["QT_QPA_PLATFORM"] = "offscreen"
        env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
        go_bin = Path.home() / "Programs" / "go" / "bin"
        if go_bin.exists() and str(go_bin) not in env.get("PATH", ""):
            env["PATH"] = str(go_bin) + os.pathsep + env.get("PATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1200,
        )
    except subprocess.TimeoutExpired:
        rep.add("全量测试 pytest", False, "超过 20 分钟未结束")
        return
    lines = [ln.strip() for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()]
    tail = " | ".join(lines[-3:])[:400]
    if proc.returncode != 0:
        # Keep the full subprocess output so a transient Qt crash can be
        # diagnosed instead of only showing the last three frames.
        try:
            (ROOT / "artifacts" / "self-check" / "latest" / "self-check-pytest-failure.log").write_text(
                proc.stdout + "\n" + proc.stderr, encoding="utf-8"
            )
        except OSError:
            pass
    rep.add("全量测试 pytest", proc.returncode == 0, f"{time.time() - started:.1f}s · {tail}")


# --------------------------------------------------------------------- static
def check_icon(rep: Report) -> None:
    try:
        from PIL import Image

        path = ROOT / "assets" / "classmate.png"
        img = Image.open(path)
        assert img.mode == "RGBA", f"图标需要透明底 RGBA，实际 {img.mode}"
        w, h = img.size
        assert w >= 256 and h >= 256, f"分辨率太低：{w}x{h}"
        assert w == h, f"应为正方形：{w}x{h}"
        alpha = img.getchannel("A")
        assert alpha.getpixel((0, 0)) == 0, "四角应透明"
        gray = img.convert("L")
        import statistics

        px = [gray.getpixel((x, y)) for x in range(0, w, 8) for y in range(0, h, 8) if alpha.getpixel((x, y)) > 200]
        assert len(px) > 500, "不透明主体太小"
        spread = statistics.pstdev(px)
        assert spread > 25, f"图标细节对比不足（std={spread:.1f}），可能糊成一片"
        rep.add("皇冠图标资产", True, f"{w}x{h} RGBA，主体对比 std={spread:.1f}")
    except Exception as exc:
        rep.add("皇冠图标资产", False, f"{type(exc).__name__}: {exc}")


def check_pet_assets(rep: Report) -> None:
    """小页 17 张立绘、21 套动作、四档尺寸与 2.5D 曲线是否完整。"""
    try:
        from PIL import Image
        from classmate.pet_animations import ACTIONS, ALL_MENU_KEYS, FRAME_FILES, PET_SIZES, POSES, SPRITE_FILES, compute_pose

        assert len(POSES) >= 17 and set(SPRITE_FILES) == set(POSES), "立绘姿态表不完整"
        hashes: set[str] = set()

        def _check_sprite(filename: str) -> None:
            path = ROOT / "assets" / "pet" / filename
            assert path.exists(), f"缺少立绘 {filename}"
            hashes.add(hashlib.md5(path.read_bytes()).hexdigest())
            img = Image.open(path)
            assert img.mode == "RGBA" and img.size == (512, 512), f"{filename} 需要 512×512 RGBA"
            alpha = img.getchannel("A")
            assert alpha.getpixel((0, 0)) == 0, f"{filename} 四角应透明"
            alpha_pixels = getattr(alpha, "get_flattened_data", alpha.getdata)()
            opaque = sum(1 for value in alpha_pixels if value > 180)
            assert opaque > 512 * 512 * 0.12, f"{filename} 主体太小或空白（{opaque}）"

        for _pose, filename in SPRITE_FILES.items():
            _check_sprite(filename)
        for _frame, filename in FRAME_FILES.items():
            _check_sprite(filename)
        assert len(hashes) == len(POSES) + len(FRAME_FILES), "关键帧与立绘重复"
        manifest_path = ROOT / "assets" / "pet" / "manifest.json"
        assert manifest_path.exists(), "缺少动作清单 manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        canvas = manifest.get("canvas") or {}
        assert canvas.get("width") == 512 and canvas.get("height") == 512, "manifest 画布尺寸不对"
        anchor = canvas.get("anchor") or {}
        assert abs(float(anchor.get("x", 0)) - 0.5) < 1e-6 and abs(float(anchor.get("y", 0)) - 0.955) < 1e-6, "manifest 脚底锚点不对"
        assert set(manifest.get("actions") or {}) == set(ACTIONS), "manifest 动作表与代码不一致"
        assert set(manifest.get("frames") or {}) == set(FRAME_FILES), "manifest 帧表与代码不一致"
        assert any(kf.get("pose") == "idle_blink" for kf in manifest["actions"]["idle"].get("keyframes") or []), "manifest 未登记眨眼关键帧"
        for filename in (manifest.get("frames") or {}).values():
            assert (manifest_path.parent / filename).exists(), f"manifest 引用了不存在的帧 {filename}"
        for key in ("wave", "happy", "jump", "bounce", "sleep", "eat"):
            assert any(kf.pose in FRAME_FILES for kf in ACTIONS[key].keyframes), f"{key} 缺少主动作中间帧"
        for key, spec in ACTIONS.items():
            manifest_poses = [kf.get("pose") for kf in manifest["actions"][key].get("keyframes") or []]
            assert manifest_poses == [kf.pose for kf in spec.keyframes], f"{key} 关键帧与 manifest 不一致"
            for pose in manifest_poses:
                assert pose in POSES or pose in FRAME_FILES, f"{key} 引用了未知帧 {pose}"
        sounds = manifest.get("sounds") or {}
        from classmate.pet_sound import SOUND_FILES
        assert sounds == {cue: f"sounds/{filename}" for cue, filename in SOUND_FILES.items()}, "manifest 音效映射与代码不一致"
        for cue, rel in sounds.items():
            sound_path = manifest_path.parent / rel
            assert sound_path.exists() and sound_path.stat().st_size > 1000, f"缺少音效 {rel}"
            assert sound_path.read_bytes()[:4] == b"RIFF", f"{rel} 不是 WAV"
        assert [px for _label, px in PET_SIZES] == [96, 112, 136, 168], f"桌宠四档尺寸异常：{PET_SIZES}"
        assert len(ACTIONS) >= 21 and len(ALL_MENU_KEYS) >= 17, "动作库数量退回"
        for key in ALL_MENU_KEYS:
            spec = ACTIONS[key]
            assert spec.emoji and len(spec.lines) >= 4, f"{key} 缺菜单 emoji 或台词少于 4 条"
        for key in (k for k in ACTIONS if k not in {"idle", "drag"}):
            spec = ACTIONS[key]
            frames = [compute_pose(key, spec.duration * f) for f in (0.05, 0.25, 0.45, 0.65, 0.85)]
            depth = max(abs(f.yaw) for f in frames) + max(abs(f.pitch) for f in frames)
            assert depth > 0.5, f"{key} 没有 2.5D 透视深度变化"
        spin = [compute_pose("spin", 1.5 * f) for f in (0.0, 0.25, 0.5, 0.75)]
        assert min(f.scale_x for f in spin) >= 0.70, "转圈又退回压扁成纸片"
        assert max(abs(f.yaw) for f in spin) >= 25.0, "转圈缺少透视转角"
        assert "bounce" in ACTIONS and ACTIONS["bounce"].effect == "burst", "点击弹性反馈动作缺失"
        rep.add(
            "桌宠素材与2.5D动作库（17姿/眨眼帧/21动作/四档尺寸/体积光曲线）",
            True,
            f"{len(POSES)} 张 512px RGBA 各异 + {len(FRAME_FILES)} 张动作关键帧 · manifest 与代码动作/关键帧一致"
            f" · {len(ACTIONS)} 套动作带 yaw/pitch/glow 曲线 · 四档 {[px for _l, px in PET_SIZES]}px · 5 个短音效"
            f" · 菜单 {len(ALL_MENU_KEYS)} 项分 3 组·每组≥4 台词",
        )
    except Exception as exc:
        rep.add("桌宠素材与2.5D动作库（17姿/眨眼帧/21动作/四档尺寸/体积光曲线）", False, f"{type(exc).__name__}: {exc}")


def check_pet_companion(rep: Report) -> None:
    """专注计时、勿扰/减少动态、历史限长与问答卡练习页签是否都在。"""
    try:
        from classmate.pet_controller import MAX_HISTORY_MESSAGES
        from classmate.pet_focus import FocusTimer

        timer = FocusTimer(focus_seconds=25 * 60, break_seconds=5 * 60)
        timer.start("focus", now=100.0)
        assert timer.active() and timer.remaining(now=100.0) == 1500
        assert timer.tick(now=100.0 + 1500.0) == "focus"
        assert not timer.active() and timer.rounds_completed == 1
        timer.start("break", now=200.0)
        assert timer.tick(now=200.0 + 300.0) == "break"

        window_src = (ROOT / "classmate" / "pet_window.py").read_text(encoding="utf-8")
        assert "def hideEvent" in window_src and "self._timer.stop()" in window_src, "隐藏桌宠没有停表"
        assert "def set_quiet" in window_src and "def set_reduced_motion" in window_src, "缺少勿扰/减少动态实现"
        card_src = (ROOT / "classmate" / "pet_card.py").read_text(encoding="utf-8")
        mixture_src = ""
        mixin_path = ROOT / "classmate" / "pet_practice_mixin.py"
        if mixin_path.exists():
            mixture_src = mixin_path.read_text(encoding="utf-8")
        # Practice-page behaviour lives in PetPracticeMixin since P6.2; search
        # the card plus its mixin so either layout satisfies the contract.
        practice_src = card_src + "\n" + mixture_src
        for marker in ("def switch_tab", "def refresh_practice", "def _submit_practice", "practiceFinished", "quizFinished", "quiz_tab_btn", "def show_focus_summary"):
            assert marker in practice_src, f"问答卡缺少 {marker}"
        app_src = (ROOT / "classmate" / "pet_app.py").read_text(encoding="utf-8")
        for marker in ("📝 做一题", "🧠 小测一题", "💗 互动小页", "⏱️ 专注陪伴", "🤫 勿扰模式", "🔔 短音效", "🌀 减少动态", "def show_practice", "def show_quiz", "def quick_interact", "def _maybe_review_reminder", "def _set_sound_enabled", 'elif action == "set_dnd"', 'elif action == "set_reduced_motion"', 'elif action == "set_sound"'):
            assert marker in app_src, f"桌宠菜单入口缺少 {marker}"
        controller_src = (ROOT / "classmate" / "pet_controller.py").read_text(encoding="utf-8")
        assert "if not self.dnd" in controller_src and "capture_foreground" in controller_src, "勿扰模式没有拦住前台探测"
        assert MAX_HISTORY_MESSAGES == 40, f"对话历史上限异常：{MAX_HISTORY_MESSAGES}"
        rep.add(
            "桌宠陪伴能力（专注25/5·勿扰隐私·历史40条·三页签问答卡·快捷互动）",
            True,
            f"FocusTimer 25/5 分钟可完成/切换 · 隐藏停表 · 勿扰不探测前台 · 对话历史上限 {MAX_HISTORY_MESSAGES} 条"
            " · 问答卡含问课伴/做一题/小测三页签 · 快捷互动与专注汇总入口齐全",
        )
    except Exception as exc:
        rep.add("桌宠陪伴能力（专注25/5·勿扰·减少动态·历史40条·问答卡做一题）", False, f"{type(exc).__name__}: {exc}")


def check_pet_polish(rep: Report) -> None:
    """P1–P3 桌宠质感与学习闭环：眨眼/无镜像/甩出物理/分层随动/小测/错题队列/专注日志。"""
    title = "桌宠质感与学习闭环（眨眼/甩出/随动/小测/错题本/专注日志）"
    try:
        from classmate import profile as profile_mod
        from classmate.config import Settings
        from classmate.pet_animations import ACTIONS, FRAME_FILES, compute_pose
        from classmate.pet_journal import record_focus_event, summarize_focus, summary_line
        from classmate.pet_physics import is_settled, launch, launch_velocity, step_throw
        from classmate.pet_review import (
            build_review_queue,
            pick_daily_reminder,
            prioritize_exercises,
            record_review_pass,
        )
        from classmate.structured_quiz import build_note_questions, grade_structured, quiz_result_html

        # P1: blink + no whole-sprite mirror + wind sway signal
        assert compute_pose("idle", 1.62).pose == "idle_blink" and "idle_blink" in FRAME_FILES
        assert any(abs(compute_pose("idle", t).wind) > 0.02 for t in (0.2, 0.5, 0.8, 1.1))
        for key, spec in ACTIONS.items():
            for i in range(12):
                frame = compute_pose(key, spec.duration * i / 12.0, loop=True)
                assert not getattr(frame, "mirror", False), f"{key} 仍在整图镜像"
        render_src = (ROOT / "classmate" / "pet_render.py").read_text(encoding="utf-8")
        assert "SWAY_SLICES" in render_src and "_paint_sliced_body" in render_src, "缺少头发/缎带分层随动"
        assert "FOOT_ANCHOR_Y" in render_src and "prev_pose" in render_src, "缺少脚底锚点或双 pose 交叉淡入"

        # P2: throw physics + window wiring
        assert launch_velocity(10.0, 10.0) is None
        body = launch(600.0, 200.0, 900.0, -500.0)
        assert body is not None
        bounds = (0.0, 0.0, 1280.0, 720.0)
        for _ in range(900):
            body = step_throw(body, 1.0 / 60.0, bounds, 160.0, 160.0)
            assert 0.0 <= body.x <= 1280.0 - 160.0 and 0.0 <= body.y <= 720.0 - 160.0
            if is_settled(body):
                break
        assert is_settled(body) and body.bounces >= 1, "甩出物理没有落地/反弹/静止"
        window_src = (ROOT / "classmate" / "pet_window.py").read_text(encoding="utf-8")
        for marker in ("def start_throw", "def _step_throw", "def _finish_throw", "def throw_active"):
            assert marker in window_src, f"桌宠窗口缺少甩出接入 {marker}"

        # P3: grounded quiz
        note = (
            "## 1. 转 JSON\n"
            "先建一个结构体变量，再调 `json.Marshal` 把它变成字节切片。\n"
            "反过来要用 `json.Unmarshal` 还原，通常来自 `encoding/json` 包。\n"
            "改了会怎样：不检查 err 就调用 `json.Marshal` 可能拿到空结果，调试可用 `%+v` 打印。\n"
        )
        questions = build_note_questions(note, limit=4)
        confirmed = [q for q in questions if q.certainty == "confirmed"]
        assert confirmed, "笔记抽不出结构化小测题"
        q = confirmed[0]
        assert q.options[q.answer_index] == q.answer_text and "____" in q.prompt
        assert grade_structured(q, q.answer_index)["verdict"] == "correct"
        wrong = grade_structured(q, (q.answer_index + 1) % len(q.options))
        assert wrong["verdict"] == "incorrect" and wrong["correct"] is False
        sparse = build_note_questions("## 改了会怎样\n改了会怎样：不检查 err 就调用 `foo.Bar` 可能出错。\n", limit=2)
        assert sparse and sparse[0].certainty == "uncertain"
        assert grade_structured(sparse[0], 0)["correct"] is None, "不确定题不应瞎判"
        assert "&lt;" in quiz_result_html(
            {"title": "t", "prompt": "p", "options": ["a", "b", "c", "d"], "answer_index": 0,
             "answer_text": "<x>", "explanation": "e", "source_anchor": "s", "kind": "cloze"},
            {"verdict": "correct", "title": "ok", "answer_index": 0, "answer_text": "<x>",
             "explanation": "e", "source_anchor": "s"},
        )

        # P3: review queue + daily gate + mastery write-back
        rows = [
            {"id": 1, "exercise_key": "a", "run_id": "r", "question": "A", "passed": 0, "verdict": "incorrect"},
            {"id": 2, "exercise_key": "a", "run_id": "r", "question": "A2", "passed": 0, "verdict": "incorrect"},
            {"id": 3, "exercise_key": "b", "run_id": "r", "question": "B", "passed": 1, "verdict": "correct"},
            {"id": 4, "exercise_key": "c", "run_id": "r", "question": "C", "passed": 0, "verdict": "uncertain"},
        ]
        queue = build_review_queue(rows, run_id="r")
        assert [item.exercise_key for item in queue] == ["a"] and queue[0].fail_count == 2
        ordered, wrong_keys = prioritize_exercises(
            [type("Ex", (), {"key": "x", "title": "标题", "source": "出处"})(),
             type("Ex", (), {"key": "a", "title": "A", "source": "出处"})()],
            queue,
        )
        assert wrong_keys == {"a"} and ordered[0].key == "a"
        item, state = pick_daily_reminder(queue, {"version": 1, "reminded": {}, "mastered": {}}, "2026-12-16")
        assert item is not None and pick_daily_reminder(queue, state, "2026-12-16")[0] is None
        with tempfile.TemporaryDirectory(prefix="cm_check_review_") as tmp:
            settings = Settings(data_dir=Path(tmp) / "data")
            calls: list[str] = []

            class FakeStore:
                def __init__(self, _settings):
                    pass

                def add_learned_concept(self, concept):
                    calls.append(concept)

                def close(self):
                    pass

            original = profile_mod.ProfileStore
            profile_mod.ProfileStore = FakeStore
            try:
                assert record_review_pass(settings, "a", "结构体转 JSON", today="2026-12-16") is True
            finally:
                profile_mod.ProfileStore = original
            assert calls == ["结构体转 JSON"], "错题答对后没有写回已掌握概念"
            journal_path = Path(tmp) / "pet_focus_log.json"
            record_focus_event(journal_path, kind="focus", planned_seconds=1500, elapsed_seconds=1500,
                               completed=True, now=datetime(2026, 12, 15, 10, 0))
            record_focus_event(journal_path, kind="focus", planned_seconds=1500, elapsed_seconds=1500,
                               completed=True, now=datetime(2026, 12, 16, 10, 0))
            record_focus_event(journal_path, kind="break", planned_seconds=300, elapsed_seconds=300,
                               completed=True, now=datetime(2026, 12, 16, 10, 30))
            summary = summarize_focus(journal_path, today="2026-12-16")
            assert summary["today_sessions"] == 1 and summary["today_minutes"] == 25.0
            assert summary["today_break_minutes"] == 5.0 and summary["streak_days"] == 2
            assert "今日专注 1 次" in summary_line(summary) and "连续 2 天" in summary_line(summary)
        rep.add(title, True, "眨眼关键帧+无整图镜像+8 段随动+交叉淡入 · 甩出物理落地反弹静止 · 笔记小测确认/不确定门控 · 错题队列与每日一次提醒 · 专注日志今日/连续汇总")
    except Exception as exc:
        rep.add(title, False, f"{type(exc).__name__}: {exc}")


def check_pet_delight(rep: Report) -> None:
    """桌宠联动契约：中间帧已接入、音效映射存在、网页偏好命令与语音门控一致。"""
    title = "桌宠联动契约（关键帧/短音效/网页偏好与语音门控）"
    try:
        from classmate import pet_prefs, pet_sound
        from classmate.config import Settings
        from classmate.desktop_runs import desktop_command_path, write_desktop_command
        from classmate.pet_animations import ACTIONS

        for action, alt in (("wave", "wave_alt"), ("eat", "eat_alt"), ("sleep", "sleep_alt"), ("jump", "jump_alt")):
            assert any(k.pose == alt for k in ACTIONS[action].keyframes), f"{action} 缺少已登记的中间帧 {alt}"
        assert all((pet_sound.SOUND_DIR / fn).is_file() for fn in pet_sound.SOUND_FILES.values())
        assert pet_sound.cue_for_action("bounce") == "tap" and pet_sound.cue_for_action("eat") == "nom"
        assert pet_sound.cue_for_action("sleep") == "lullaby"

        with tempfile.TemporaryDirectory(prefix="cm_check_link_") as tmp:
            settings = Settings(data_dir=Path(tmp) / "data")
            pet_prefs.update_pet_ui(settings, size=112, pos={"x": 3, "y": 4})
            merged = pet_prefs.update_pet_ui(settings, dnd=True)
            assert merged["size"] == 112 and merged["pos"] == {"x": 3, "y": 4}
            assert pet_prefs.dnd_enabled(settings) is True and pet_prefs.web_voice_enabled(settings) is False
            for action, field, value in (
                ("set_dnd", "dnd", False),
                ("set_sound", "sound", False),
                ("set_reduced_motion", "reduced_motion", True),
            ):
                write_desktop_command(settings, action, **{field: value})
                cmd = json.loads(desktop_command_path(settings).read_text(encoding="utf-8"))
                assert cmd["action"] == action and cmd[field] is value, f"桌面命令 {action} payload 不一致"
            pet_prefs.update_pet_ui(settings, dnd=False)
            assert pet_prefs.web_voice_enabled(settings) is True

        assistant_src = (ROOT / "ui" / "assistant.py").read_text(encoding="utf-8")
        assert "pet_prefs.web_voice_enabled(settings())" in assistant_src and "st.audio_input(" in assistant_src
        assert "暂停麦克风录音与语音转写" in assistant_src
        panels_src = (ROOT / "ui" / "panels.py").read_text(encoding="utf-8")
        for key in ("desktop_dnd_toggle", "desktop_sound_toggle", "desktop_reduced_motion_toggle", "_desktop_flag_toggle("):
            assert key in panels_src, f"设置页缺少 {key}"
        listen_src = (ROOT / "ui" / "listen.py").read_text(encoding="utf-8")
        assert "勿扰中 · 仅可打字问" in listen_src
        rep.add(title, True, "4 张中间帧已登记接入 · 5 个原创短音效映射齐全 · 网页勿扰/短音效/减少动态偏好命令与语音门控一致")
    except Exception as exc:
        rep.add(title, False, f"{type(exc).__name__}: {exc}")


def check_code_audit(rep: Report) -> None:
    """静态体检：死模块、内部导入断裂、超长文件/函数等代码堆积信号。"""
    try:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "code_audit.py"), "--json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        data = json.loads(lines[-1]) if lines else {}
        if not data:
            raise RuntimeError((proc.stderr or proc.stdout or "无输出")[-300:])
        ok = bool(data.get("ok")) and proc.returncode == 0
        detail = (
            f"{data.get('files')} 文件 / {data.get('lines')} 行 · 死模块 {len(data.get('unreachable') or [])}"
            f" · 大文件提醒 {len(data.get('large_files') or [])} · 超长函数提醒 {len(data.get('long_functions') or [])}"
        )
        if not ok:
            detail += " · " + "；".join(data.get("errors") or [])[:300]
        rep.add("代码体检（死模块/堆积/超长函数）", ok, detail)
    except Exception as exc:
        rep.add("代码体检（死模块/堆积/超长函数）", False, f"{type(exc).__name__}: {exc}")


def check_note_data(rep: Report) -> None:
    try:
        from classmate.note_text import normalize_note_markdown

        code_markers = ("figures/code_", "figures/change_code_")
        result_re = re.compile(r"figures/(?:change_)?run_\d+\.png")
        go_fence_re = re.compile(r"^```(?:go|golang|go-change|golang-change)\s*$", re.MULTILINE)
        notes = sorted((ROOT / "data" / "videos").glob("*/note.md"))
        assert notes, "data/videos 下没有 note.md，无法检查笔记"
        total_code = 0
        total_result = 0
        problems: list[str] = []
        for path in notes:
            raw = path.read_text(encoding="utf-8")
            norm = normalize_note_markdown(raw)
            again = normalize_note_markdown(norm)
            name = path.parent.name
            if norm != again:
                problems.append(f"{name}: 规范化不是幂等的")
            if "```text" in norm:
                problems.append(f"{name}: 还残留重复的输出文本块")
            if any(m in norm for m in code_markers):
                problems.append(f"{name}: 还残留重复的代码截图")
            raw_code = len(go_fence_re.findall(raw))
            norm_code = len(go_fence_re.findall(norm))
            raw_result = len(result_re.findall(raw))
            norm_result = len(result_re.findall(norm))
            if norm_code < raw_code:
                problems.append(f"{name}: 代码块被误删（{raw_code} -> {norm_code}）")
            if norm_result < raw_result:
                problems.append(f"{name}: 运行结果图被误删（{raw_result} -> {norm_result}）")
            total_code += norm_code
            total_result += norm_result
        if problems:
            rep.add("笔记重复结果清理（全部数据）", False, "；".join(problems)[:500])
        else:
            rep.add("笔记重复结果清理（全部数据）", True, f"{len(notes)} 份笔记，保留 {total_code} 个代码块 / {total_result} 张运行结果图，无重复文本与代码截图")
    except Exception as exc:
        rep.add("笔记重复结果清理（全部数据）", False, f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------- CDP
class CDP:
    def __init__(self, port: int, profile: str, width: int = 1440, height: int = 1000) -> None:
        import requests
        from websockets.sync.client import connect

        self.counter = 0
        self.requests = requests
        chrome = next((c for c in CHROME_CANDIDATES if c and Path(c).exists()), None)
        if not chrome:
            raise RuntimeError("找不到 Chrome，无法做网页实测（可用 CHROME_PATH 指定）")
        self.proc = subprocess.Popen(
            [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--no-first-run",
                "--hide-scrollbars",
                f"--window-size={width},{height}",
                f"--remote-debugging-port={port}",
                f"--user-data-dir={profile}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        ws_url = None
        for _ in range(80):
            try:
                infos = self.requests.get(f"http://127.0.0.1:{port}/json/list", timeout=1).json()
                pages = [i for i in infos if i.get("type") == "page"]
                if pages:
                    ws_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                pass
            time.sleep(0.25)
        if not ws_url:
            self.close()
            raise RuntimeError("Chrome CDP 没有响应")
        self.ws = connect(ws_url, max_size=50_000_000, legacy=True)
        self.call("Page.enable")
        self.call("Runtime.enable")
        self.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})

    def call(self, method: str, params: dict | None = None) -> dict:
        self.counter += 1
        mid = self.counter
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def js(self, expr: str):
        res = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS 异常: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def js_obj(self, expr: str) -> dict:
        value = self.js(expr)
        if isinstance(value, dict):
            return value
        return json.loads(value)

    def navigate(self, url: str, ready_text: str = "ClassMate", timeout: float = 35.0) -> None:
        nav = self.call("Page.navigate", {"url": url})
        deadline = time.time() + timeout
        last: dict | None = None
        last_err = ""
        while time.time() < deadline:
            time.sleep(0.5)
            try:
                last = self.js_obj(
                    "(() => ({ready: document.readyState, url: location.href, text: (document.body.innerText||'').slice(0,500), "
                    "skeleton: !!document.querySelector('[aria-label=\"正在加载今日学习台\"]'), "
                    "hasApp: !!document.querySelector('.page')}))()"
                )
                last_err = ""
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                continue
            if last.get("hasApp") and not last.get("skeleton") and ready_text in last.get("text", ""):
                return
        raise RuntimeError(f"页面没有在 {timeout:.0f}s 内加载出来：{url} · nav={nav} · last={last} · err={last_err}")

    def screenshot(self, out: Path, full: bool = False) -> None:
        if full:
            metrics = self.call("Page.getLayoutMetrics")
            size = metrics.get("cssContentSize") or metrics.get("contentSize")
            height = min(int(size["height"]), 6000)
            params = {"format": "png", "captureBeyondViewport": True, "clip": {"x": 0, "y": 0, "width": 1440, "height": height, "scale": 1}}
        else:
            params = {"format": "png"}
        shot = self.call("Page.captureScreenshot", params)
        out.write_bytes(base64.b64decode(shot["data"]))

    def close(self) -> None:
        try:
            if getattr(self, "ws", None) is not None:
                self.ws.close()
        except Exception:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


def _start_embedded_api() -> tuple[subprocess.Popen[bytes], str]:
    """用临时端口拉起新端 API（同一份数据与前端构建），自检结束即关闭。"""
    port = _free_port()
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.Popen(
        [sys.executable, "-m", "classmate.api_fast", "--port", str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return proc, f"http://127.0.0.1:{port}"


HOME_SNAPSHOT_JS = r"""
(() => {
  const text = document.body.innerText || '';
  const img = document.querySelector('.brand-mark');
  return JSON.stringify({
    scrollY: Math.round(window.scrollY),
    text,
    nav: [...document.querySelectorAll('nav.nav button')].map(b => (b.innerText || '').trim()),
    brandWidth: img ? img.naturalWidth : 0,
    hasToday: !!document.querySelector('.today-main'),
    hasErrorPanel: !!document.querySelector('.error-panel'),
    hasSearch: !!document.querySelector('.search-trigger'),
    staleImport: text.includes('导入向导将在 B3 接入'),
  });
})()
"""

IMPORT_SNAPSHOT_JS = r"""
(() => {
  const d = document.querySelector('.import-drawer');
  return JSON.stringify({
    open: !!d,
    hasInput: !!(d && d.querySelector('input')),
    modeCount: d ? d.querySelectorAll('.import-modes button').length : 0,
    hasSubmit: !!(d && [...d.querySelectorAll('button')].some(b => (b.innerText || '').includes('开始导入'))),
    text: d ? d.innerText : '',
  });
})()
"""

SETTINGS_SNAPSHOT_JS = r"""
(() => {
  const root = document.querySelector('.settings-main');
  const text = root ? root.innerText : '';
  const pill = document.querySelector('.service-card .status-pill');
  return JSON.stringify({
    hasMain: !!root,
    text,
    switches: document.querySelectorAll('.settings-main [role=switch]').length,
    sizes: document.querySelectorAll('.settings-main .size-pills button').length,
    policies: document.querySelectorAll('.settings-main .policy-option').length,
    textareas: document.querySelectorAll('.settings-main textarea').length,
    error: !!document.querySelector('.settings-main .settings-state.error'),
    inlineError: document.querySelector('.settings-inline-error') ? document.querySelector('.settings-inline-error').innerText : '',
    serviceOk: pill ? (pill.innerText || '').trim() : '',
  });
})()
"""

REVIEW_SNAPSHOT_JS = r"""
(() => {
  const text = document.body.innerText || '';
  const buttons = [...document.querySelectorAll('button')].map(b => (b.innerText || '').trim());
  return JSON.stringify({
    text,
    stages: document.querySelectorAll('section[aria-label="复盘三步"] > div').length,
    hasPractice: !!document.querySelector('article[aria-label="正在练"]'),
    hasQueue: !!document.querySelector('article[aria-label="待复习队列"]'),
    hasFocus: !!document.querySelector('article[aria-label="专注统计"]'),
    hasWeak: !!document.querySelector('article[aria-label="薄弱点与误解"]'),
    hasQuiz: !!document.querySelector('article[aria-label="知识小测"]'),
    hasAlert: !!document.querySelector('main [role=alert]'),
    hasReveal: buttons.includes('看解析'),
    hasStartQuiz: buttons.includes('开始小测'),
    hasBack: buttons.includes('回到今日'),
  });
})()
"""


def check_web(rep: Report) -> None:
    import requests

    api_proc: subprocess.Popen[bytes] | None = None
    profile = tempfile.mkdtemp(prefix="cm_selfcheck_chrome_")
    cdp: CDP | None = None
    try:
        api_proc, api_base = _start_embedded_api()
        health: dict | None = None
        deadline = time.time() + 25
        while time.time() < deadline:
            if api_proc.poll() is not None:
                break
            try:
                resp = requests.get(f"{api_base}/api/v1/health", timeout=1.5)
                if resp.status_code == 200:
                    health = resp.json()
                    break
            except Exception:
                pass
            time.sleep(0.4)
        if not health:
            rep.add("本地服务健康", False, "新端 API（8788 同款）未能在 25 秒内启动")
            return
        db = health.get("db") or {}
        api_ok = health.get("status") == "ok" and bool(db.get("ok"))
        rep.add(
            "本地服务健康",
            api_ok,
            f"api v{health.get('api_version')} · db schema v{db.get('schema_version')} · {'ok' if api_ok else '异常'}",
        )
        if not api_ok:
            return

        # B4：新端 API 契约快照可访问 + 事件 SSE 握手可用（鉴权头、retry 注释）。
        api_errors: list[str] = []
        token = ""
        try:
            from classmate.api import load_api_token
            from classmate.config import Settings

            token = load_api_token(Settings.from_env())
            headers = {"X-ClassMate-Token": token}
            spec_resp = requests.get(f"{api_base}/api/v1/openapi.json", headers=headers, timeout=5)
            if spec_resp.status_code != 200:
                api_errors.append(f"OpenAPI 返回 {spec_resp.status_code}")
            else:
                paths = (spec_resp.json() or {}).get("paths") or {}
                for path in ("/api/v1/health", "/api/v1/events", "/api/v1/today", "/api/v1/learner/me", "/api/v1/review"):
                    if path not in paths:
                        api_errors.append(f"OpenAPI 缺少 {path}")
            with requests.get(
                f"{api_base}/api/v1/events?after=0",
                headers={**headers, "Accept": "text/event-stream"},
                stream=True,
                timeout=(3, 3),
            ) as sse_resp:
                if sse_resp.status_code != 200:
                    api_errors.append(f"SSE 返回 {sse_resp.status_code}")
                else:
                    chunk = next(sse_resp.iter_content(chunk_size=64), b"")
                    if b"retry:" not in (chunk or b""):
                        api_errors.append("SSE 首包缺少 retry 握手")
        except Exception as exc:
            api_errors.append(f"{type(exc).__name__}: {exc}")
        rep.add(
            "新端 API 契约/SSE",
            not api_errors,
            "；".join(api_errors)[:400] if api_errors else "OpenAPI 核心路径齐全 · SSE 事件流握手正常",
        )

        cdp = CDP(_free_port(), profile)
        cdp.navigate(f"{api_base}/")
        time.sleep(2.5)
        snap = cdp.js_obj(HOME_SNAPSHOT_JS)
        text = snap.get("text", "")
        p1: list[str] = []
        if snap.get("scrollY", 0) > 2:
            p1.append(f"打开页面没有回到页首：scrollY={snap.get('scrollY')}")
        if int(snap.get("brandWidth") or 0) <= 0:
            p1.append("品牌 logo 没加载好")
        if not snap.get("hasToday") or snap.get("hasErrorPanel"):
            p1.append("今日页没有正常渲染或出现错误面板")
        if "ClassMate" not in text or "小页与设置" not in text or "纸上课堂" not in text:
            p1.append("品牌/小页状态文案缺失")
        nav = snap.get("nav") or []
        for label in ("今日", "课堂", "复盘", "设置"):
            if label not in nav:
                p1.append(f"顶部导航缺少「{label}」")
        if snap.get("staleImport"):
            p1.append("今日页仍出现 B3 占位导入提示")
        cdp.screenshot(OUT_DIR / "web-home.png")
        rep.add(
            "新端今日页（回顶/品牌/导航）",
            not p1,
            "；".join(p1)[:400] if p1 else "今日页正常渲染 · 导航齐全 · 无错误面板",
        )

        # 导入抽屉：命令面板 -> 导入新视频 -> 打开抽屉，不提交真实任务
        p2: list[str] = []
        if snap.get("hasSearch"):
            cdp.js("(() => { const b=document.querySelector('.search-trigger'); if (!b) return false; b.click(); return true; })()")
            time.sleep(0.4)
            cdp.js(
                "(() => { const b=[...document.querySelectorAll('.palette button')]"
                ".find(e => (e.innerText || '').includes('导入新视频')); if (!b) return false; b.click(); return true; })()"
            )
            time.sleep(0.6)
            drawer = cdp.js_obj(IMPORT_SNAPSHOT_JS)
            if not drawer.get("open"):
                p2.append("命令面板的「导入新视频」没有打开导入抽屉")
            else:
                if not drawer.get("hasInput"):
                    p2.append("导入抽屉缺少来源输入框")
                if drawer.get("modeCount") != 2:
                    p2.append(f"导入模式按钮数量不对：{drawer.get('modeCount')}")
                if not drawer.get("hasSubmit"):
                    p2.append("导入抽屉缺少「开始导入」按钮")
                if "视频链接或本地路径" not in (drawer.get("text") or ""):
                    p2.append("导入抽屉文案不完整")
                cdp.screenshot(OUT_DIR / "web-import.png")
                cdp.js("window.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true})); true")
                time.sleep(0.4)
            if cdp.js_obj(IMPORT_SNAPSHOT_JS).get("open"):
                p2.append("按 Esc 没有关闭导入抽屉")
        else:
            p2.append("找不到搜索/快捷指令入口")
        rep.add(
            "新端导入抽屉（入口/字段/Esc 关闭）",
            not p2,
            "；".join(p2)[:400] if p2 else "命令面板可打开导入抽屉 · 链接/本地路径与两种模式齐全 · Esc 可关",
        )

        # 设置页：小页开关、大小、自动接入策略与本地服务状态
        p3: list[str] = []
        cdp.js(
            "(() => { const b=[...document.querySelectorAll('nav.nav button')]"
            ".find(e => (e.innerText || '').trim() === '设置'); if (!b) return false; b.click(); return true; })()"
        )
        deadline = time.time() + 8
        settings: dict = {}
        while time.time() < deadline:
            time.sleep(0.4)
            settings = cdp.js_obj(SETTINGS_SNAPSHOT_JS)
            if settings.get("hasMain") and "小页怎么陪你" in (settings.get("text") or ""):
                break
        stext = settings.get("text", "")
        if not settings.get("hasMain"):
            p3.append("设置页没有打开")
        if settings.get("error"):
            p3.append("设置页加载失败")
        if settings.get("inlineError"):
            p3.append(f"设置页同步错误：{settings.get('inlineError')}")
        for marker in ("课伴与设置", "小页怎么陪你", "自动接入与隐私", "本地服务"):
            if marker not in stext:
                p3.append(f"设置页缺少区块：{marker}")
        if settings.get("switches") != 5:
            p3.append(f"小页开关数量不对：{settings.get('switches')}")
        if settings.get("sizes") != 4:
            p3.append(f"小页大小档位数量不对：{settings.get('sizes')}")
        if settings.get("policies") != 3:
            p3.append(f"自动接入策略数量不对：{settings.get('policies')}")
        if settings.get("textareas", 0) > 0:
            p3.append("设置页出现多行编辑框（疑似旧的 JSON 画像编辑器）")
        if "学习者画像" in stext or "JSON 编辑器" in stext:
            p3.append("设置页再次出现「学习者画像 / JSON 编辑器」字样")
        if settings.get("serviceOk") != "在线":
            p3.append(f"本地服务状态不是在线：{settings.get('serviceOk')!r}")
        cdp.screenshot(OUT_DIR / "web-settings.png")
        cdp.js(
            "(() => { const b=[...document.querySelectorAll('.settings-main button')]"
            ".find(e => (e.innerText || '').trim() === '回到今日'); if (!b) return false; b.click(); return true; })()"
        )
        time.sleep(0.5)
        back = cdp.js_obj(HOME_SNAPSHOT_JS)
        if not back.get("hasToday"):
            p3.append("设置页的「回到今日」没有回到今日页")
        rep.add(
            "新端设置页（小页开关/大小/自动接入/服务状态）",
            not p3,
            "；".join(p3)[:400] if p3 else "5 个开关 + 4 档大小 + 3 种接入策略 · 本地服务在线 · 无 JSON 画像编辑器",
        )
        _check_web_review(cdp, rep)
    except Exception as exc:
        rep.add("新端网页实测", False, f"{type(exc).__name__}: {exc}")
    finally:
        if cdp is not None:
            cdp.close()
        if api_proc is not None:
            try:
                api_proc.terminate()
                api_proc.wait(timeout=5)
            except Exception:
                try:
                    api_proc.kill()
                except Exception:
                    pass
        shutil.rmtree(profile, ignore_errors=True)


def _check_web_review(cdp: "CDP", rep: Report) -> None:
    """复盘空间实测：三段式、队列、解析展开、小测入口和回到今日。"""
    p: list[str] = []
    cdp.js(
        "(() => { const b=[...document.querySelectorAll('nav.nav button')]"
        ".find(e => (e.innerText || '').trim() === '复盘'); if (!b) return false; b.click(); return true; })()"
    )
    deadline = time.time() + 8
    snap: dict = {}
    while time.time() < deadline:
        time.sleep(0.4)
        snap = cdp.js_obj(REVIEW_SNAPSHOT_JS)
        if "把错题练成自己的" in (snap.get("text") or "") and snap.get("hasQueue"):
            break
    text = snap.get("text") or ""
    if "把错题练成自己的" not in text:
        p.append("复盘页没有打开")
    if snap.get("stages") != 3:
        p.append(f"三段式阶段卡数量不对：{snap.get('stages')}")
    for key, label in (
        ("hasPractice", "正在练卡片"), ("hasQueue", "待复习队列"), ("hasFocus", "专注统计"),
        ("hasWeak", "薄弱点与误解"), ("hasQuiz", "知识小测"),
    ):
        if not snap.get(key):
            p.append(f"复盘页缺少{label}")
    if snap.get("hasAlert"):
        p.append("复盘页出现错误提示")
    for marker in ("复盘空间", "待复习", "正在练", "已掌握", "专注统计", "知识小测"):
        if marker not in text:
            p.append(f"复盘页缺少文案：{marker}")
    if not snap.get("hasStartQuiz"):
        p.append("知识小测缺少「开始小测」按钮")
    if snap.get("hasReveal"):
        cdp.js(
            "(() => { const b=[...document.querySelectorAll('button')]"
            ".find(e => (e.innerText || '').trim() === '看解析'); if (!b) return false; b.click(); return true; })()"
        )
        time.sleep(0.5)
        revealed = cdp.js_obj(REVIEW_SNAPSHOT_JS)
        if "解析 / 参考" not in (revealed.get("text") or ""):
            p.append("点「看解析」后没有展开解析")
    cdp.screenshot(OUT_DIR / "web-review.png")
    cdp.js(
        "(() => { const b=[...document.querySelectorAll('main button')]"
        ".find(e => (e.innerText || '').trim() === '回到今日'); if (!b) return false; b.click(); return true; })()"
    )
    time.sleep(0.5)
    if not cdp.js_obj(HOME_SNAPSHOT_JS).get("hasToday"):
        p.append("复盘页「回到今日」没有回到今日页")
    rep.add(
        "新端复盘空间（三段式/错题/小测/专注/薄弱点）",
        not p,
        "；".join(p)[:400] if p else "三段式阶段卡 + 正在练/待复习/已掌握 + 专注统计 + 薄弱点 + 知识小测 齐全 · 看解析可展开 · 可回今日",
    )


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# --------------------------------------------------------------------- desktop
def _enable_dpi_awareness() -> None:
    if platform.system() != "Windows":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _enum_classmate_windows(pid: int) -> list[dict]:
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    items: list[dict] = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lparam):
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            if "课伴" in title:
                r = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(r))
                wpid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
                if int(wpid.value) == int(pid):
                    exstyle = int(user32.GetWindowLongW(hwnd, -20)) & 0xFFFFFFFF
                    items.append(
                        {
                            "hwnd": int(hwnd),
                            "title": title,
                            "pid": int(wpid.value),
                            "left": r.left,
                            "top": r.top,
                            "right": r.right,
                            "bottom": r.bottom,
                            "w": r.right - r.left,
                            "h": r.bottom - r.top,
                            "visible": bool(user32.IsWindowVisible(hwnd)),
                            "layered": bool(exstyle & 0x00080000),
                            "topmost": bool(exstyle & 0x00000008),
                            "toolwindow": bool(exstyle & 0x00000080),
                        }
                    )
        return True

    user32.EnumWindows(proc(cb), 0)
    return items


def _process_alive(pid: int) -> bool:
    from classmate.winproc import process_alive

    return process_alive(pid)


def _dpi_awareness(pid: int) -> int:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return -1
    try:
        val = ctypes.c_int(-1)
        hr = ctypes.windll.shcore.GetProcessDpiAwareness(handle, ctypes.byref(val))
        return int(val.value) if hr == 0 else -1
    finally:
        kernel32.CloseHandle(handle)


def _real_click(x: int, y: int) -> None:
    """Real left click; gated by ``CLASSMATE_ALLOW_REAL_MOUSE``.

    Raises :class:`classmate.win_mouse.RealMouseDisabledError` when the gate is
    closed, so callers can skip the real-input step instead of FAILing.
    """
    from classmate import win_mouse

    win_mouse.real_click(int(x), int(y))


def _tap_hotkey_ctrl_alt_c() -> None:
    """Real Ctrl+Alt+C combo; gated by ``CLASSMATE_ALLOW_REAL_MOUSE``."""
    from classmate import win_mouse

    win_mouse.hotkey_combo(0x11, 0x12, 0x43)


def _wait_state(state_path: Path, want: bool, timeout: float = 5.0) -> dict | None:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        time.sleep(0.25)
        try:
            last = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if bool(last.get("panel_open")) is want:
            return last
    return last


def _click_pet_for_panel(state_path: Path, want: bool, x: int, y: int, attempts: int = 3, timeout: float = 3.0) -> dict | None:
    """Real-click the orb and wait for panel_open; retry once on transient focus loss.

    When real input is disabled (default), no click is injected: the latest
    state file is returned so the caller can verify state without stealing the
    user's cursor.
    """
    from classmate import win_mouse

    if not win_mouse.real_mouse_enabled():
        return _wait_state(state_path, want, timeout=timeout)
    last = None
    for attempt in range(max(1, attempts)):
        _real_click(x, y)
        last = _wait_state(state_path, want, timeout=timeout)
        if last and bool(last.get("panel_open")) is want:
            return last
        # 文件写入可能比最后一次轮询慢半拍：重试前先重新读一次，避免把已切好的面板又点回去。
        try:
            refreshed = json.loads(state_path.read_text(encoding="utf-8"))
            if bool(refreshed.get("panel_open")) is want:
                return refreshed
        except Exception:
            pass
        if attempt + 1 < max(1, attempts):
            time.sleep(0.2)
    return last


def _set_desktop_reduced_motion(settings: "Settings", enabled: bool, timeout: float = 3.0) -> None:
    """Ask the running desktop pet to toggle reduced-motion and wait for pet_ui.json."""
    from classmate.desktop_runs import write_desktop_command
    from classmate.pet_prefs import load_pet_ui

    write_desktop_command(settings, "set_reduced_motion", reduced_motion=enabled)
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.1)
        if load_pet_ui(settings).get("reduced_motion") is enabled:
            return
    raise AssertionError(f"桌宠没有响应减少动态开关（reduced_motion={enabled}）")


def _wait_panel_window(pid: int, timeout: float = 3.0) -> tuple[dict | None, list[dict]]:
    """Poll ClassMate windows until the ask-card window appears; return it plus latest window list."""
    wins: list[dict] = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.25)
        wins = [w for w in _enum_classmate_windows(pid) if w["visible"] and w["title"] == "课伴"]
        panels = [w for w in wins if w["w"] >= 400]
        if panels:
            return max(panels, key=lambda w: w["w"] * w["h"]), wins
    return None, wins


def _measure_orb_animation(orb_box: tuple[int, int, int, int], settings: "Settings", pid: int) -> tuple[object, int, str]:
    """Grab two frames of the pet; temporarily disable reduced-motion if the user enabled it."""
    from PIL import ImageChops, ImageGrab
    from classmate.pet_prefs import load_pet_ui, update_pet_ui

    reduced_was_on = bool(load_pet_ui(settings).get("reduced_motion"))
    restore_note = ""
    if reduced_was_on:
        _set_desktop_reduced_motion(settings, False)
        time.sleep(0.3)
    try:
        first = ImageGrab.grab(bbox=orb_box).convert("RGB")
        time.sleep(0.46)
        second = ImageGrab.grab(bbox=orb_box).convert("RGB")
    finally:
        if reduced_was_on:
            try:
                if _process_alive(pid):
                    _set_desktop_reduced_motion(settings, True)
                else:
                    update_pet_ui(settings, reduced_motion=True)
                    restore_note = " · 减少动态偏好已直接写回"
            except Exception as exc:
                try:
                    update_pet_ui(settings, reduced_motion=True)
                    restore_note = f" · 减少动态偏好已直接写回（{type(exc).__name__}）"
                except Exception:
                    restore_note = f" · 减少动态偏好恢复失败：{type(exc).__name__}: {exc}"
    diff = ImageChops.difference(first, second)
    getter = getattr(diff, "get_flattened_data", diff.getdata)
    changed = sum(1 for pixel in getter() if max(pixel) > 18)
    return first, changed, restore_note


def check_desktop(rep: Report) -> None:
    if platform.system() != "Windows":
        rep.add("桌面课伴实测", True, "非 Windows，跳过", skipped=True)
        return
    _enable_dpi_awareness()
    state_path = ROOT / "data" / "desktop_state.json"
    try:
        from PIL import ImageGrab
        import statistics

        state = json.loads(state_path.read_text(encoding="utf-8"))
        pid = int(state.get("pid") or 0)
        assert pid and _process_alive(pid), f"桌面进程不在：pid={pid}"
        assert state.get("orb"), "desktop_state 里 orb=false，桌宠小页没开"
        assert state.get("engine") == "pyside6", f"桌面进程还是旧壳子（engine={state.get('engine')}），不是 PySide6 小页桌宠"
        assert "focus" in state and "dnd" in state, "桌面进程还是旧版本（desktop_state 缺 focus/dnd），请重启课伴"
        aware = _dpi_awareness(pid)
        assert aware == 2, f"桌面进程 DPI awareness={aware}，应为 2（否则 125% 缩放下会发糊）"
        screen = ImageGrab.grab()
        assert screen.size[0] >= 1280 and screen.size[1] >= 720, f"屏幕尺寸异常：{screen.size}"

        wins = [w for w in _enum_classmate_windows(pid) if w["visible"] and w["title"] == "课伴"]
        orbs = [w for w in wins if w["w"] < 300]
        assert orbs, f"找不到桌宠小页窗口：{wins}"
        orb = max(orbs, key=lambda w: w["w"])
        assert orb["w"] >= 72 and orb["h"] >= 72, f"桌宠太小或没按 DPI 放大：{orb['w']}x{orb['h']}"
        assert orb["layered"] and orb["topmost"] and orb["toolwindow"], (
            f"桌宠窗口不是逐像素透明/置顶工具窗：{ {k: orb.get(k) for k in ('layered', 'topmost', 'toolwindow')} }"
        )
        assert orb["left"] >= 0 and orb["top"] >= 0 and orb["right"] <= screen.width and orb["bottom"] <= screen.height, (
            f"桌宠跑到屏幕外了：{orb}"
        )

        # 真实鼠标默认关闭：不抢用户光标，改用状态文件 + 窗口枚举验证。
        # 只有显式设置 CLASSMATE_ALLOW_REAL_MOUSE=1 才注入真实点击/热键。
        from classmate import win_mouse

        real = win_mouse.real_mouse_enabled()
        real_note = (
            "真实鼠标开启：已注入真实点击/热键"
            if real
            else "真实鼠标关闭：使用状态文件/窗口枚举验证；如需真实点击/热键设置 CLASSMATE_ALLOW_REAL_MOUSE=1"
        )
        initial_open = bool(state.get("panel_open"))
        orb_x = orb["left"] + orb["w"] // 2
        orb_y = orb["top"] + orb["h"] // 2

        panel: dict | None = None
        spread: float | None = None
        hotkey_note = ""
        if real:
            # 真鼠标点悬浮球：面板必须打开；再点能收起；最后回到初始状态
            if initial_open:
                state = _click_pet_for_panel(state_path, False, orb_x, orb_y)
                assert state and not state.get("panel_open"), "面板初始打开，点击悬浮球没有收起"
            state = _click_pet_for_panel(state_path, True, orb_x, orb_y)
            assert state and state.get("panel_open"), "真实点击悬浮球后面板没有打开（panel_open 仍为 false）"
            assert state.get("status"), "打开面板后状态栏为空"
            # 切到别的窗口/没有匹配视频时，也必须自动接上最近课程，不能是灰色空壳。
            assert state.get("run_id"), f"打开面板后没有接上任何课程：{state}"
            assert state.get("match_source") in {"auto", "recent", "manual"}, f"match_source 异常：{state.get('match_source')}"

            panel, wins = _wait_panel_window(pid)
            assert panel, f"panel_open=true 但找不到可见问答卡窗口：{wins}"
            assert panel["w"] >= 500 and panel["h"] >= 700, f"问答卡物理尺寸偏小（可能未按 DPI 放大）：{panel['w']}x{panel['h']}"
            assert panel["layered"] and panel["topmost"] and panel["toolwindow"], "问答卡不是逐像素透明/置顶工具窗"
            assert panel["left"] >= 0 and panel["top"] >= 0 and panel["right"] <= screen.width and panel["bottom"] <= screen.height, (
                f"问答卡跑出屏幕了：{panel}"
            )
            orb_cx = orb["left"] + orb["w"] // 2
            orb_cy = orb["top"] + orb["h"] // 2
            assert not (
                panel["left"] <= orb_cx <= panel["right"] and panel["top"] <= orb_cy <= panel["bottom"]
            ), "问答卡挡住了小页中心，用户会点不到桌宠"
            assert panel["right"] <= orb["left"] or panel["left"] >= orb["right"] or panel["bottom"] <= orb["top"] or panel["top"] >= orb["bottom"], (
                "问答卡和小页窗口重叠，拖拽或点击会互相遮挡"
            )

            shot = ImageGrab.grab()
            shot.save(OUT_DIR / "desktop.png")
            crop = shot.crop((max(0, panel["left"] - 8), max(0, panel["top"] - 8), min(shot.width, panel["right"] + 8), min(shot.height, panel["bottom"] + 8)))
            crop.save(OUT_DIR / "desktop-panel.png")
            gray = crop.convert("L")
            sample = [gray.getpixel((x, y)) for x in range(0, gray.width, 6) for y in range(0, gray.height, 6)]
            spread = statistics.pstdev(sample)
            assert spread > 12, f"问答卡截图几乎一片纯色（std={spread:.1f}），可能没画出来"

            # 验证点击可以收起
            orb_now = next((w for w in wins if w["title"] == "课伴" and w["w"] < 300), orb)
            state = _click_pet_for_panel(
                state_path,
                False,
                orb_now["left"] + orb_now["w"] // 2,
                orb_now["top"] + orb_now["h"] // 2,
            )
            assert state and not state.get("panel_open"), "再点桌宠问答卡没有收起"

            # 全局热键（默认 Ctrl+Alt+C）必须真的能开能关；不是只显示在提示里。
            if str(state.get("hotkey") or "").lower() == "ctrl+alt+c" and not state.get("hotkey_error"):
                _tap_hotkey_ctrl_alt_c()
                hot_state = _wait_state(state_path, True, timeout=3.0)
                assert hot_state and hot_state.get("panel_open"), "按 Ctrl+Alt+C 没有打开问答卡（热键没生效）"
                _tap_hotkey_ctrl_alt_c()
                hot_state = _wait_state(state_path, False, timeout=3.0)
                assert hot_state and not hot_state.get("panel_open"), "再按 Ctrl+Alt+C 没有收起问答卡"
                hotkey_note = " · 热键能开能关"

            # 恢复到自检开始前的状态
            if initial_open:
                with win_mouse.save_cursor_position():
                    _real_click(orb_now["left"] + orb_now["w"] // 2, orb_now["top"] + orb_now["h"] // 2)
                _wait_state(state_path, True)
        else:
            # 默认模式：不注入点击。面板若已由用户打开，核对其窗口几何/遮挡；
            # 面板关闭时只核对状态一致性，不把"没点开"记为失败。
            if state.get("status"):
                assert state.get("run_id"), f"打开面板后没有接上任何课程：{state}"
                assert state.get("match_source") in {"auto", "recent", "manual"}, f"match_source 异常：{state.get('match_source')}"
            if state.get("panel_open"):
                panel, wins = _wait_panel_window(pid)
                assert panel, f"panel_open=true 但找不到可见问答卡窗口：{wins}"
                assert panel["w"] >= 500 and panel["h"] >= 700, f"问答卡物理尺寸偏小（可能未按 DPI 放大）：{panel['w']}x{panel['h']}"
                assert panel["layered"] and panel["topmost"] and panel["toolwindow"], "问答卡不是逐像素透明/置顶工具窗"
                assert panel["left"] >= 0 and panel["top"] >= 0 and panel["right"] <= screen.width and panel["bottom"] <= screen.height, (
                    f"问答卡跑出屏幕了：{panel}"
                )
                orb_cx = orb["left"] + orb["w"] // 2
                orb_cy = orb["top"] + orb["h"] // 2
                assert not (
                    panel["left"] <= orb_cx <= panel["right"] and panel["top"] <= orb_cy <= panel["bottom"]
                ), "问答卡挡住了小页中心，用户会点不到桌宠"
                assert panel["right"] <= orb["left"] or panel["left"] >= orb["right"] or panel["bottom"] <= orb["top"] or panel["top"] >= orb["bottom"], (
                    "问答卡和小页窗口重叠，拖拽或点击会互相遮挡"
                )
                shot = ImageGrab.grab()
                shot.save(OUT_DIR / "desktop.png")
                crop = shot.crop((max(0, panel["left"] - 8), max(0, panel["top"] - 8), min(shot.width, panel["right"] + 8), min(shot.height, panel["bottom"] + 8)))
                crop.save(OUT_DIR / "desktop-panel.png")
                gray = crop.convert("L")
                sample = [gray.getpixel((x, y)) for x in range(0, gray.width, 6) for y in range(0, gray.height, 6)]
                spread = statistics.pstdev(sample)
                assert spread > 12, f"问答卡截图几乎一片纯色（std={spread:.1f}），可能没画出来"

        # 桌宠小页必须在真屏上显示且持续播放动画（截图两帧有可见像素变化）。
        from classmate.config import Settings

        orb_first, changed, restore_note = _measure_orb_animation(
            (orb["left"], orb["top"], orb["right"], orb["bottom"]),
            Settings(),
            pid,
        )
        assert changed > 25, f"桌宠小页没有在播放动画（变化像素仅 {changed}）"
        orb_first.save(OUT_DIR / "desktop-orb.png")

        panel_note = (
            f"问答卡 {panel['w']}x{panel['h']} 不出屏不挡小页" if panel else "问答卡未打开（默认模式未注入点击）"
        )
        shot_note = f"截图对比 std={spread:.1f}" if spread is not None else "未截问答卡（面板关闭）"
        rep.add(
            "桌面课伴实测（DPI/小页真透明动画/真点击/热键/清晰问答卡）",
            True,
            f"pid={pid} awareness=2 · 小页 {orb['w']}x{orb['h']} 逐像素透明+置顶+工具窗"
            f"（动画变化像素 {changed}）"
            f" · 已接课 {state.get('run_id')}（{state.get('match_source')}）"
            f" · {panel_note}{hotkey_note} · {shot_note}{restore_note} · {real_note}",
        )
    except Exception as exc:
        rep.add("桌面课伴实测（DPI/小页真透明动画/真点击/热键/清晰问答卡）", False, f"{type(exc).__name__}: {exc}")


def check_card_window(rep: Report) -> None:
    """真实 Windows 窗口验收小页：两态/吸附/拖拽/做题/小测一屏布局。"""
    name = "小页卡片布局/两态/贴边吸附/拖拽（真实 Windows 窗口）"
    if platform.system() != "Windows":
        rep.add(name, True, "非 Windows，跳过", skipped=True)
        return
    script = ROOT / "scripts" / "card_window_check.py"
    env = dict(os.environ)
    env.pop("QT_QPA_PLATFORM", None)  # 必须是真实平台，不能用 offscreen
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(
            [sys.executable, str(script)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            env=env,
        )
    except subprocess.TimeoutExpired:
        rep.add(name, False, "超过 180 秒未结束")
        return
    ev_path = OUT_DIR / "card-window.json"
    try:
        ev = json.loads(ev_path.read_text(encoding="utf-8"))
    except Exception:
        ev = {}
    if proc.returncode != 0 or not ev.get("ok"):
        lines = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()
        tail = " | ".join(lines[-6:])[:600]
        rep.add(name, False, f"exit={proc.returncode} · {tail}")
        return
    area = ev.get("screen") or {}
    anchor = ev.get("anchor") or {}
    drag = ev.get("drag") or {}
    focus = ev.get("focus") or {}
    wide = ev.get("wide") or {}
    practice = ev.get("practice") or {}
    quiz = ev.get("quiz") or {}
    quiz_initial = quiz.get("initial") or {}
    dock = ev.get("dock") or {}
    dock_left = dock.get("left") or {}
    dock_right = dock.get("right") or {}
    rep.add(
        name,
        True,
        f"platform={ev.get('platform')} · 屏幕可用区 {area.get('w')}x{area.get('h')}"
        f" · 初始锚点 ({anchor.get('x')},{anchor.get('y')})"
        f" · 问课伴聚焦 {focus.get('size')} 回答视口 {focus.get('chat_viewport_h')}px≈{focus.get('visible_lines')} 行、7 行典型回答滚动 {focus.get('chat_scroll_max')}px、反馈条不重复"
        f" · 对照模式 {wide.get('wide')}（宽 {wide.get('wide_expected_w')}）→ 收起精确回 {wide.get('back_to_compact')}"
        f" · 做题 {practice.get('size')} {practice.get('count_text')} 题干滚动 {practice.get('statement_scroll_max')} 代码框 {practice.get('code_h')}px 结果 {practice.get('result_h')}px"
        f" · 小测 {quiz_initial.get('count_text')} 选项高 {quiz_initial.get('option_h')} 答后结果 {((quiz.get('answered') or {}).get('result_h'))}px 切题 {((quiz.get('after_next') or {}).get('count_text'))}"
        f" · ask→practice→quiz→ask ×{len([r for r in ev.get('rounds', []) if r.get('tab') == 'ask'])} 轮回同坐标、切页无漂移"
        f" · 头部拖拽 Δ{drag.get('delta')} → {drag.get('after')}（card_pos={drag.get('saved_card_pos')}）"
        f" · 真实鼠标拖拽 Δ{(ev.get('native_drag') or {}).get('delta')} 锚点跟上；按钮按下不拖动"
        f" · 贴边吸附 left={dock_left.get('rect')} right={dock_right.get('rect')}（展开对照仍贴边）"
        f" · 截图 card-ask-focus.png / card-ask-wide.png / card-practice.png / card-quiz.png / card-quiz-answered.png",
    )


def main() -> int:
    _ensure_venv()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="课伴交付前全量自检")
    ap.add_argument("--skip-pytest", action="store_true", help="跳过 pytest（只测静态数据、网页和桌面）")
    ap.add_argument("--no-web", action="store_true", help="跳过 Chrome 网页实测")
    ap.add_argument("--no-desktop", action="store_true", help="跳过桌面课伴实测")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rep = Report()
    print("== 课伴自检 ==", flush=True)
    if not args.skip_pytest:
        check_pytest(rep)
    check_icon(rep)
    check_pet_assets(rep)
    check_pet_companion(rep)
    check_pet_polish(rep)
    check_pet_delight(rep)
    check_code_audit(rep)
    check_note_data(rep)
    if not args.no_web:
        check_web(rep)
    if not args.no_desktop:
        check_desktop(rep)
    # 独立临时实例（临时数据目录、不碰正在运行的桌面进程）；即使 --no-desktop
    # 也保留这项，因为它验证的是卡片几何/拖拽本身，不依赖桌面进程状态。
    check_card_window(rep)

    data = {
        "ok": rep.ok,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "checks": rep.items,
        "screenshots": sorted(p.name for p in OUT_DIR.glob("*.png")),
    }
    (OUT_DIR / "report.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    failed = rep.failed()
    print(f"\n结果：{'全部通过' if rep.ok else f'{len(failed)} 项失败'} · 报告 {OUT_DIR / 'report.json'}", flush=True)
    if failed:
        for item in failed:
            print(f"  - {item['name']}: {item['detail']}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())