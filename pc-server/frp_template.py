"""frpc.toml template shown by the HUD and README."""

from __future__ import annotations


def frpc_config_text(local_port: int = 18765, remote_port: int | None = None) -> str:
    remote = local_port if remote_port is None else remote_port
    return f"""serverAddr = "你的frps公网IP"
serverPort = 7000
auth.method = "token"
auth.token = "你的frps_token"

[[proxies]]
name = "voice-mic"
type = "tcp"
localIP = "127.0.0.1"
localPort = {local_port}
remotePort = {remote}
transport.useEncryption = true
transport.useCompression = false
"""
