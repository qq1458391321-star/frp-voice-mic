"""Control the independent SSH tunnel keeper used by the desktop app."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path


CREATE_NO_WINDOW = 0x08000000
POWERSHELL = (
    Path(os.environ.get("SystemRoot", r"C:\Windows"))
    / "System32"
    / "WindowsPowerShell"
    / "v1.0"
    / "powershell.exe"
)
TUNNEL_DIR = Path.home() / ".codex" / "voice-mic-tunnel"
TUNNEL_SCRIPT = TUNNEL_DIR / "tunnel.ps1"
PAUSE_FLAG = TUNNEL_DIR / "paused.flag"


def _run_powershell(command: str, timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            str(POWERSHELL),
            "-NoProfile",
            "-WindowStyle",
            "Hidden",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            command,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )


def tunnel_processes() -> list[dict[str, object]]:
    command = (
        "Get-CimInstance Win32_Process | "
        "Where-Object { "
        "$_.ProcessId -ne $PID -and ("
        "($_.Name -eq 'powershell.exe' -and "
        "$_.CommandLine -like '*-File*voice-mic-tunnel\\tunnel.ps1*') -or "
        "($_.Name -eq 'ssh.exe' -and "
        "$_.CommandLine -like '*-R 127.0.0.1:18888:127.0.0.1:18765*')"
        ") "
        "} | "
        "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"
    )
    try:
        result = _run_powershell(command)
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0 or not result.stdout.strip():
        return []
    try:
        payload = json.loads(result.stdout)
    except (TypeError, ValueError):
        return []
    if isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


def ensure_tunnel() -> bool:
    TUNNEL_DIR.mkdir(parents=True, exist_ok=True)
    try:
        PAUSE_FLAG.unlink()
    except FileNotFoundError:
        pass
    if tunnel_processes():
        return True
    if not TUNNEL_SCRIPT.exists():
        return False
    try:
        subprocess.Popen(
            [
                str(POWERSHELL),
                "-NoProfile",
                "-WindowStyle",
                "Hidden",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(TUNNEL_SCRIPT),
            ],
            creationflags=CREATE_NO_WINDOW,
            close_fds=True,
        )
    except OSError:
        return False
    return True


def stop_tunnel(timeout: float = 8.0) -> bool:
    TUNNEL_DIR.mkdir(parents=True, exist_ok=True)
    PAUSE_FLAG.write_text("paused by desktop app\n", encoding="utf-8")
    processes = tunnel_processes()
    pids = [
        int(item["ProcessId"])
        for item in processes
        if isinstance(item.get("ProcessId"), int)
    ]
    if pids:
        command = "Stop-Process -Id " + ",".join(str(pid) for pid in pids) + " -Force"
        try:
            _run_powershell(command)
        except (OSError, subprocess.SubprocessError):
            pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not tunnel_processes():
            return True
        time.sleep(0.25)
    return not tunnel_processes()
