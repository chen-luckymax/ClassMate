"""Practice window for the desktop assistant.

The floating window exists so the learner does not have to alt-tab out of the
video. Submitting an answer is the same kind of errand: pick the exercise
extracted from the attached note, edit the starter code, submit, and read the
real run result — without opening the browser UI.

The Tk-free half (loading exercises, calling the service, describing a result)
is kept separate so it can be tested without a display; only
:class:`PracticeWindow` touches Tkinter.
"""

from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Any, Callable

from .exercises import ExerciseStarter, extract_exercises, question_for_display
from .utils import truncate_text

# verdict -> (headline, colour). Same wording as the web card.
VERDICTS: dict[str, tuple[str, str]] = {
    "correct": ("判定：正确", "#116b63"),
    "incorrect": ("判定：还不对", "#9b2c1d"),
    "blocked": ("代码没有进入运行（沙箱拦截或环境缺工具链）", "#9a5b16"),
    "uncertain": ("暂时无法自动判定对错", "#9a5b16"),
}
FAILED_COLOR = "#9b2c1d"
MUTED_COLOR = "#6d7771"


def load_run_exercises(work_dir: str | Path) -> list[ExerciseStarter]:
    """Exercises in a run's note; empty when the note is missing or has none."""
    try:
        markdown = (Path(work_dir) / "note.md").read_text(encoding="utf-8")
    except OSError:
        return []
    return extract_exercises(markdown)


def submit_exercise(settings: Any, *, run_id: str, exercise: ExerciseStarter, code: str) -> dict[str, Any]:
    """One submission through the same service the HTTP API and the web UI use."""
    from .service import TaskService

    return TaskService(settings).submit_exercise(
        {
            "code": code,
            "question": exercise.question,
            "language": exercise.language,
            "run_id": run_id,
        }
    )


def describe_result(result: dict[str, Any]) -> tuple[str, str]:
    """(headline, colour) for the status line above the result box."""
    if not result.get("ok", True):
        return f"提交失败：{result.get('error') or '未知错误'}", FAILED_COLOR
    verdict = str(result.get("verdict") or "uncertain")
    return VERDICTS.get(verdict, VERDICTS["uncertain"])


def result_body(result: dict[str, Any]) -> str:
    """Feedback, real output, errors and warnings as plain text."""
    if not result.get("ok", True):
        return str(result.get("error") or "提交失败")
    parts: list[str] = []
    feedback = str(result.get("feedback") or "").strip()
    if feedback:
        parts.append(feedback)
    stdout = str(result.get("stdout") or "").strip()
    if stdout:
        parts.append("标准输出：\n" + stdout[:4000])
    stderr = str(result.get("stderr") or "").strip()
    if stderr and result.get("correct") is not True:
        parts.append("错误输出：\n" + stderr[:4000])
    if result.get("pitfall_recorded"):
        parts.append("已把这次的稳定报错记入错题本，后续生成会参考。")
    warnings = [str(w) for w in (result.get("warnings") or [])]
    if warnings:
        parts.append("部分环节降级：" + "、".join(warnings))
    return "\n\n".join(parts) or "（没有额外说明）"


