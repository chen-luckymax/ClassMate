"""Tk layout and interaction helpers for the floating desktop panel.

Kept separate from ``desktop.py`` so the controller stays about state and
answers while this module owns widget construction, the floating mascot ball
and window placement.
"""

from __future__ import annotations

from typing import Any

from . import desktop_mascot, desktop_theme
from .desktop_runs import read_desktop_state, write_desktop_state


class PanelUIMixin:
    """Builds the panel, floating ball and their small Tk event handlers."""

    # -- panel layout ---------------------------------------------------

    def _build(self) -> None:
        """Assemble the panel from regions; pack order is visual order."""
        tk = self.tk
        self.run = getattr(self, "run", None)
        self.snapshot = getattr(self, "snapshot", {})
        self.conversations = getattr(self, "conversations", {})
        self._answer_links = getattr(self, "_answer_links", [])
        self._build_header(tk)
        body = tk.Frame(
            self.root,
            bg=desktop_theme.PAPER,
            padx=desktop_theme.px(15),
            pady=desktop_theme.px(13),
        )
        body.pack(fill="both", expand=True)
        self.body = body
        self._build_context(body)
        self._build_help_button(body)
        self._build_answer(body)
        self._build_quick(body)
        self._build_question(body)
        self._build_actions(body)
        self._build_status(body)
        self._render_conversation()

    def _bind_shortcuts(self) -> None:
        try:
            self.root.bind("<Escape>", lambda _event: self.hide())
        except Exception:
            pass

    def _build_header(self, tk) -> None:
        self.header = tk.Frame(
            self.root,
            bg=desktop_theme.CARD,
            height=desktop_theme.px(62),
            highlightthickness=1,
            highlightbackground=desktop_theme.LINE,
        )
        self.header.pack(fill="x")
        self.header.pack_propagate(False)

        self._icon_photo = None
        self.icon_label = tk.Label(self.header, bg=desktop_theme.CARD)
        self.icon_label.pack(side="left", padx=(desktop_theme.px(13), desktop_theme.px(8)), pady=desktop_theme.px(6))
        try:
            self.header_mascot = desktop_mascot.MascotAnimator(
                self.header,
                size=desktop_theme.px(44),
                background=desktop_theme.CARD,
                label=self.icon_label,
                interval_ms=150,
            )
            self.header_mascot.start()
        except Exception:
            self.header_mascot = None
            photo = desktop_theme.load_icon_photo(self.header, desktop_theme.px(38))
            if photo is not None:
                self.icon_label.configure(image=photo)
                self._icon_photo = photo
            else:
                self.icon_label.configure(
                    text="♛",
                    fg=desktop_theme.ACCENT,
                    font=desktop_theme.font(20, "bold"),
                )

        title_box = tk.Frame(self.header, bg=desktop_theme.CARD)
        title_box.pack(side="left", fill="y", pady=desktop_theme.px(9))
        title_row = tk.Frame(title_box, bg=desktop_theme.CARD)
        title_row.pack(anchor="w")
        self.title = tk.Label(
            title_row,
            text="课伴",
            bg=desktop_theme.CARD,
            fg=desktop_theme.INK,
            font=desktop_theme.font(13, "bold", serif=True),
        )
        self.title.pack(side="left")
        self.dot = tk.Label(
            title_row,
            text="●",
            bg=desktop_theme.CARD,
            fg=desktop_theme.WARN,
            font=desktop_theme.font(8),
        )
        self.dot.pack(side="left", padx=(desktop_theme.px(7), 0))
        self.subtitle = tk.Label(
            title_box,
            text="陪你一起上课 · 不懂就问",
            bg=desktop_theme.CARD,
            fg=desktop_theme.MUTED,
            font=desktop_theme.font(8),
        )
        self.subtitle.pack(anchor="w")

        self.close = tk.Label(
            self.header,
            text="—",
            bg=desktop_theme.CARD,
            fg=desktop_theme.MUTED,
            font=desktop_theme.font(12),
            padx=desktop_theme.px(16),
            cursor="hand2",
        )
        self.close.pack(side="right", fill="y")
        self.close.bind("<Button-1>", lambda _event: self.hide())
        for widget in (self.header, self.icon_label, title_box, title_row, self.title, self.subtitle):
            widget.bind("<ButtonPress-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)

    def _build_context(self, body) -> None:
        tk = self.tk
        self.context_card = desktop_theme.card(body, padx=13, pady=11)
        self.context_card.pack(fill="x", pady=(0, desktop_theme.px(9)))

        top = tk.Frame(self.context_card, bg=desktop_theme.CARD)
        top.pack(fill="x")
        self.target_var = tk.StringVar(value="正在识别当前窗口…")
        self.meta_var = tk.StringVar(value="")
        self.time_var = tk.StringVar(value="00:00")

        tk.Label(
            top,
            text="正在陪你上",
            bg=desktop_theme.CARD,
            fg=desktop_theme.ACCENT,
            font=desktop_theme.font(8, "bold"),
        ).pack(side="left")
        self.open_btn = desktop_theme.button(
            top,
            "打开网页",
            self._on_open,
            kind="ghost",
            size=8,
            padx=6,
            pady=1,
        )
        self.open_btn.pack(side="right")
        self.switch_btn = desktop_theme.button(
            top,
            "换课 ▾",
            self._show_run_menu,
            kind="ghost",
            size=8,
            padx=5,
            pady=1,
        )
        self.switch_btn.pack(side="right", padx=(0, desktop_theme.px(2)))

        self.target = tk.Label(
            self.context_card,
            textvariable=self.target_var,
            bg=desktop_theme.CARD,
            fg=desktop_theme.INK,
            font=desktop_theme.font(10, "bold"),
            anchor="w",
            justify="left",
            wraplength=desktop_theme.px(440),
        )
        self.target.pack(fill="x", pady=(desktop_theme.px(4), desktop_theme.px(1)))
        self.meta = tk.Label(
            self.context_card,
            textvariable=self.meta_var,
            bg=desktop_theme.CARD,
            fg=desktop_theme.MUTED,
            font=desktop_theme.font(8),
            anchor="w",
            justify="left",
            wraplength=desktop_theme.px(440),
        )
        self.meta.pack(fill="x")

        time_row = tk.Frame(self.context_card, bg=desktop_theme.CARD)
        time_row.pack(fill="x", pady=(desktop_theme.px(8), 0))
        tk.Label(
            time_row,
            text="定位",
            bg=desktop_theme.CARD,
            fg=desktop_theme.MUTED,
            font=desktop_theme.font(8),
        ).pack(side="left")
        self._time_field, self.time_entry = desktop_theme.field(
            time_row,
            self.time_var,
            width=8,
            font_size=9,
            mono=True,
        )
        self._time_field.pack(side="left", padx=(desktop_theme.px(7), desktop_theme.px(6)), ipady=desktop_theme.px(2))
        self.time_entry.bind("<KeyRelease>", self._mark_time_edit)
        self.time_entry.bind("<Button-1>", self._mark_time_edit)
        self.time_entry.bind("<Return>", lambda _event: self._apply_time())
        self.jump_btn = desktop_theme.button(
            time_row,
            "跳到这一秒",
            self._apply_time,
            kind="ghost",
            size=8,
            padx=6,
            pady=1,
        )
        self.jump_btn.pack(side="left")

    def _build_help_button(self, body) -> None:
        self.help_btn = desktop_theme.button(
            body,
            "这一段没懂 · 用大白话讲",
            self._on_help,
            kind="primary",
            size=10,
            bold=True,
            pady=8,
        )
        self.help_btn.pack(fill="x", pady=(0, desktop_theme.px(9)))

    def _build_answer(self, body) -> None:
        tk = self.tk
        wrapper = tk.Frame(
            body,
            bg=desktop_theme.CARD,
            highlightthickness=1,
            highlightbackground=desktop_theme.LINE,
            highlightcolor=desktop_theme.LINE,
        )
        wrapper.pack(fill="both", expand=True, pady=(0, desktop_theme.px(9)))
        self._answer_scroll = desktop_theme.scrollbar(wrapper)
        self._answer_scroll.pack(side="right", fill="y", padx=(0, desktop_theme.px(2)), pady=desktop_theme.px(4))
        self.answer = tk.Text(
            wrapper,
            width=1,
            height=10,
            wrap="word",
            relief="flat",
            bd=0,
            highlightthickness=0,
            bg=desktop_theme.CARD,
            fg=desktop_theme.INK,
            font=desktop_theme.font(9),
            padx=desktop_theme.px(12),
            pady=desktop_theme.px(10),
            spacing1=desktop_theme.px(2),
            spacing3=desktop_theme.px(3),
            state="disabled",
            cursor="arrow",
            yscrollcommand=self._answer_scroll.set,
        )
        self._answer_scroll.configure(command=self.answer.yview)
        self.answer.pack(side="left", fill="both", expand=True)
        self.answer.bind("<MouseWheel>", self._scroll_answer)
        self.answer.tag_configure("sys", foreground=desktop_theme.MUTED, font=desktop_theme.font(9), spacing1=desktop_theme.px(4), spacing3=desktop_theme.px(7))
        self.answer.tag_configure("user_label", foreground=desktop_theme.ACCENT, font=desktop_theme.font(8, "bold"), spacing1=desktop_theme.px(9))
        self.answer.tag_configure("assistant_label", foreground=desktop_theme.TEAL, font=desktop_theme.font(8, "bold"), spacing1=desktop_theme.px(11))
        self.answer.tag_configure("body", foreground=desktop_theme.INK, font=desktop_theme.font(10), spacing1=desktop_theme.px(2), spacing3=desktop_theme.px(5))
        self.answer.tag_configure("error", foreground=desktop_theme.BAD, font=desktop_theme.font(9), spacing1=desktop_theme.px(2), spacing3=desktop_theme.px(4))
        self.answer.tag_configure("ts", foreground=desktop_theme.ACCENT, font=desktop_theme.font(9, "bold"), underline=True)

    def _build_quick(self, body) -> None:
        tk = self.tk
        quick = tk.Frame(body, bg=desktop_theme.PAPER)
        quick.pack(fill="x", pady=(0, desktop_theme.px(7)))
        self.quick_btns: list[Any] = []
        presets = (
            ("说人话", "这里讲得太绕了，请用大白话再讲一遍，并配一个生活化的例子。"),
            ("举个例子", "请给一个最小、能照着敲的例子，帮我理解当前这一段。"),
            ("为什么？", "当前这一段为什么要这样做？不这样做会怎样？"),
            ("有什么坑？", "当前这一段里新手最容易踩什么坑？怎么避开？"),
        )
        for index, (label, preset) in enumerate(presets):
            quick.columnconfigure(index, weight=1, uniform="quick")
            btn = desktop_theme.button(
                quick,
                label,
                lambda value=preset: self._ask(value),
                kind="soft",
                size=8,
                padx=4,
                pady=3,
            )
            btn.grid(row=0, column=index, sticky="ew", padx=(0 if index == 0 else desktop_theme.px(4), 0))
            self.quick_btns.append(btn)

    def _build_question(self, body) -> None:
        tk = self.tk
        row = tk.Frame(body, bg=desktop_theme.PAPER)
        row.pack(fill="x", pady=(0, desktop_theme.px(7)))
        self.question_var = tk.StringVar()
        self._question_field, self.question = desktop_theme.field(
            row,
            self.question_var,
            width=1,
            font_size=9,
        )
        self._question_field.pack(side="left", fill="x", expand=True, ipady=desktop_theme.px(5))
        self._question_placeholder = "这一段哪里没懂？直接问…"
        self.question.insert(0, self._question_placeholder)
        self.question.configure(fg="#8a938d")
        self._question_has_placeholder = True
        self.question.bind("<FocusIn>", self._clear_placeholder)
        self.question.bind("<FocusOut>", self._restore_placeholder)
        self.question.bind("<Return>", lambda _event: self._on_send())

        self.send_btn = desktop_theme.button(
            row,
            "发送",
            self._on_send,
            kind="primary",
            size=9,
            bold=True,
            padx=9,
            pady=5,
        )
        self.send_btn.pack(side="left", padx=(desktop_theme.px(7), 0))
        self.voice_btn = desktop_theme.button(
            row,
            "语音",
            self._on_voice,
            kind="secondary",
            size=9,
            padx=8,
            pady=5,
        )
        self.voice_btn.pack(side="left", padx=(desktop_theme.px(7), 0))

    def _build_actions(self, body) -> None:
        actions = self.tk.Frame(body, bg=desktop_theme.PAPER)
        actions.pack(fill="x")
        self.practice_btn = desktop_theme.button(
            actions,
            "练一题",
            self._on_practice,
            kind="secondary",
            size=9,
            padx=9,
            pady=4,
        )
        self.practice_btn.pack(side="left")
        self.build_btn = desktop_theme.button(
            actions,
            "为这个视频建笔记",
            self._on_build,
            kind="teal",
            size=9,
            bold=True,
            padx=9,
            pady=4,
        )
        self.build_btn.pack_forget()

    def _build_status(self, body) -> None:
        self.status_var = self.tk.StringVar(value="按 Ctrl+Alt+C 呼出 / 收起")
        self.status_label = self.tk.Label(
            body,
            textvariable=self.status_var,
            bg=desktop_theme.PAPER,
            fg=desktop_theme.MUTED,
            font=desktop_theme.font(8),
            anchor="w",
            justify="left",
            wraplength=desktop_theme.px(455),
        )
        self.status_label.pack(fill="x", pady=(desktop_theme.px(7), 0))

    # -- floating ball --------------------------------------------------

    def _build_orb(self) -> None:
        tk = self.tk
        orb = tk.Toplevel(self.root)
        orb.overrideredirect(True)
        orb.attributes("-topmost", True)
        orb.configure(bg=self.TRANSPARENT_KEY)
        try:
            orb.attributes("-transparentcolor", self.TRANSPARENT_KEY)
        except Exception:
            pass
        orb.title("课伴")
        desktop_theme.apply_window_icon(orb)
        self.orb = orb

        size = desktop_theme.px(self.ORB_SIZE)
        canvas = tk.Canvas(
            orb,
            width=size,
            height=size,
            bg=self.TRANSPARENT_KEY,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        canvas.pack(fill="both", expand=True)
        self.orb_canvas = canvas
        self._orb_icon_photo = None
        try:
            self.orb_mascot = desktop_mascot.MascotAnimator(
                orb,
                size=size,
                background=self.TRANSPARENT_KEY,
                canvas=canvas,
                x=size // 2,
                y=size // 2,
                interval_ms=140,
            )
            self.orb_mascot.start()
        except Exception:
            self.orb_mascot = None
            photo = desktop_theme.load_icon_photo(orb, size)
            if photo is not None:
                self._orb_icon_photo = photo
                canvas.create_image(size // 2, size // 2, image=photo)
            else:
                canvas.create_oval(5, 5, size - 5, size - 5, fill=desktop_theme.INK, outline=desktop_theme.ACCENT, width=2)
                canvas.create_polygon(
                    size * 0.28, size * 0.36, size * 0.42, size * 0.56, size * 0.5, size * 0.28,
                    size * 0.58, size * 0.56, size * 0.72, size * 0.36, size * 0.66, size * 0.68,
                    size * 0.34, size * 0.68, fill="#ffffff", outline="",
                )
        self._orb_status_item = None

        screen_w = orb.winfo_screenwidth()
        screen_h = orb.winfo_screenheight()
        x = max(8, screen_w - size - 26)
        y = max(8, int(screen_h * 0.55))
        saved = read_desktop_state(self.settings).get("orb_pos") or {}
        if isinstance(saved, dict):
            try:
                sx, sy = int(saved.get("x")), int(saved.get("y"))
                if 0 <= sx <= screen_w - size and 0 <= sy <= screen_h - size:
                    x, y = sx, sy
            except (TypeError, ValueError):
                pass
        orb.geometry(f"{size}x{size}+{x}+{y}")
        self._orb_visible = True

        # Tk fires a binding on the Toplevel *and* the child Canvas for one
        # click. Binding both made the first handler open the panel and the
        # second immediately close it again. Bind the canvas only.
        canvas.bind("<ButtonPress-1>", self._orb_press)
        canvas.bind("<B1-Motion>", self._orb_motion)
        canvas.bind("<ButtonRelease-1>", self._orb_release)
        canvas.bind("<Button-3>", self._orb_menu)
        canvas.bind("<Enter>", self._on_orb_enter)
        canvas.bind("<Leave>", self._on_orb_leave)

    def _orb_press(self, event) -> None:
        self._orb_dragged = False
        self._orb_origin = (event.x_root, event.y_root, self.orb.winfo_x(), self.orb.winfo_y())
        self._hide_orb_tip()

    def _orb_motion(self, event) -> None:
        if not self.orb:
            return
        start_x, start_y, win_x, win_y = self._orb_origin
        dx, dy = event.x_root - start_x, event.y_root - start_y
        if abs(dx) + abs(dy) > 5:
            self._orb_dragged = True
        if self._orb_dragged:
            self.orb.geometry(f"+{win_x + dx}+{win_y + dy}")

    def _orb_release(self, _event) -> None:
        if self._orb_dragged:
            # Persist the position alongside the helper state.
            state = read_desktop_state(self.settings)
            state["orb_pos"] = {"x": self.orb.winfo_x(), "y": self.orb.winfo_y()}
            write_desktop_state(self.settings, state)
            if self._panel_is_visible():
                self._place_window()
            return
        if self._panel_is_visible():
            self.hide()
        else:
            if self.orb_mascot is not None:
                self.orb_mascot.set_state("happy", hold_ms=500)
            self.show_panel()

    def _orb_menu(self, event) -> None:
        if not self.orb:
            return
        menu = self.tk.Menu(self.orb, tearoff=0)
        menu.add_command(label="打开课伴", command=self.show_panel)
        menu.add_command(label="打开课伴网页", command=self._open_site)
        menu.add_separator()
        menu.add_command(label="退出课伴", command=self.quit_app)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _open_site(self) -> None:
        if self.run:
            webbrowser.open(f"http://127.0.0.1:8501/?run={self.run['run_id']}&t={int(self.t)}")
        else:
            webbrowser.open("http://127.0.0.1:8501/")

    def _on_orb_enter(self, _event=None) -> None:
        self._show_orb_tip()
        if self.orb_mascot is not None and not self._panel_is_visible() and not self._answer_busy and not getattr(self, "recorder", None):
            self.orb_mascot.set_state("hover")

    def _on_orb_leave(self, _event=None) -> None:
        self._hide_orb_tip()
        if self.orb_mascot is not None and not self._panel_is_visible() and not self._answer_busy and not getattr(self, "recorder", None):
            self.orb_mascot.set_state("idle")

    def _show_orb_tip(self, _event=None) -> None:
        if not self.orb or self._orb_tip is not None or self._panel_is_visible():
            return
        try:
            tip = self.tk.Toplevel(self.orb)
            tip.overrideredirect(True)
            tip.attributes("-topmost", True)
            tip.title("课伴提示")
            tip.configure(bg=desktop_theme.INK)
            label = self.tk.Label(
                tip,
                text="课伴大肥鱼 · 点我陪你上课",
                bg=desktop_theme.INK,
                fg=desktop_theme.CARD,
                font=desktop_theme.font(8),
                padx=desktop_theme.px(9),
                pady=desktop_theme.px(5),
            )
            label.pack()
            self.orb.update_idletasks()
            tip.update_idletasks()
            x = self.orb.winfo_x() - int(tip.winfo_reqwidth()) - desktop_theme.px(8)
            y = self.orb.winfo_y() + desktop_theme.px(22)
            if x < desktop_theme.px(4):
                x = self.orb.winfo_x() + desktop_theme.px(self.ORB_SIZE) + desktop_theme.px(4)
            tip.geometry(f"+{max(4, x)}+{max(4, y)}")
            self._orb_tip = tip
        except Exception:
            self._orb_tip = None

    def _hide_orb_tip(self, _event=None) -> None:
        if self._orb_tip is not None:
            try:
                self._orb_tip.destroy()
            except Exception:
                pass
            self._orb_tip = None

    def _set_orb_status(self, color: str) -> None:
        if self.orb_canvas is None or self._orb_status_item is None:
            return
        try:
            self.orb_canvas.itemconfigure(self._orb_status_item, fill=color)
        except Exception:
            pass

    def _set_mascot_state(self, state: str, *, hold_ms: int | None = None) -> None:
        for name in ("header_mascot", "orb_mascot"):
            animator = getattr(self, name, None)
            if animator is not None:
                try:
                    animator.set_state(state, hold_ms=hold_ms)
                except Exception:
                    pass

    def _scroll_answer(self, event) -> str:
        try:
            delta = -1 if int(getattr(event, "delta", 0)) > 0 else 1
            self.answer.yview_scroll(delta * 3, "units")
        except Exception:
            pass
        return "break"

    # -- window placement / dragging ------------------------------------

    def _place_window(self) -> None:
        try:
            self.root.update_idletasks()
            width, height = self.panel_width, self.panel_height
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            if self.orb is not None and self.orb.winfo_exists():
                ox, oy = self.orb.winfo_x(), self.orb.winfo_y()
                x = ox - width - desktop_theme.px(14)
                y = oy - desktop_theme.px(180)
            else:
                x = screen_w - width - desktop_theme.px(24)
                y = screen_h - height - desktop_theme.px(110)
            margin_x = desktop_theme.px(8)
            margin_y = desktop_theme.px(8)
            x = max(margin_x, min(x, max(margin_x, screen_w - width - margin_x)))
            y = max(margin_y, min(y, max(margin_y, screen_h - height - desktop_theme.px(56))))
            self.root.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            pass

    def _drag_start(self, event) -> None:
        self._drag_origin = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _drag_move(self, event) -> None:
        x = event.x_root - self._drag_origin[0]
        y = event.y_root - self._drag_origin[1]
        self.root.geometry(f"+{x}+{y}")

    # -- placeholder ----------------------------------------------------

    def _clear_placeholder(self, _event=None) -> None:
        if getattr(self, "_question_has_placeholder", False) or self.question.get() == self._question_placeholder:
            self.question.delete(0, "end")
            self.question.configure(fg=desktop_theme.INK)
            self._question_has_placeholder = False

    def _restore_placeholder(self, _event=None) -> None:
        if not self.question.get().strip():
            self.question.insert(0, self._question_placeholder)
            self.question.configure(fg="#8a938d")
            self._question_has_placeholder = True

    def _clear_question(self) -> None:
        self.question.delete(0, "end")
        self.question.configure(fg="#8a938d")
        self._question_has_placeholder = True
        self.question.insert(0, self._question_placeholder)

    def question_text(self) -> str:
        text = self.question.get().strip()
        if getattr(self, "_question_has_placeholder", False) or text == self._question_placeholder:
            return ""
        return text
