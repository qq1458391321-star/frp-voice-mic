"""Tray-first desktop control panel for the wireless microphone."""

from __future__ import annotations

import ctypes
import logging
import math
import os
import sys
import threading
import time
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

import pystray
from PIL import Image, ImageTk

import service_control
import ui_state
from audio_sink import list_output_devices
from config import load_config, mask_token, save_config
from desktop_service import ServiceController
from frp_template import frpc_config_text
from server import build_arg_parser, load_and_override, main as server_main, setup_logging
from tray_icon import build_icons, tray_presentation

log = logging.getLogger("pc-server.desktop")

MUTEX_NAME = "Local\\frp-voice-mic-app"
_mutex_handle: int | None = None


def acquire_single_instance() -> bool:
    global _mutex_handle
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return True
    if kernel32.GetLastError() == 183:
        kernel32.CloseHandle(handle)
        return False
    _mutex_handle = handle
    return True


BG = "#F4F7F6"
CARD = "#FFFFFF"
BORDER = "#DDE7E3"
TEXT = "#10201C"
SECONDARY = "#5B6B66"
BRAND = "#0F766E"
BRAND_DARK = "#115E59"
START_GREEN = "#16A34A"
STOP_RED = "#DC2626"
STATUS_IDLE = "#94A3B8"
STATUS_WARN = "#F59E0B"
STATUS_OK = "#16A34A"
STATUS_ERROR = "#DC2626"
VOLUME_TRACK = "#E6EFEC"
LOG_BG = "#FBFDFC"
SUBTITLE = "手机麦克风 → 电脑扬声器"

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
HWND_TOP = 0
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SPI_GETWORKAREA = 0x0030


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetWindowPos.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_uint,
]
user32.SetWindowPos.restype = ctypes.c_bool
user32.GetParent.argtypes = [ctypes.c_void_p]
user32.GetParent.restype = ctypes.c_void_p
user32.SystemParametersInfoW.argtypes = [
    ctypes.c_uint,
    ctypes.c_uint,
    ctypes.c_void_p,
    ctypes.c_uint,
]
user32.SystemParametersInfoW.restype = ctypes.c_bool


def _hwnds(root: tk.Tk) -> set[int]:
    values: set[int] = set()
    try:
        child = int(root.winfo_id())
    except tk.TclError:
        return values
    if child:
        values.add(child)
    parent = int(user32.GetParent(ctypes.c_void_p(child)) or 0)
    if parent:
        values.add(parent)
    return values


