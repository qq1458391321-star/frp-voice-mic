"""Configuration loading and first-run token generation."""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

TOKEN_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DEFAULT_CONFIG: dict[str, Any] = {
    "host": "0.0.0.0",
    "port": 18765,
    "token": "",
    "device_keyword": "CABLE Input",
    "output_sample_rate": 48000,
    "output_channels": 2,
    "gain": 1.0,
    "target_buffer_ms": 120,
    "max_buffer_ms": 400,
    "reorder_wait_ms": 0,
    "fallback_to_default": False,
}


def generate_token(length: int = 8) -> str:
    return "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(length))


def load_config(path: str | Path) -> dict[str, Any]:
    config_path = Path(path)
    config = dict(DEFAULT_CONFIG)
    changed = False
    if config_path.exists():
        with config_path.open("r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        if not isinstance(loaded, dict):
            raise ValueError(f"config must be a JSON object: {config_path}")
        config.update(loaded)
    else:
        changed = True
    token = str(config.get("token", "")).strip()
    if len(token) < 6:
        config["token"] = generate_token()
        changed = True
    if changed:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = config_path.with_suffix(config_path.suffix + ".tmp")
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(config, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        temp_path.replace(config_path)
    return config


def save_config(path: str | Path, config: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target.with_suffix(target.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8") as handle:
        json.dump(config, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    temp_path.replace(target)


def mask_token(token: str) -> str:
    if len(token) <= 4:
        return "*" * len(token)
    return token[:2] + "*" * (len(token) - 4) + token[-2:]
