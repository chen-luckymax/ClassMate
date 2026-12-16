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

from . import desktop_theme
from .exercises import ExerciseStarter, extract_exercises, question_for_display
from .practice_text import result_view

# tone -> colour, matching the web card's success / error / warning.
_TONE_COLORS = {"success": desktop_theme.TEAL, "error": desktop_theme.BAD, "warning": desktop_theme.WARN}
FAILED_COLOR = desktop_theme.BAD
MUTED_COLOR = desktop_theme.MUTED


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
    view = result_view(result)
    if view["detail"]:
        return f"提交失败：{view['detail']}", FAILED_COLOR
    return str(view["title"]), _TONE_COLORS.get(str(view["tone"]), MUTED_COLOR)


def result_body(result: dict[str, Any]) -> str:
    """Plain-language blocks in reading order: output, error, meaning, how to fix."""
    view = result_view(result)
    if view["detail"]:
        return str(view["detail"])
    parts: list[str] = []
    for block in view["blocks"]:
        parts.append(f"{block['label']}：\n{block['text']}")
    parts.extend(view["notes"])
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
        self.width = desktop_theme.px(self.WIDTH)
        self.height = min(desktop_theme.px(self.HEIGHT), max(desktop_theme.px(480), int(parent.winfo_screenheight()) - desktop_theme.px(70)))

        self.top = tk.Toplevel(parent)
        # Starts with 课伴 so the floating window treats it as its own window
        # and does not re-match the foreground while the learner is typing.
        self.top.title("课伴 · 练习")
        self.top.configure(bg=desktop_theme.PAPER)
        self.top.attributes("-topmost", True)
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        desktop_theme.apply_window_icon(self.top)

        self._build(tk)
        self._place(parent)
        self._show_exercise(self.exercise)

    # -- layout ---------------------------------------------------------

    def _build(self, tk) -> None:
            header = tk.Frame(
                self.top,
                bg=desktop_theme.CARD,
                height=desktop_theme.px(56),
                highlightthickness=1,
                highlightbackground=desktop_theme.LINE,
            )
            header.pack(fill="x")
            header.pack_propagate(False)
            self._icon_photo = desktop_theme.load_icon_photo(header, desktop_theme.px(32))
            if self._icon_photo is not None:
                tk.Label(header, image=self._icon_photo, bg=desktop_theme.CARD).pack(side="left", padx=(desktop_theme.px(14), desktop_theme.px(9)), pady=desktop_theme.px(9))
            else:
                tk.Label(header, text="♛", bg=desktop_theme.CARD, fg=desktop_theme.ACCENT, font=desktop_theme.font(16, "bold")).pack(side="left", padx=(desktop_theme.px(14), desktop_theme.px(9)))
            title = str(self.run.get("title") or self.run.get("run_id") or "")
            tk.Label(
                header,
                text="练一题 · " + desktop_theme.brief(title, 18),
                bg=desktop_theme.CARD,
                fg=desktop_theme.INK,
                font=desktop_theme.font(10, "bold"),
                anchor="w",
                padx=4,
            ).pack(side="left", fill="y")
            close = tk.Label(
                header,
                text="—",
                bg=desktop_theme.CARD,
                fg=desktop_theme.MUTED,
                font=desktop_theme.font(12),
                padx=desktop_theme.px(15),
                cursor="hand2",
            )
            close.pack(side="right", fill="y")
            close.bind("<Button-1>", lambda _event: self.close())

            body = tk.Frame(self.top, bg=desktop_theme.PAPER, padx=desktop_theme.px(15), pady=desktop_theme.px(13))
            body.pack(fill="both", expand=True)

            if len(self.exercises) > 1:
                pick_row = tk.Frame(body, bg=desktop_theme.PAPER)
                pick_row.pack(fill="x", pady=(0, 8))
                tk.Label(
                    pick_row, text="选哪一题", bg=desktop_theme.PAPER, fg=MUTED_COLOR, font=desktop_theme.font(9)
                ).pack(side="left")
                labels = [f"{i + 1}. {ex.label}" for i, ex in enumerate(self.exercises)]
                self.pick_var = tk.StringVar(value=labels[0])
                picker = tk.OptionMenu(pick_row, self.pick_var, *labels, command=self._on_pick)
                picker.configure(
                    relief="flat",
                    bd=0,
                    bg=desktop_theme.CARD,
                    fg=desktop_theme.INK,
                    activebackground=desktop_theme.ACCENT_SOFT,
                    highlightthickness=1,
                    highlightbackground=desktop_theme.LINE,
                    font=desktop_theme.font(9),
                    padx=8,
                )
                picker["menu"].configure(bg=desktop_theme.CARD, fg=desktop_theme.INK, font=desktop_theme.font(9))
                picker.pack(side="left", padx=(8, 0))

            tk.Label(body, text="题面", bg=desktop_theme.PAPER, fg=MUTED_COLOR, font=desktop_theme.font(9, "bold")).pack(anchor="w")
            self.statement = tk.Text(
                body,
                height=4,
                width=1,
                wrap="word",
                relief="flat",
                bd=0,
                bg=desktop_theme.CARD,
                fg=desktop_theme.INK,
                font=desktop_theme.font(9),
                padx=desktop_theme.px(11),
                pady=desktop_theme.px(9),
                state="disabled",
                highlightthickness=1,
                highlightbackground=desktop_theme.LINE,
            )
            self.statement.pack(fill="x", pady=(desktop_theme.px(4), desktop_theme.px(11)))

            tk.Label(
                body, text="你的代码（可直接修改）", bg=desktop_theme.PAPER, fg=MUTED_COLOR, font=desktop_theme.font(9, "bold")
            ).pack(anchor="w")
            code_frame = tk.Frame(
                body,
                bg=desktop_theme.CARD,
                highlightthickness=1,
                highlightbackground=desktop_theme.LINE,
            )
            code_frame.pack(fill="both", expand=True, pady=(desktop_theme.px(4), desktop_theme.px(11)))
            scroll = desktop_theme.scrollbar(code_frame)
            scroll.pack(side="right", fill="y", padx=(0, desktop_theme.px(2)), pady=desktop_theme.px(4))
            self.code_text = tk.Text(
                code_frame,
                height=14,
                width=1,
                wrap="none",
                relief="flat",
                bd=0,
                highlightthickness=0,
                bg=desktop_theme.CARD,
                fg=desktop_theme.INK,
                insertbackground=desktop_theme.INK,
                font=desktop_theme.font(10, mono=True),
                padx=desktop_theme.px(10),
                pady=desktop_theme.px(8),
                undo=True,
                yscrollcommand=scroll.set,
            )
            self.code_text.pack(side="left", fill="both", expand=True)
            scroll.configure(command=self.code_text.yview)

            buttons = tk.Frame(body, bg=desktop_theme.PAPER)
            buttons.pack(fill="x", pady=(0, desktop_theme.px(9)))
            self.submit_btn = desktop_theme.button(
                buttons,
                "提交批改",
                self._on_submit,
                kind="primary",
                size=9,
                bold=True,
                padx=12,
                pady=5,
            )
            self.submit_btn.pack(side="left")
            desktop_theme.button(
                buttons,
                "重置为初始代码",
                self._reset_code,
                kind="secondary",
                size=9,
                padx=10,
                pady=5,
            ).pack(side="left", padx=(desktop_theme.px(8), 0))
            desktop_theme.button(
                buttons,
                "关闭",
                self.close,
                kind="ghost",
                size=9,
                padx=8,
                pady=5,
            ).pack(side="right")

            self.status_var = tk.StringVar(value="改完代码点「提交批改」：本机沙箱真实运行，再对照题面批改。")
            self.status_label = tk.Label(
                body,
                textvariable=self.status_var,
                bg=desktop_theme.PAPER,
                fg=MUTED_COLOR,
                font=desktop_theme.font(9),
                anchor="w",
                justify="left",
                wraplength=desktop_theme.px(560),
            )
            self.status_label.pack(fill="x")

            self.result = tk.Text(
                body,
                height=7,
                width=1,
                wrap="word",
                relief="flat",
                bd=0,
                bg=desktop_theme.CARD,
                fg=desktop_theme.INK,
                font=desktop_theme.font(9),
                padx=desktop_theme.px(10),
                pady=desktop_theme.px(8),
                state="disabled",
                highlightthickness=1,
                highlightbackground=desktop_theme.LINE,
            )
            self.result.pack(fill="both", expand=True, pady=(desktop_theme.px(4), 0))
    def _place(self, parent: Any) -> None:
        try:
            self.top.update_idletasks()
            px = int(parent.winfo_rootx())
            py = int(parent.winfo_rooty())
            x = max(desktop_theme.px(8), px - self.width - desktop_theme.px(16))
            y = max(desktop_theme.px(8), py - desktop_theme.px(80))
            self.top.geometry(f"{self.width}x{self.height}+{x}+{y}")
        except Exception:
            self.top.geometry(f"{self.width}x{self.height}")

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