def _work_area(root: tk.Tk) -> tuple[int, int, int, int]:
    rect = _RECT()
    if user32.SystemParametersInfoW(
        SPI_GETWORKAREA,
        0,
        ctypes.byref(rect),
        0,
    ):
        return (
            int(rect.left),
            int(rect.top),
            int(rect.right - rect.left),
            int(rect.bottom - rect.top),
        )
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def apply_window_style(root: tk.Tk, bring_to_front: bool = False) -> None:
    root.update_idletasks()
    for hwnd in _hwnds(root):
        style = int(user32.GetWindowLongW(ctypes.c_void_p(hwnd), GWL_EXSTYLE))
        style &= ~(WS_EX_TOPMOST | WS_EX_NOACTIVATE)
        user32.SetWindowLongW(
            ctypes.c_void_p(hwnd),
            GWL_EXSTYLE,
            style | WS_EX_TOOLWINDOW,
        )
        user32.SetWindowPos(
            ctypes.c_void_p(hwnd),
            ctypes.c_void_p(HWND_TOP if bring_to_front else HWND_NOTOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )


def _blend(color: str, ratio: float = 0.12) -> str:
    if not color.startswith("#") or len(color) != 7:
        return color
    try:
        values = [int(color[index : index + 2], 16) for index in (1, 3, 5)]
    except ValueError:
        return color
    mixed = [int(value + (255 - value) * ratio) for value in values]
    return "#" + "".join(f"{value:02X}" for value in mixed)


def _tail(path: Path, lines: int = 40) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return "".join(deque(handle, maxlen=lines))
    except OSError:
        return "日志文件尚未生成"


def _rounded_points(
    left: int,
    top: int,
    right: int,
    bottom: int,
    radius: int,
    steps: int = 12,
) -> list[int]:
    radius = max(
        0,
        min(
            int(radius),
            max(0, (right - left) // 2),
            max(0, (bottom - top) // 2),
        ),
    )
    if radius == 0:
        return [left, top, right, top, right, bottom, left, bottom]
    points: list[float] = []
    corners = (
        (right - radius, top + radius, -90, 0),
        (right - radius, bottom - radius, 0, 90),
        (left + radius, bottom - radius, 90, 180),
        (left + radius, top + radius, 180, 270),
    )
    for center_x, center_y, start, end in corners:
        for index in range(steps + 1):
            angle = math.radians(start + (end - start) * index / steps)
            points.extend(
                (
                    center_x + radius * math.cos(angle),
                    center_y + radius * math.sin(angle),
                )
            )
    return [round(value, 2) for value in points]


def choose_device_name(names: list[str], keyword: str) -> str:
    """Pick the most useful device while tolerating Windows' truncated names."""
    if not names:
        return ""
    wanted = keyword.strip()
    if wanted in names:
        return wanted
    folded = wanted.casefold()
    if folded:
        for name in names:
            if name.casefold().startswith(folded):
                return name
        for name in names:
            if folded in name.casefold():
                return name
    for name in names:
        if name.casefold().startswith("cable input"):
            return name
    for name in names:
        if "cable input" in name.casefold():
            return name
    return names[0]


class RoundedCard(tk.Canvas):
    def __init__(
        self,
        parent: tk.Widget,
        width: int,
        height: int,
        radius: int = 16,
        padding: int = 12,
        canvas_bg: str = BG,
    ) -> None:
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=canvas_bg,
            highlightthickness=0,
            bd=0,
        )
        self._width = width
        self._height = height
        self._radius = radius
        self._padding = padding
        self.inner = tk.Frame(self, bg=CARD)
        self.inner.pack_propagate(False)
        self._window_id = self.create_window(
            padding,
            padding,
            anchor="nw",
            window=self.inner,
            width=width - padding * 2,
            height=height - padding * 2,
        )
        self.bind("<Configure>", self._on_configure)
        self._draw(width, height)

    def _on_configure(self, event: tk.Event) -> None:
        width = max(8, int(event.width))
        height = max(8, int(event.height))
        if width == self._width and height == self._height:
            return
        self._width = width
        self._height = height
        self._draw(width, height)
        self.coords(self._window_id, self._padding, self._padding)
        self.itemconfigure(
            self._window_id,
            width=max(1, width - self._padding * 2),
            height=max(1, height - self._padding * 2),
        )

    def _draw(self, width: int, height: int) -> None:
        self.delete("card")
        radius = self._radius
        shadow_points = _rounded_points(2, 3, width - 1, height - 1, radius)
        self.create_polygon(
            shadow_points,
            smooth=False,
            fill="#E8EFEC",
            outline="",
            tags="card",
        )
        points = _rounded_points(1, 1, width - 3, height - 4, radius)
        self.create_polygon(
            points,
            smooth=False,
            fill=CARD,
            outline=BORDER,
            width=1,
            tags="card",
        )
        self.tag_lower("card")


class PillButton(tk.Canvas):
    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Any,
        width: int,
        height: int = 44,
        fill: str = BRAND,
        fg: str = "#FFFFFF",
        outline: str = "",
        font: tuple[str, int, str] = ("Microsoft YaHei UI", 10, "bold"),
        canvas_bg: str = BG,
    ) -> None:
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=canvas_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._width = width
        self._height = height
        self._command = command
        self._font = font
        self._text = text
        self._fill = fill
        self._fg = fg
        self._outline = outline
        self._enabled = True
        self._hover = False
        self._state: tuple[Any, ...] | None = None
        self._draw()
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    def _draw(self) -> None:
        self.delete("all")
        width = self._width
        height = self._height
        radius = min(10, max(6, height // 4))
        points = _rounded_points(1, 1, width - 1, height - 1, radius)
        fill = self._fill
        if not self._enabled:
            fill = VOLUME_TRACK
        elif self._hover:
            fill = _blend(fill)
        self.create_polygon(
            points,
            smooth=False,
            fill=fill,
            outline=self._outline,
            width=1,
        )
        self.create_text(
            width / 2,
            height / 2,
            text=self._text,
            fill=SECONDARY if not self._enabled else self._fg,
            font=self._font,
        )
        self.configure(cursor="hand2" if self._enabled else "arrow")

    def configure_button(
        self,
        text: str,
        fill: str,
        fg: str = "#FFFFFF",
        outline: str = "",
        enabled: bool = True,
    ) -> None:
        state = (text, fill, fg, outline, enabled)
        if self._state == state:
            return
        self._state = state
        self._text = text
        self._fill = fill
        self._fg = fg
        self._outline = outline
        self._enabled = enabled
        self._draw()

    def _click(self, event: tk.Event) -> None:
        if self._enabled and self._command is not None:
            self._command()

    def _enter(self, event: tk.Event) -> None:
        self._hover = True
        self._draw()

    def _leave(self, event: tk.Event) -> None:
        self._hover = False
        self._draw()


class WindowButton(tk.Label):
    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Any,
        *,
        close: bool = False,
    ) -> None:
        self._normal_bg = BG
        self._hover_bg = "#FEE2E2" if close else "#E7EFEC"
        self._normal_fg = SECONDARY
        self._hover_fg = STOP_RED if close else TEXT
        super().__init__(
            parent,
            text=text,
            bg=self._normal_bg,
            fg=self._normal_fg,
            font=("Segoe UI", 13),
            width=4,
            pady=4,
            cursor="hand2",
        )
        self.bind("<Button-1>", lambda event: command())
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    def _enter(self, event: tk.Event) -> None:
        self.configure(bg=self._hover_bg, fg=self._hover_fg)

    def _leave(self, event: tk.Event) -> None:
        self.configure(bg=self._normal_bg, fg=self._normal_fg)


def make_link(parent: tk.Widget, text: str, command: Any) -> tk.Label:
    label = tk.Label(
        parent,
        text=text,
        bg=CARD,
        fg=BRAND,
        font=("Microsoft YaHei UI", 9),
        cursor="hand2",
    )
    label.bind("<Button-1>", lambda event: command())
    label.bind("<Enter>", lambda event: label.configure(fg=BRAND_DARK))
    label.bind("<Leave>", lambda event: label.configure(fg=BRAND))
    return label


class Hud:
    def __init__(
        self,
        root: tk.Tk,
        service: ServiceController,
        config: dict[str, Any],
        config_path: Path,
        log_path: Path,
        on_visibility_changed: Any = None,
        on_snapshot: Any = None,
        on_start_service: Any = None,
        on_stop_service: Any = None,
        on_exit: Any = None,
        on_apply_device: Any = None,
        on_open_log: Any = None,
    ) -> None:
        self.root = root
        self.service = service
        self.config = config
        self.config_path = config_path
        self.log_path = log_path
        self.on_visibility_changed = on_visibility_changed
        self.on_snapshot = on_snapshot
        self.on_start_service = on_start_service
        self.on_stop_service = on_stop_service
        self.on_exit = on_exit
        self.on_apply_device = on_apply_device
        self.on_open_log = on_open_log
        self.token = str(config["token"])
        self._drag_x = 0
        self._drag_y = 0
        self._last_tray_update = 0.0
        self._toast_until = 0.0
        self._shutdown_done = False
        self._maximized = False
        self._normal_geometry = ""
        self.visible = False
        self.width = 460
        self.height = 640

        root.overrideredirect(True)
        root.attributes("-topmost", False)
        root.attributes("-alpha", 1.0)
        root.configure(bg=BG)
        root.minsize(430, 560)
        left, top, work_w, work_h = _work_area(root)
        state = ui_state.load_state(config_path.with_name("ui_state.json"))
        if state["hud_x"] is None or state["hud_y"] is None:
            x = left + (work_w - self.width) // 2
            y = top + (work_h - self.height) // 2
        else:
            x, y = self._clamp_work_area(
                int(state["hud_x"]),
                int(state["hud_y"]),
                left,
                top,
                work_w,
                work_h,
            )
        root.geometry(f"{self.width}x{self.height}+{x}+{y}")

        self._build_ui(root)

    def _clamp_work_area(
        self,
        x: int,
        y: int,
        left: int,
        top: int,
        work_w: int,
        work_h: int,
    ) -> tuple[int, int]:
        clamped_x, clamped_y = ui_state.clamp_position(
            x - left,
            y - top,
            self.width,
            self.height,
            work_w,
            work_h,
        )
        return left + clamped_x, top + clamped_y

    def _build_ui(self, root: tk.Tk) -> None:
        self._configure_styles()
        outer = tk.Frame(root, bg=BG)
        outer.pack(fill="both", expand=True, padx=1, pady=1)

        header = tk.Frame(outer, bg=BG, height=58)
        header.pack(fill="x", padx=14, pady=(8, 0))
        header.pack_propagate(False)

        brand = tk.Label(header, bg=BG, bd=0, highlightthickness=0)
        brand.pack(side="left", pady=7)
        self._brand_photos: dict[str, ImageTk.PhotoImage] = {}
        for key, image in build_icons(size=64).items():
            resized = image.resize((42, 42), Image.Resampling.LANCZOS)
            self._brand_photos[key] = ImageTk.PhotoImage(
                resized,
                master=brand,
            )
        brand.configure(image=self._brand_photos["gray"])
        self.brand_icon = brand

        title_wrap = tk.Frame(header, bg=BG)
        title_wrap.pack(side="left", padx=(10, 0), fill="y")
        title = tk.Label(
            title_wrap,
            text="FRP 无线麦",
            bg=BG,
            fg=TEXT,
            font=("Microsoft YaHei UI", 15, "bold"),
            anchor="w",
        )
        title.pack(anchor="w", pady=(7, 0))
        self.subtitle_label = tk.Label(
            title_wrap,
            text=SUBTITLE,
            bg=BG,
            fg=SECONDARY,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        )
        self.subtitle_label.pack(anchor="w", pady=(1, 0))

        controls = tk.Frame(header, bg=BG)
        controls.pack(side="right", anchor="n")
        self.minimize_button = WindowButton(controls, "—", self.hide)
        self.minimize_button.pack(side="left", padx=(0, 1), pady=(3, 0))
        self.maximize_button = WindowButton(
            controls, "□", self.toggle_maximize
        )
        self.maximize_button.pack(side="left", padx=1, pady=(3, 0))
        self.close_button = WindowButton(
            controls, "×", self.hide, close=True
        )
        self.close_button.pack(side="left", padx=(1, 0), pady=(3, 0))

        footer = tk.Frame(outer, bg=BG)
        footer.pack(side="bottom", fill="x", padx=14, pady=(8, 12))
        self.service_button = PillButton(
            footer,
            "启动服务",
            self._toggle_service,
            width=248,
            height=42,
            fill=START_GREEN,
        )
        self.service_button.pack(side="left")
        self.exit_button = PillButton(
            footer,
            "退出",
            self.on_exit,
            width=100,
            height=42,
            fill=CARD,
            fg=BRAND,
            outline=BORDER,
        )
        self.exit_button.pack(side="right")

        content = tk.Frame(outer, bg=BG)
        content.pack(side="top", fill="both", expand=True, padx=14, pady=(10, 0))
        content.grid_columnconfigure(0, weight=1, uniform="card")
        content.grid_columnconfigure(1, weight=1, uniform="card")
        content.grid_rowconfigure(0, minsize=150)
        content.grid_rowconfigure(1, minsize=142)
        content.grid_rowconfigure(2, weight=1, minsize=110)

        self.status_card = RoundedCard(content, width=204, height=150)
        self.status_card.grid(
            row=0, column=0, sticky="nsew", padx=(0, 5), pady=(0, 10)
        )
        status_inner = self.status_card.inner
        self._section_title(status_inner, "当前状态")
        status_row = tk.Frame(status_inner, bg=CARD)
        status_row.pack(fill="x", pady=(9, 0))
        self.dot = tk.Canvas(
            status_row,
            width=14,
            height=14,
            bg=CARD,
            highlightthickness=0,
        )
        self.dot.pack(side="left")
        self.dot_id = self.dot.create_oval(
            2, 2, 12, 12, fill=STATUS_IDLE, outline=""
        )
        self.status_label = tk.Label(
            status_row,
            text="服务已停止",
            bg=CARD,
            fg=TEXT,
            font=("Microsoft YaHei UI", 12, "bold"),
            anchor="w",
        )
        self.status_label.pack(side="left", padx=(7, 0))
        self.latency_label = tk.Label(
            status_inner,
            text="延迟 —",
            bg=CARD,
            fg=SECONDARY,
            font=("Consolas", 9),
            anchor="w",
        )
        self.latency_label.pack(fill="x", pady=(3, 0))
        volume_row = tk.Frame(status_inner, bg=CARD)
        volume_row.pack(fill="x", side="bottom")
        tk.Label(
            volume_row,
            text="输入音量",
            bg=CARD,
            fg=SECONDARY,
            font=("Microsoft YaHei UI", 9),
        ).pack(side="left")
        self.volume_text = tk.Label(
            volume_row,
            text="—",
            bg=CARD,
            fg=SECONDARY,
            font=("Consolas", 8),
        )
        self.volume_text.pack(side="right")
        self.volume = tk.Canvas(
            status_inner,
            height=7,
            bg=VOLUME_TRACK,
            highlightthickness=0,
            bd=0,
        )
        self.volume.pack(fill="x", side="bottom", pady=(5, 0))
        self.volume_bar = self.volume.create_rectangle(
            0, 0, 0, 7, fill=BRAND, outline=""
        )

        self.device_card = RoundedCard(content, width=204, height=150)
        self.device_card.grid(
            row=0, column=1, sticky="nsew", padx=(5, 0), pady=(0, 10)
        )
        device_inner = self.device_card.inner
        self._section_title(device_inner, "输出声卡")
        self.device_combo = ttk.Combobox(
            device_inner,
            state="readonly",
            style="App.TCombobox",
            font=("Microsoft YaHei UI", 8),
        )
        self.device_combo.pack(fill="x", pady=(8, 0))
        self.sink_label = tk.Label(
            device_inner,
            text="当前：—",
            bg=CARD,
            fg=SECONDARY,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            justify="left",
            wraplength=176,
        )
        self.sink_label.pack(fill="x", pady=(4, 0))
        device_actions = tk.Frame(device_inner, bg=CARD)
        device_actions.pack(fill="x", side="bottom")
        make_link(device_actions, "刷新设备", self.refresh_devices).pack(
            side="left"
        )
        apply_button = PillButton(
            device_actions,
            "应用并重启",
            self._apply_device,
            width=100,
            height=32,
            fill=BRAND,
            font=("Microsoft YaHei UI", 9, "bold"),
            canvas_bg=CARD,
        )
        apply_button.pack(side="right", padx=(6, 0))

        self.connection_card = RoundedCard(content, width=204, height=142)
        self.connection_card.grid(
            row=1, column=0, sticky="nsew", padx=(0, 5), pady=(0, 10)
        )
        connection_inner = self.connection_card.inner
        connection_inner.grid_columnconfigure(1, weight=1)
        self._section_title(connection_inner, "连接信息")
        info = tk.Frame(connection_inner, bg=CARD)
        info.pack(fill="both", expand=True, pady=(5, 0))
        info.grid_columnconfigure(1, weight=1)
        self.route_value = self._info_row(info, 0, "连接方式", "未连接")
        self.codec_value = self._info_row(info, 1, "音频编码", "—")
        self.token_value = self._info_row(
            info,
            2,
            "Token",
            mask_token(self.token),
            action=make_link(info, "复制", self.copy_token),
            mono=True,
        )

        self.actions_card = RoundedCard(content, width=204, height=142)
        self.actions_card.grid(
            row=1, column=1, sticky="nsew", padx=(5, 0), pady=(0, 10)
        )
        actions_inner = self.actions_card.inner
        self._section_title(actions_inner, "快捷操作")
        action_row = tk.Frame(actions_inner, bg=CARD)
        action_row.pack(fill="x", pady=(8, 0))
        PillButton(
            action_row,
            "复制 Token",
            self.copy_token,
            width=88,
            height=32,
            fill=BRAND,
            font=("Microsoft YaHei UI", 9, "bold"),
            canvas_bg=CARD,
        ).pack(side="left")
        PillButton(
            action_row,
            "复制 frpc",
            self.copy_frpc,
            width=88,
            height=32,
            fill=CARD,
            fg=BRAND,
            outline=BORDER,
            font=("Microsoft YaHei UI", 9, "bold"),
            canvas_bg=CARD,
        ).pack(side="right")
        make_link(actions_inner, "打开日志文件", self._open_log).pack(
            anchor="w", side="bottom"
        )

        self.log_card = RoundedCard(content, width=428, height=160)
        self.log_card.grid(
            row=2, column=0, columnspan=2, sticky="nsew", pady=(0, 0)
        )
        log_inner = self.log_card.inner
        log_header = tk.Frame(log_inner, bg=CARD)
        log_header.pack(fill="x")
        self._section_title(log_header, "最近日志")
        make_link(log_header, "打开日志文件", self._open_log).pack(side="right")
        log_frame = tk.Frame(log_inner, bg=LOG_BG)
        log_frame.pack(fill="both", expand=True, pady=(7, 0))
        self.log_text = tk.Text(
            log_frame,
            height=6,
            bg=LOG_BG,
            fg=SECONDARY,
            relief="flat",
            bd=0,
            font=("Consolas", 8),
            wrap="none",
            state="disabled",
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll = tk.Scrollbar(
            log_frame,
            command=self.log_text.yview,
            width=12,
        )
        log_scroll.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=log_scroll.set)

        for widget in (header, brand, title_wrap, title, self.subtitle_label):
            widget.bind("<Button-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)
            widget.bind("<ButtonRelease-1>", self._drag_end)
        for widget in (header, brand, title_wrap, title, self.subtitle_label):
            widget.bind("<Double-Button-1>", lambda event: self.toggle_maximize())

        root.after(50, lambda: apply_window_style(root))
        root.after(100, self.refresh)
        root.after(2000, self.refresh_log)
        root.protocol("WM_DELETE_WINDOW", self.hide)
        root.withdraw()
        self.refresh_devices()

    def _section_title(self, parent: tk.Widget, text: str) -> tk.Label:
        label = tk.Label(
            parent,
            text=text,
            bg=CARD,
            fg=SECONDARY,
            font=("Microsoft YaHei UI", 9, "bold"),
            anchor="w",
        )
        label.pack(fill="x")
        return label

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "App.TCombobox",
            fieldbackground=CARD,
            background=CARD,
            foreground=TEXT,
            arrowcolor=BRAND,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=4,
        )
        style.map(
            "App.TCombobox",
            fieldbackground=[("readonly", CARD)],
            foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", CARD)],
            selectforeground=[("readonly", TEXT)],
        )

    def _info_row(
        self,
        parent: tk.Widget,
        row: int,
        label: str,
        value: str,
        action: tk.Widget | None = None,
        mono: bool = False,
    ) -> tk.Label:
        tk.Label(
            parent,
            text=label,
            bg=CARD,
            fg=SECONDARY,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        ).grid(row=row, column=0, sticky="w", pady=3)
        value_label = tk.Label(
            parent,
            text=value,
            bg=CARD,
            fg=BRAND if not mono else TEXT,
            font=("Consolas", 9) if mono else ("Microsoft YaHei UI", 9, "bold"),
            anchor="w",
        )
        value_label.grid(row=row, column=1, sticky="we", padx=(8, 4), pady=3)
        if action is not None:
            action.grid(row=row, column=2, sticky="e", pady=3)
        return value_label

    def _drag_start(self, event: tk.Event) -> None:
        if self._maximized:
            return
        self._drag_x = event.x_root - self.root.winfo_x()
        self._drag_y = event.y_root - self.root.winfo_y()

    def _drag_move(self, event: tk.Event) -> None:
        if self._maximized:
            return
        x = event.x_root - self._drag_x
        y = event.y_root - self._drag_y
        self.root.geometry(f"+{x}+{y}")

    def _drag_end(self, event: tk.Event) -> None:
        if self._maximized:
            return
        try:
            ui_state.save_state(
                self.config_path.with_name("ui_state.json"),
                self.root.winfo_x(),
                self.root.winfo_y(),
            )
        except OSError:
            log.debug("保存悬浮条位置失败", exc_info=True)

    def toggle_maximize(self) -> None:
        if self._maximized:
            geometry = self._normal_geometry or (
                f"{self.width}x{self.height}+"
                f"{self.root.winfo_x()}+{self.root.winfo_y()}"
            )
            self.root.geometry(geometry)
            self._maximized = False
            self.maximize_button.configure(text="□")
        else:
            self._normal_geometry = (
                f"{self.root.winfo_width()}x{self.root.winfo_height()}+"
                f"{self.root.winfo_x()}+{self.root.winfo_y()}"
            )
            left, top, work_w, work_h = _work_area(self.root)
            self.root.geometry(f"{work_w}x{work_h}+{left}+{top}")
            self._maximized = True
            self.maximize_button.configure(text="❐")
        self.root.update_idletasks()
        apply_window_style(self.root, bring_to_front=True)

    def _toggle_service(self) -> None:
        if self.service.is_running:
            if self.on_stop_service is not None:
                self.on_stop_service()
        elif self.on_start_service is not None:
            self.on_start_service()

    def _notify_visibility(self) -> None:
        if self.on_visibility_changed is not None:
            try:
                self.on_visibility_changed()
            except Exception:
                log.debug("刷新托盘菜单失败", exc_info=True)

    def show(self) -> None:
        if not self._maximized:
            state = ui_state.load_state(
                self.config_path.with_name("ui_state.json")
            )
            left, top, work_w, work_h = _work_area(self.root)
            if state["hud_x"] is None or state["hud_y"] is None:
                x = left + (work_w - self.width) // 2
                y = top + (work_h - self.height) // 2
            else:
                x, y = self._clamp_work_area(
                    int(state["hud_x"]),
                    int(state["hud_y"]),
                    left,
                    top,
                    work_w,
                    work_h,
                )
            self.root.geometry(f"+{x}+{y}")
        self.root.deiconify()
        self.root.lift()
        apply_window_style(self.root, bring_to_front=True)
        self.root.focus_force()
        self.visible = True
        self._notify_visibility()

    def hide(self) -> None:
        if not self.visible:
            return
        self.root.withdraw()
        self.visible = False
        self._notify_visibility()

    def show_busy(self, text: str, color: str) -> None:
        self.dot.itemconfigure(self.dot_id, fill=color)
        self.status_label.configure(text=text)
        self.service_button.configure_button(
            "请稍候…",
            VOLUME_TRACK,
            fg=SECONDARY,
            outline=BORDER,
            enabled=False,
        )
        self.root.update_idletasks()

    def _toast(self, text: str) -> None:
        self._toast_until = time.monotonic() + 1.6
        self.subtitle_label.configure(text=text, fg=START_GREEN)

    def copy_frpc(self) -> None:
        text = frpc_config_text(int(self.config.get("port", 18765)))
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()
        self._toast("frpc 配置已复制到剪贴板")

    def copy_token(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.token)
        self.root.update_idletasks()
        self._toast("Token 已复制到剪贴板")

    def refresh_devices(self) -> None:
        try:
            names = [item["name"] for item in list_output_devices()]
        except Exception:
            log.debug("读取输出设备失败", exc_info=True)
            names = []
        self.device_combo.configure(values=names)
        current = str(self.config.get("device_keyword", ""))
        selected = choose_device_name(names, current)
        if selected:
            self.device_combo.set(selected)

    def _apply_device(self) -> None:
        selected = self.device_combo.get().strip()
        if selected and self.on_apply_device is not None:
            self.on_apply_device(selected)

    def _open_log(self) -> None:
        if self.on_open_log is not None:
            self.on_open_log()

    def refresh(self) -> None:
        self._update_ui()
        self.root.after(100, self.refresh)

    def refresh_once(self) -> None:
        self._update_ui()

    def _update_ui(self) -> None:
        snapshot = self.service.snapshot()
        state = str(snapshot.get("service_state") or "stopped")
        connected = bool(snapshot.get("connected"))
        sink_ok = bool(snapshot.get("sink_ok"))
        fallback = bool(snapshot.get("fallback"))
        requested_device = str(snapshot.get("requested_device") or "")
        rms = float(snapshot.get("rms", 0.0))
        buffer_ms = float(snapshot.get("buffer_ms", 0.0))
        codec = str(snapshot.get("codec") or "").upper()
        remote = str(snapshot.get("remote") or "")
        sink = str(snapshot.get("sink") or self.service.device_name)

        if state in ("stopped", "stopping"):
            dot_color = STATUS_IDLE
            icon_key = "gray"
            status = "服务已停止" if state == "stopped" else "正在停止服务…"
        elif state == "starting":
            dot_color = STATUS_WARN
            icon_key = "yellow"
            status = "正在启动服务…"
        elif state == "error":
            dot_color = STATUS_ERROR
            icon_key = "red"
            status = "服务启动失败"
        elif not sink_ok:
            dot_color = STATUS_ERROR
            icon_key = "red"
            status = "输出声卡已异常回退" if fallback else "输出声卡未就绪"
        elif connected:
            dot_color = STATUS_OK
            icon_key = "green"
            status = f"已连接 · {snapshot.get('connected_for', 0)}s"
        else:
            dot_color = STATUS_WARN
            icon_key = "yellow"
            status = "等待手机连接"
        self.brand_icon.configure(image=self._brand_photos[icon_key])
        self.dot.itemconfigure(self.dot_id, fill=dot_color)
        self.status_label.configure(text=status)
        if connected:
            self.latency_label.configure(
                text=f"延迟 {buffer_ms:.0f} ms",
                fg=TEXT if buffer_ms < 120 else STATUS_WARN,
            )
        else:
            self.latency_label.configure(text="延迟 —", fg=SECONDARY)
        if fallback:
            sink_text = f"已回退：{sink or '—'}（目标：{requested_device or '—'}）"
        elif not sink_ok and state == "running":
            sink_text = f"未就绪：{requested_device or sink or '—'}"
        else:
            sink_text = f"当前：{sink or '—'}"
        self.sink_label.configure(
            text=sink_text,
            fg=SECONDARY if sink_ok or state in ("stopped", "stopping") else STATUS_ERROR,
        )

        width = max(1, self.volume.winfo_width())
        level = min(1.0, math.sqrt(max(0.0, rms)) * 1.9) if connected else 0.0
        bar_width = int(width * level)
        self.volume.coords(self.volume_bar, 0, 0, bar_width, 6)
        color = BRAND if level < 0.72 else (STATUS_WARN if level < 0.9 else STATUS_ERROR)
        self.volume.itemconfigure(self.volume_bar, fill=color)
        self.volume_text.configure(text=f"{level * 100:.0f}%" if connected else "—")

        if state in ("stopped", "stopping"):
            route = "已停止"
        elif remote.startswith("127.0.0.1"):
            route = "公网 WSS"
        elif connected:
            route = "局域网"
        else:
            route = "未连接"
        self.route_value.configure(text=route)
        self.codec_value.configure(text=codec or "—")
        self.token_value.configure(text=mask_token(self.token))

        if state == "running":
            self.service_button.configure_button(
                "停止服务", STOP_RED, fg="#FFFFFF", enabled=True
            )
        elif state in ("starting", "stopping"):
            self.service_button.configure_button(
                "请稍候…", VOLUME_TRACK, fg=SECONDARY, outline=BORDER, enabled=False
            )
        else:
            self.service_button.configure_button(
                "启动服务", START_GREEN, fg="#FFFFFF", enabled=True
            )

        if self._toast_until and time.monotonic() >= self._toast_until:
            self._toast_until = 0.0
            self.subtitle_label.configure(text=SUBTITLE, fg=SECONDARY)

        now = time.monotonic()
        if self.on_snapshot is not None and now - self._last_tray_update >= 1.0:
            self._last_tray_update = now
            try:
                self.on_snapshot(snapshot, sink_ok)
            except Exception:
                log.debug("刷新托盘状态失败", exc_info=True)

    def refresh_log(self) -> None:
        if self.visible:
            text = _tail(self.log_path, 40)
            at_bottom = self.log_text.yview()[1] >= 0.999
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.insert("end", text)
            self.log_text.configure(state="disabled")
            if at_bottom:
                self.log_text.see("end")
        self.root.after(2000, self.refresh_log)

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        try:
            self.root.destroy()
        except tk.TclError:
            pass


class TrayController:
    def __init__(self, shell: "DesktopShell", hud: Hud) -> None:
        self.shell = shell
        self.hud = hud
        self.icons = build_icons()
        self._color = ""
        self._title = ""
        self._ready = threading.Event()
        menu = pystray.Menu(
            pystray.MenuItem("打开控制面板", self._open, default=True),
            pystray.MenuItem("复制 Token", self._copy_token),
            pystray.MenuItem("复制 frpc 配置", self._copy_frpc),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self._exit),
        )
        self.icon = pystray.Icon(
            "frp-voice-mic",
            self.icons["gray"],
            "FRP 无线麦 · 服务已停止",
            menu,
        )

    def start(self) -> bool:
        def setup(icon: pystray.Icon) -> None:
            icon.visible = True
            self._ready.set()

        try:
            self.icon.run_detached(setup=setup)
        except Exception:
            log.exception("托盘图标启动失败")
            return False
        return self._ready.wait(5.0)

    def _open(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        self.shell.root.after(0, self.shell.show_hud)

    def _copy_token(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        self.shell.root.after(0, self.hud.copy_token)

    def _copy_frpc(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        self.shell.root.after(0, self.hud.copy_frpc)

    def _exit(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        self.shell.root.after(0, self.shell.request_exit)

    def update(self, snapshot: dict[str, Any], sink_ok: bool) -> None:
        presentation = tray_presentation(snapshot, sink_ok)
        title = presentation["title"]
        color = presentation["color"]
        try:
            if title != self._title:
                self.icon.title = title
                self._title = title
            if color != self._color:
                self.icon.icon = self.icons[color]
                self._color = color
        except Exception:
            log.debug("更新托盘状态失败", exc_info=True)

    def refresh_menu(self) -> None:
        try:
            self.icon.update_menu()
        except Exception:
            log.debug("刷新托盘菜单失败", exc_info=True)

    def stop(self) -> None:
        try:
            self.icon.stop()
        except Exception:
            log.debug("停止托盘图标失败", exc_info=True)


class DesktopShell:
    def __init__(
        self,
        root: tk.Tk,
        service: ServiceController,
        config: dict[str, Any],
        config_path: Path,
        log_path: Path,
    ) -> None:
        self.root = root
        self.service = service
        self.config = config
        self.config_path = config_path
        self.log_path = log_path
        self._stopping = False
        self.hud = Hud(
            root,
            service,
            config,
            config_path,
            log_path,
            on_visibility_changed=self._on_visibility_changed,
            on_snapshot=self._on_snapshot,
            on_start_service=self.request_start_service,
            on_stop_service=self.request_stop_service,
            on_exit=self.request_exit,
            on_apply_device=self.request_device_change,
            on_open_log=self.open_log,
        )
        self.tray = TrayController(self, self.hud)

    def start(self, show_hud: bool) -> None:
        tray_ok = self.tray.start()
        if show_hud or not tray_ok:
            self.hud.show()
        else:
            self.hud.hide()
        self.tray.refresh_menu()
        if not tray_ok:
            log.warning("托盘图标未启动，改为显示控制面板")

    def show_hud(self) -> None:
        self.hud.show()

    def _on_visibility_changed(self) -> None:
        self.tray.refresh_menu()

    def _on_snapshot(self, snapshot: dict[str, Any], sink_ok: bool) -> None:
        self.tray.update(snapshot, sink_ok)

    def request_stop_service(self) -> None:
        if not self.service.is_running:
            return
        if not messagebox.askyesno(
            "停止服务",
            "停止后会断开手机麦克风，确定吗？",
            parent=self.root,
        ):
            return
        self.hud.show_busy("正在停止服务…", STATUS_IDLE)
        self.service.stop()
        service_control.stop_tunnel()
        self.hud.refresh_once()
        snapshot = self.service.snapshot()
        self.tray.update(snapshot, bool(snapshot.get("sink_ok")))

    def request_start_service(self) -> None:
        if self.service.is_running:
            return
        self.hud.show_busy("正在启动服务…", STATUS_WARN)
        ok = self.service.start()
        if ok:
            service_control.ensure_tunnel()
        self.hud.refresh_once()
        snapshot = self.service.snapshot()
        self.tray.update(snapshot, bool(snapshot.get("sink_ok")))
        if not ok:
            messagebox.showerror(
                "启动服务失败",
                self.service.last_error or "请查看日志",
                parent=self.root,
            )

    def request_device_change(self, device_name: str) -> None:
        previous_config = dict(self.config)
        try:
            latest_config = load_config(self.config_path)
        except Exception:
            latest_config = dict(self.config)
        self.config.clear()
        self.config.update(latest_config)
        previous = str(self.config.get("device_keyword", ""))
        if device_name == previous:
            if not self.service.is_running:
                self.hud._toast("当前已经是这个输出声卡")
                return
            snapshot = self.service.snapshot()
            if (
                str(snapshot.get("requested_device") or "") == device_name
                and bool(snapshot.get("sink_ok"))
            ):
                self.hud._toast("当前已经是这个输出声卡")
                return
        if self.service.is_running:
            if not messagebox.askyesno(
                "切换输出声卡",
                "切换会短暂断开手机麦克风，确定吗？",
                parent=self.root,
            ):
                return
        self.config["device_keyword"] = device_name
        save_config(self.config_path, self.config)
        if not self.service.is_running:
            self.hud.refresh_devices()
            self.hud._toast("输出声卡已保存，启动服务后生效")
            return
        self.hud.show_busy("正在切换输出声卡…", STATUS_WARN)
        if self.service.restart():
            service_control.ensure_tunnel()
            self.hud.refresh_devices()
            self.hud.refresh_once()
            snapshot = self.service.snapshot()
            if not snapshot.get("sink_ok"):
                messagebox.showwarning(
                    "输出声卡异常",
                    str(
                        snapshot.get("sink_error")
                        or "目标输出声卡未就绪，请检查 VB-Cable 或重新选择设备。"
                    ),
                    parent=self.root,
                )
                return
            self.hud._toast("输出声卡已切换")
            return
        self.config.clear()
        self.config.update(previous_config)
        self.config["fallback_to_default"] = latest_config.get(
            "fallback_to_default", False
        )
        save_config(self.config_path, self.config)
        self.service.start()
        service_control.ensure_tunnel()
        self.hud.refresh_devices()
        self.hud.refresh_once()
        messagebox.showerror(
            "切换输出声卡失败",
            "已恢复原声卡并尝试重新启动，请查看日志。",
            parent=self.root,
        )

    def request_exit(self) -> None:
        if self._stopping:
            return
        if self.service.is_running:
            if not messagebox.askyesno(
                "退出",
                "退出会停止服务并断开手机麦克风，确定吗？",
                parent=self.root,
            ):
                return
        self._stopping = True
        self.hud.show_busy("正在退出…", STATUS_IDLE)
        self.service.stop()
        service_control.stop_tunnel()
        self.tray.stop()
        self.hud.shutdown()

    def open_log(self) -> None:
        try:
            os.startfile(str(self.log_path))
        except OSError as exc:
            messagebox.showerror("打开日志失败", str(exc), parent=self.root)

    def cleanup(self) -> None:
        self.tray.stop()
        self.service.stop()
        service_control.stop_tunnel()
        self.hud.shutdown()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not acquire_single_instance():
        return 0
    if "--headless" in argv:
        return server_main(argv)
    parser = build_arg_parser()
    parser.add_argument(
        "--show-hud",
        action="store_true",
        help="启动时直接显示控制面板（默认隐藏到托盘）",
    )
    args = parser.parse_args(argv)
    setup_logging(console=sys.stderr is not None, level=args.log_level)
    config = load_and_override(args)
    config_path = Path(args.config)
    log_path = Path(__file__).with_name("logs") / "pc-server.log"
    service = ServiceController(config, config_path)
    service.start()
    if service.is_running:
        service_control.ensure_tunnel()
    else:
        log.warning("电脑端服务启动失败: %s", service.last_error)

    root = tk.Tk()
    root.withdraw()
    shell = DesktopShell(root, service, config, config_path, log_path)
    shell.start(show_hud=bool(args.show_hud) or not service.is_running)
    try:
        root.mainloop()
    finally:
        shell.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
