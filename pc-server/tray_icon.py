"""Tray presentation and icon images for the desktop shell."""

from __future__ import annotations

from typing import Any

from PIL import Image, ImageDraw


STATUS_COLORS = {
    "green": (57, 217, 138, 255),
    "yellow": (245, 196, 81, 255),
    "red": (255, 107, 107, 255),
    "gray": (148, 163, 184, 255),
}


def tray_presentation(
    snapshot: dict[str, Any], sink_ok: bool
) -> dict[str, str]:
    service_state = str(snapshot.get("service_state") or "")
    if service_state in ("stopped", "stopping"):
        return {
            "color": "gray",
            "title": "FRP 无线麦 · 服务已停止",
        }
    if service_state == "starting":
        return {
            "color": "yellow",
            "title": "FRP 无线麦 · 正在启动服务",
        }
    if service_state == "error":
        return {
            "color": "red",
            "title": "FRP 无线麦 · 服务启动失败",
        }
    if not sink_ok:
        if bool(snapshot.get("fallback")):
            return {
                "color": "red",
                "title": "FRP 无线麦 · 已回退默认声卡（异常）",
            }
        return {
            "color": "red",
            "title": "FRP 无线麦 · 输出声卡不可用",
        }
    if bool(snapshot.get("connected")):
        buffer_ms = int(round(float(snapshot.get("buffer_ms", 0.0))))
        return {
            "color": "green",
            "title": f"FRP 无线麦 · 已连接 · 延迟 {buffer_ms}ms",
        }
    return {
        "color": "yellow",
        "title": "FRP 无线麦 · 等待手机连接",
    }


def build_icons(size: int = 64) -> dict[str, Image.Image]:
    icons: dict[str, Image.Image] = {}
    for key, color in STATUS_COLORS.items():
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.ellipse(
            (2, 2, size - 2, size - 2),
            fill=(17, 21, 29, 255),
            outline=(42, 52, 68, 255),
            width=2,
        )
        center = size // 2
        draw.rounded_rectangle(
            (center - 9, 12, center + 9, 36),
            radius=9,
            fill=(232, 238, 252, 255),
        )
        draw.arc(
            (center - 15, 24, center + 15, 48),
            start=0,
            end=180,
            fill=(232, 238, 252, 255),
            width=4,
        )
        draw.line((center, 48, center, 55), fill=(232, 238, 252, 255), width=4)
        draw.line(
            (center - 10, 56, center + 10, 56),
            fill=(232, 238, 252, 255),
            width=4,
        )
        draw.ellipse(
            (size - 22, size - 22, size - 4, size - 4),
            fill=color,
            outline=(17, 21, 29, 255),
            width=2,
        )
        icons[key] = image
    return icons
