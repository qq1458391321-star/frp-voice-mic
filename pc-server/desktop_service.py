"""Restartable desktop service lifecycle for the tray application."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from server import ServerApp, ServerThread


log = logging.getLogger("pc-server.desktop")


class ServiceController:
    def __init__(self, config: dict[str, Any], config_path: str | Path) -> None:
        self.config = config
        self.config_path = Path(config_path)
        self._lock = threading.RLock()
        self._app: ServerApp | None = None
        self._thread: ServerThread | None = None
        self.state = "stopped"
        self.last_error = ""

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self.state == "running"

    @property
    def device_name(self) -> str:
        with self._lock:
            if self._app is not None:
                return self._app.sink.device_name
            return str(self.config.get("device_keyword", "CABLE Input"))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            if self._app is not None:
                snapshot = self._app.state.snapshot()
                sink_fields = getattr(self._app, "_sink_fields", None)
                if callable(sink_fields):
                    snapshot.update(sink_fields())
            else:
                snapshot = {
                    "connected": False,
                    "sink": "",
                    "sink_ok": False,
                    "requested_device": str(
                        self.config.get("device_keyword", "CABLE Input")
                    ),
                    "actual_device": "",
                    "fallback": False,
                    "sink_error": "",
                    "rms": 0.0,
                    "buffer_ms": 0.0,
                    "codec": "",
                    "remote": "",
                    "connected_for": 0,
                    "frames": 0,
                    "last_error": "",
                }
            snapshot["service_state"] = self.state
            snapshot["service_error"] = self.last_error
            return snapshot

    def start(self, timeout: float = 6.0) -> bool:
        with self._lock:
            if self.state == "running":
                return True
            if self.state in ("starting", "stopping"):
                return False
            self.state = "starting"
            self.last_error = ""
            app: ServerApp | None = None
            thread: ServerThread | None = None
            try:
                app = ServerApp(dict(self.config))
                thread = ServerThread(app)
                thread.start()
                if not app.wait_started(timeout):
                    error = thread.error
                    self.last_error = (
                        str(error) if error else "服务启动超时，端口可能被占用"
                    )
                    thread.stop(timeout=1.5)
                    try:
                        app.sink.stop()
                    except Exception:
                        pass
                    self._app = None
                    self._thread = None
                    self.state = "error"
                    return False
                self._app = app
                self._thread = thread
                self.state = "running"
                return True
            except Exception as exc:
                log.exception("启动桌面服务失败")
                self.last_error = str(exc)
                if thread is not None:
                    try:
                        thread.stop(timeout=1.5)
                    except Exception:
                        pass
                if app is not None:
                    try:
                        app.sink.stop()
                    except Exception:
                        pass
                self._app = None
                self._thread = None
                self.state = "error"
                return False

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            if self.state in ("stopped", "stopping"):
                return
            self.state = "stopping"
            thread = self._thread
            app = self._app
            self._thread = None
            self._app = None
            if thread is not None:
                try:
                    thread.stop(timeout=timeout)
                except Exception:
                    log.exception("停止桌面服务失败")
            if app is not None:
                try:
                    app.sink.stop()
                except Exception:
                    pass
            self.state = "stopped"
            self.last_error = ""

    def restart(self, timeout: float = 6.0) -> bool:
        self.stop()
        return self.start(timeout=timeout)