class PracticeWindow:
    """Toplevel with the statement, an editable code box and the real result."""

    WIDTH = 620
    HEIGHT = 680

    def __init__(
        self,
        parent: Any,
        *,
        settings: Any,
        run: dict[str, Any],
        exercises: list[ExerciseStarter],
        submit: Callable[..., dict[str, Any]] | None = None,
        on_done: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        import tkinter as tk

        if not exercises:
            raise ValueError("没有可提交的练习")
        self.tk = tk
        self.settings = settings
        self.run = run
        self.exercises = list(exercises)
        self.exercise = self.exercises[0]
        self._submit = submit or submit_exercise
        self.on_done = on_done
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._polling = False

        self.top = tk.Toplevel(parent)
        # Starts with 课伴 so the floating window treats it as its own window
        # and does not re-match the foreground while the learner is typing.
        self.top.title("课伴 · 练习")
        self.top.configure(bg="#f6f2e9")
        self.top.attributes("-topmost", True)
        self.top.protocol("WM_DELETE_WINDOW", self.close)

        self._build(tk)
        self._place(parent)
        self._show_exercise(self.exercise)

    # -- layout ---------------------------------------------------------

    def _build(self, tk) -> None:
        header = tk.Frame(self.top, bg="#18201e", height=36)
        header.pack(fill="x")
        header.pack_propagate(False)
        title = str(self.run.get("title") or self.run.get("run_id") or "")
        tk.Label(
            header,
            text="练习 · " + truncate_text(title, 26),
            bg="#18201e",
            fg="#fffdf7",
            font=("Microsoft YaHei UI", 10, "bold"),
            anchor="w",
            padx=12,
        ).pack(side="left", fill="y")

        body = tk.Frame(self.top, bg="#f6f2e9", padx=12, pady=10)
        body.pack(fill="both", expand=True)

        if len(self.exercises) > 1:
            pick_row = tk.Frame(body, bg="#f6f2e9")
            pick_row.pack(fill="x", pady=(0, 6))
            tk.Label(
                pick_row, text="选哪一题", bg="#f6f2e9", fg=MUTED_COLOR, font=("Microsoft YaHei UI", 9)
            ).pack(side="left")
            labels = [f"{i + 1}. {ex.label}" for i, ex in enumerate(self.exercises)]
            self.pick_var = tk.StringVar(value=labels[0])
            tk.OptionMenu(pick_row, self.pick_var, *labels, command=self._on_pick).pack(side="left", padx=(6, 0))

        tk.Label(body, text="题面", bg="#f6f2e9", fg=MUTED_COLOR, font=("Microsoft YaHei UI", 9)).pack(anchor="w")
        self.statement = tk.Text(
            body,
            height=5,
            width=1,
            wrap="word",
            relief="flat",
            bg="#fffdf7",
            fg="#18201e",
            font=("Microsoft YaHei UI", 9),
            padx=8,
            pady=6,
            state="disabled",
        )
        self.statement.pack(fill="x", pady=(2, 8))

        tk.Label(
            body, text="你的代码（可直接修改）", bg="#f6f2e9", fg=MUTED_COLOR, font=("Microsoft YaHei UI", 9)
        ).pack(anchor="w")
        code_frame = tk.Frame(body, bg="#fffdf7")
        code_frame.pack(fill="both", expand=True, pady=(2, 8))
        scroll = tk.Scrollbar(code_frame)
        scroll.pack(side="right", fill="y")
        self.code_text = tk.Text(
            code_frame,
            height=14,
            width=1,
            wrap="none",
            relief="flat",
            bg="#fffdf7",
            fg="#18201e",
            insertbackground="#18201e",
            font=("Consolas", 10),
            padx=8,
            pady=6,
            undo=True,
            yscrollcommand=scroll.set,
        )
        self.code_text.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.code_text.yview)

        buttons = tk.Frame(body, bg="#f6f2e9")
        buttons.pack(fill="x", pady=(0, 6))
        self.submit_btn = tk.Button(
            buttons,
            text="提交批改",
            command=self._on_submit,
            relief="flat",
            bg="#c74b2d",
            fg="#fffdf7",
            activebackground="#a83b22",
            activeforeground="#fffdf7",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.submit_btn.pack(side="left")
        tk.Button(
            buttons,
            text="重置为初始代码",
            command=self._reset_code,
            relief="flat",
            bg="#e8e1d3",
            fg="#18201e",
            font=("Microsoft YaHei UI", 9),
            padx=8,
            pady=4,
            cursor="hand2",
        ).pack(side="left", padx=(6, 0))
        tk.Button(
            buttons,
            text="关闭",
            command=self.close,
            relief="flat",
            bg="#e8e1d3",
            fg="#18201e",
            font=("Microsoft YaHei UI", 9),
            padx=8,
            pady=4,
            cursor="hand2",
        ).pack(side="right")

        self.status_var = tk.StringVar(value="改完代码点「提交批改」：本机沙箱真实运行，再对照题面批改。")
        self.status_label = tk.Label(
            body,
            textvariable=self.status_var,
            bg="#f6f2e9",
            fg=MUTED_COLOR,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            justify="left",
            wraplength=580,
        )
        self.status_label.pack(fill="x")

        self.result = tk.Text(
            body,
            height=7,
            width=1,
            wrap="word",
            relief="flat",
            bg="#fffdf7",
            fg="#18201e",
            font=("Microsoft YaHei UI", 9),
            padx=8,
            pady=6,
            state="disabled",
        )
        self.result.pack(fill="both", expand=True, pady=(4, 0))

    def _place(self, parent: Any) -> None:
        try:
            self.top.update_idletasks()
            px = int(parent.winfo_rootx())
            py = int(parent.winfo_rooty())
            x = max(8, px - self.WIDTH - 16)
            y = max(8, py - 80)
            self.top.geometry(f"{self.WIDTH}x{self.HEIGHT}+{x}+{y}")
        except Exception:
            self.top.geometry(f"{self.WIDTH}x{self.HEIGHT}")

    # -- content --------------------------------------------------------

    def _show_exercise(self, exercise: ExerciseStarter) -> None:
        self._set_statement(question_for_display(exercise.question) or exercise.label)
        self._set_code(exercise.code)
        self._set_result("")

    def _set_statement(self, text: str) -> None:
        self.statement.configure(state="normal")
        self.statement.delete("1.0", "end")
        self.statement.insert("1.0", text)
        self.statement.configure(state="disabled")

    def _set_code(self, code: str) -> None:
        self.code_text.delete("1.0", "end")
        self.code_text.insert("1.0", code)

    def _set_result(self, text: str) -> None:
        self.result.configure(state="normal")
        self.result.delete("1.0", "end")
        self.result.insert("1.0", text)
        self.result.configure(state="disabled")

    def _on_pick(self, label: str) -> None:
        try:
            index = int(str(label).split(".", 1)[0]) - 1
        except ValueError:
            return
        if not 0 <= index < len(self.exercises):
            return
        self.exercise = self.exercises[index]
        self._show_exercise(self.exercise)
        self.status_label.configure(fg=MUTED_COLOR)
        self.status_var.set("已换题。改完代码点「提交批改」。")

    def _reset_code(self) -> None:
        self._set_code(self.exercise.code)
        self.status_var.set("已恢复成初始代码。")

    # -- submission -----------------------------------------------------

    def _on_submit(self) -> None:
        if not self.alive():
            return
        code = self.code_text.get("1.0", "end-1c")
        if not code.strip():
            self.status_var.set("代码是空的，先写点东西再提交。")
            return
        exercise = self.exercise
        self.submit_btn.configure(state="disabled", text="运行并批改…")
        self.status_label.configure(fg=MUTED_COLOR)
        self.status_var.set("正在本机沙箱真实运行，并对照题面批改…")
        self._set_result("")
        threading.Thread(target=self._submit_worker, args=(exercise, code), daemon=True).start()
        self._start_poll()

    def _submit_worker(self, exercise: ExerciseStarter, code: str) -> None:
        try:
            result = self._submit(
                settings=self.settings,
                run_id=str(self.run.get("run_id") or ""),
                exercise=exercise,
                code=code,
            )
        except Exception as exc:  # a crash in grading must not kill the window
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self._queue.put(result)

    def _start_poll(self) -> None:
        if not self._polling:
            self._polling = True
            self.top.after(120, self._poll)

    def _poll(self) -> None:
        if not self.alive():
            self._polling = False
            return
        try:
            result = self._queue.get_nowait()
        except queue.Empty:
            self.top.after(120, self._poll)
            return
        self._polling = False
        self._show_result(result)

    def _show_result(self, result: dict[str, Any]) -> None:
        if not self.alive():
            return
        headline, color = describe_result(result)
        self.status_var.set(headline)
        self.status_label.configure(fg=color)
        self.submit_btn.configure(state="normal", text="提交批改")
        self._set_result(result_body(result))
        if self.on_done is not None:
            try:
                self.on_done(result)
            except Exception:
                pass

    # -- lifecycle ------------------------------------------------------

    def alive(self) -> bool:
        try:
            return bool(self.top.winfo_exists())
        except Exception:
            return False

    def focus(self) -> None:
        if not self.alive():
            return
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_set()
        except Exception:
            pass

    def close(self) -> None:
        try:
            if self.alive():
                self.top.destroy()
        except Exception:
            pass