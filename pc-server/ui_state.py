"""Persist the small desktop HUD position."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


DEFAULT_STATE: dict[str, Any] = {"hud_x": None, "hud_y": None}


def load_state(path: str | Path) -> dict[str, Any]:
    state = dict(DEFAULT_STATE)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return state
    x = data.get("hud_x")
    y = data.get("hud_y")
    if isinstance(x, int) and isinstance(y, int):
        state["hud_x"] = x
        state["hud_y"] = y
    return state


def save_state(path: str | Path, x: int, y: int) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"hud_x": int(x), "hud_y": int(y)},
        ensure_ascii=False,
        indent=2,
    )
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_text(payload + "\n", encoding="utf-8")
    temp.replace(target)


def clamp_position(
    x: int,
    y: int,
    width: int,
    height: int,
    screen_width: int,
    screen_height: int,
    margin: int = 8,
) -> tuple[int, int]:
    max_x = max(margin, screen_width - width - margin)
    max_y = max(margin, screen_height - height - margin)
    return (
        max(margin, min(int(x), max_x)),
        max(margin, min(int(y), max_y)),
    )
