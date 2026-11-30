"""Minimal Tkinter desktop dashboard (stdlib GUI => low overhead on Windows).

Polls the runtime every ``refresh_ms``; all text comes from ``build_view`` so the
same strings are covered by unit tests.  The preview is downscaled to keep the UI
cheap (a full-res 60 Hz preview would compete with the game for CPU).
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

import cv2

from gtao_agent.dashboard.viewmodel import Badge, build_view
from gtao_agent.i18n import Translator
from gtao_agent.runtime import AgentRuntime
from gtao_agent.safety.governor import PAUSE_USER


class Dashboard:
    def __init__(
        self, rt: AgentRuntime, tr: Translator, refresh_ms: int = 250, preview_width: int = 640
    ) -> None:
        self.rt, self.tr = rt, tr
        self.refresh_ms = refresh_ms
        self.preview_width = preview_width
        self.root = tk.Tk()
        self.root.geometry("1280x760")
        self.overlay = tk.BooleanVar(value=True)
        self._photo: Any = None
        self._build()

    def _build(self) -> None:
        r = self.root
        bar = tk.Frame(r, bg="#212121")
        bar.pack(side=tk.TOP, fill=tk.X)
        self.badges: dict[str, tk.Label] = {}
        for key in ("session", "org", "network", "focus", "safety"):
            lbl = tk.Label(bar, fg="white", padx=10, pady=4, font=("Segoe UI", 10, "bold"))
            lbl.pack(side=tk.LEFT, padx=2, pady=2)
            self.badges[key] = lbl

        body = tk.Frame(r)
        body.pack(fill=tk.BOTH, expand=True)
        left = tk.Frame(body)
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=6, pady=6)
        self.preview_label = ttk.Label(left, font=("Segoe UI", 10, "bold"))
        self.preview_label.pack(anchor="w")
        self.canvas = tk.Label(left, bg="black")
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.overlay_cb = ttk.Checkbutton(left, variable=self.overlay)
        self.overlay_cb.pack(anchor="w")
        self.perf = ttk.Label(left, font=("Consolas", 9))
        self.perf.pack(anchor="w")

        right = tk.Frame(body, width=520)
        right.pack(side=tk.RIGHT, fill=tk.BOTH, padx=6, pady=6)
        self.player = ttk.Label(right, font=("Consolas", 10), justify=tk.LEFT)
        self.player.pack(anchor="w", fill=tk.X)
        self.cool_title = ttk.Label(right, font=("Segoe UI", 10, "bold"))
        self.cool_title.pack(anchor="w", pady=(8, 0))
        self.cooldowns = ttk.Label(right, font=("Consolas", 10), justify=tk.LEFT)
        self.cooldowns.pack(anchor="w")
        self.agent_title = ttk.Label(right, font=("Segoe UI", 10, "bold"))
        self.agent_title.pack(anchor="w", pady=(8, 0))
        self.controller = ttk.Label(right, font=("Consolas", 10))
        self.controller.pack(anchor="w")
        self.events = tk.Text(right, height=12, width=70, font=("Consolas", 9))
        self.events.pack(fill=tk.X)
        self.mcp_title = ttk.Label(right, font=("Segoe UI", 10, "bold"))
        self.mcp_title.pack(anchor="w", pady=(8, 0))
        self.tools = tk.Text(right, height=8, width=70, font=("Consolas", 9))
        self.tools.pack(fill=tk.X)

        ctl = tk.Frame(r)
        ctl.pack(side=tk.BOTTOM, fill=tk.X, padx=6, pady=6)
        self.btn_estop = tk.Button(
            ctl,
            bg="#c62828",
            fg="white",
            font=("Segoe UI", 14, "bold"),
            command=lambda: self.rt.emergency_stop("dashboard button"),
        )
        self.btn_estop.pack(side=tk.LEFT, padx=4)
        self.btn_reset = ttk.Button(ctl, command=self.rt.governor.reset_estop)
        self.btn_reset.pack(side=tk.LEFT, padx=4)
        self.btn_pause = ttk.Button(ctl, command=lambda: self.rt.governor.pause(PAUSE_USER))
        self.btn_pause.pack(side=tk.LEFT, padx=4)
        self.btn_resume = ttk.Button(ctl, command=lambda: self.rt.governor.resume(None))
        self.btn_resume.pack(side=tk.LEFT, padx=4)
        self.btn_lang = ttk.Button(ctl, command=self.toggle_language)
        self.btn_lang.pack(side=tk.RIGHT, padx=4)
        self.hint = ttk.Label(ctl)
        self.hint.pack(side=tk.RIGHT, padx=12)

    def toggle_language(self) -> None:
        self.tr.set_locale("zh-TW" if self.tr.locale == "en-US" else "en-US")
        self.refresh()

    @staticmethod
    def _apply(lbl: tk.Label, b: Badge) -> None:
        lbl.configure(text=b.text, bg=b.color)

    def refresh(self) -> None:
        v = build_view(self.rt, self.tr)
        self.root.title(v.title)
        for key in self.badges:
            self._apply(self.badges[key], getattr(v, key))
        self.player.configure(text="\n".join(f"{k}\t{val}" for k, val in v.player_lines))
        self.cool_title.configure(text=v.buttons["cooldowns"])
        self.cooldowns.configure(text="\n".join(f"{a:<20} {t}" for a, t in v.cooldown_lines) or "-")
        self.agent_title.configure(text=v.buttons["agent"])
        self.controller.configure(text=v.controller_line)
        self.mcp_title.configure(text=v.buttons["mcp"])
        for widget, lines in ((self.events, v.event_lines), (self.tools, v.tool_lines)):
            widget.delete("1.0", tk.END)
            widget.insert(tk.END, "\n".join(lines))
        self.preview_label.configure(text=v.buttons["preview"])
        self.overlay_cb.configure(text=v.buttons["overlay"])
        self.perf.configure(text=v.perf_line)
        self.btn_estop.configure(text=v.buttons["estop"])
        self.btn_reset.configure(text=v.buttons["reset"])
        self.btn_pause.configure(text=v.buttons["pause"])
        self.btn_resume.configure(text=v.buttons["resume"])
        self.btn_lang.configure(text=v.buttons["lang"])
        self.hint.configure(text=v.hotkey_hint)
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        frame = self.rt.frames.latest
        if frame is None:
            return
        try:
            from PIL import Image, ImageTk
        except ImportError:
            return
        img = frame.image.copy()
        if self.overlay.get():
            obs = self.rt.perception.analyze(frame, want_overlay=True)
            for box in obs.overlay:
                cv2.rectangle(img, (box.rect.x, box.rect.y), (box.rect.x2, box.rect.y2), box.color, 2)
        h, w = img.shape[:2]
        scale = self.preview_width / w
        img = cv2.resize(img, (self.preview_width, round(h * scale)), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
        self.canvas.configure(image=self._photo)

    def _loop(self) -> None:
        try:
            self.refresh()
        finally:
            self.root.after(self.refresh_ms, self._loop)

    def run(self) -> None:
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._loop()
        self.root.mainloop()

    def close(self) -> None:
        self.rt.emergency_stop("dashboard closed")
        self.root.destroy()
