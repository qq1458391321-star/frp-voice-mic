"""Low-latency WebSocket receiver for the frp wireless microphone."""

from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import logging
import logging.handlers
import os
import socket
import sys
import threading
import time
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from audio_sink import create_sink, list_output_devices
from codec import CODEC_ADPCM, CODEC_PCM, decode_audio_frame
from config import load_config, mask_token

log = logging.getLogger("pc-server")

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
LOG_PATH = BASE_DIR / "logs" / "pc-server.log"
STATUS_PATH = BASE_DIR / "status.json"
TUNNEL_PAUSE_FLAG = Path.home() / ".codex" / "voice-mic-tunnel" / "paused.flag"


def setup_logging(console: bool = True, level: str = "INFO") -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for handler in list(root.handlers):
        root.removeHandler(handler)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    if console and sys.stderr is not None:
        stream = logging.StreamHandler()
        stream.setFormatter(formatter)
        root.addHandler(stream)


def get_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return str(sock.getsockname()[0])
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        sock.close()


class ServerState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.connected = False
        self.remote = ""
        self.codec = ""
        self.rms = 0.0
        self.buffer_ms = 0.0
        self.sink = ""
        self.sink_ok = False
        self.requested_device = ""
        self.actual_device = ""
        self.fallback = False
        self.sink_error = ""
        self.frames = 0
        self.bytes = 0
        self.last_seq: int | None = None
        self.last_error = ""
        self.started_at: float | None = None
        self.last_frame_at: float | None = None
        self.connections = 0
        self.replaced = 0

    def update(self, **values: Any) -> None:
        with self._lock:
            for key, value in values.items():
                if hasattr(self, key):
                    setattr(self, key, value)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            connected_for = (
                int(now - self.started_at) if self.connected and self.started_at else 0
            )
            return {
                "connected": self.connected,
                "remote": self.remote,
                "codec": self.codec,
                "rms": self.rms,
                "buffer_ms": self.buffer_ms,
                "sink": self.sink,
                "sink_ok": self.sink_ok,
                "requested_device": self.requested_device,
                "actual_device": self.actual_device,
                "fallback": self.fallback,
                "sink_error": self.sink_error,
                "frames": self.frames,
                "bytes": self.bytes,
                "last_seq": self.last_seq,
                "last_error": self.last_error,
                "connected_for": connected_for,
                "connections": self.connections,
                "replaced": self.replaced,
            }


class ServerApp:
    def __init__(
        self,
        config: dict[str, Any],
        sink: Any | None = None,
        state: ServerState | None = None,
    ) -> None:
        self.config = config
        self.token = str(config.get("token", ""))
        self.host = str(config.get("host", "0.0.0.0"))
        self.port = int(config.get("port", 18765))
        self.sink = sink if sink is not None else create_sink(config)
        self.state = state or ServerState()
        sink_fields = self._sink_fields()
        self.state.update(
            **sink_fields,
            last_error=sink_fields["sink_error"],
        )
        self._server: Any | None = None
        self._active: ServerConnection | None = None
        self._conn_lock: asyncio.Lock | None = None
        self._stop_event: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._status_task: asyncio.Task[None] | None = None
        self._started = threading.Event()

    @property
    def actual_port(self) -> int:
        if self._server is not None and self._server.sockets:
            return int(self._server.sockets[0].getsockname()[1])
        return self.port

    def _request_token(self, request: Request) -> str:
        parsed = urlsplit(request.path)
        query = parse_qs(parsed.query)
        token = (query.get("token") or [""])[0]
        if token:
            return token
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return ""

    def _authorized(self, request: Request) -> bool:
        supplied = self._request_token(request)
        return bool(supplied) and hmac.compare_digest(supplied, self.token)

    def _process_request(
        self, connection: ServerConnection, request: Request
    ) -> Response | None:
        if urlsplit(request.path).path != "/ws":
            return connection.respond(HTTPStatus.NOT_FOUND, "not found")
        if not self._authorized(request):
            log.warning(
                "拒绝未授权握手: %s path=%s", connection.remote_address, request.path
            )
            return connection.respond(HTTPStatus.UNAUTHORIZED, "unauthorized")
        return None

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._conn_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._server = await serve(
            self._handler,
            self.host,
            self.port,
            process_request=self._process_request,
            compression=None,
            max_size=1 << 20,
            max_queue=8,
            ping_interval=20,
            ping_timeout=20,
            close_timeout=3,
        )
        self._started.set()
        log.info(
            "WebSocket 服务已启动 ws://%s:%d/ws (Token %s)",
            self.host,
            self.actual_port,
            mask_token(self.token),
        )
        log.info("输出声卡: %s (%s)", self.sink.device_name, "OK" if self.sink.ok else "不可用")
        self._status_task = asyncio.create_task(self._status_loop())

    async def close(self) -> None:
        if self._status_task is not None:
            self._status_task.cancel()
            try:
                await self._status_task
            except asyncio.CancelledError:
                pass
            except Exception:
                log.exception("停止状态写入失败")
            self._status_task = None
        active = self._active
        self._active = None
        if active is not None:
            try:
                await active.close(1001, "server stopping")
            except Exception:
                pass
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        try:
            await asyncio.to_thread(self.sink.stop)
        except Exception:
            log.exception("关闭输出声卡失败")
        log.info("服务已停止")

    def request_stop(self) -> None:
        if self._loop is not None and self._stop_event is not None:
            self._loop.call_soon_threadsafe(self._stop_event.set)

    def wait_started(self, timeout: float = 5.0) -> bool:
        return self._started.wait(timeout)

    def _sink_fields(self) -> dict[str, Any]:
        requested = str(
            getattr(self.sink, "requested_device", "")
            or self.config.get("device_keyword", "")
        )
        actual = str(
            getattr(self.sink, "actual_device", "") or self.sink.device_name
        )
        fallback = bool(getattr(self.sink, "fallback", False))
        error = str(getattr(self.sink, "_error", ""))
        return {
            "sink": self.sink.device_name,
            "sink_ok": bool(self.sink.ok),
            "requested_device": requested,
            "actual_device": actual,
            "fallback": fallback,
            "sink_error": error,
        }

    def _status_payload(self) -> dict[str, Any]:
        snapshot = self.state.snapshot()
        sink_fields = self._sink_fields()
        return {
            "updated_at": round(time.time(), 3),
            "pid": os.getpid(),
            "connected": snapshot["connected"],
            "remote": snapshot["remote"],
            "codec": snapshot["codec"],
            "rms": snapshot["rms"],
            "buffer_ms": round(float(snapshot["buffer_ms"]), 1),
            **sink_fields,
            "frames": snapshot["frames"],
            "paused": TUNNEL_PAUSE_FLAG.exists(),
        }

    def write_status(self) -> None:
        target = STATUS_PATH
        temp = target.with_suffix(target.suffix + ".tmp")
        try:
            temp.write_text(
                json.dumps(self._status_payload(), ensure_ascii=False),
                encoding="utf-8",
            )
            temp.replace(target)
        except OSError:
            log.debug("写入状态文件失败", exc_info=True)

    async def _status_loop(self) -> None:
        while True:
            self.write_status()
            await asyncio.sleep(1.0)

    async def _replace_active(self, ws: ServerConnection) -> None:
        assert self._conn_lock is not None
        async with self._conn_lock:
            old = self._active
            self._active = ws
            if old is not None and old is not ws:
                self.state.update(replaced=self.state.replaced + 1)
                log.info("新连接接管旧连接: %s", old.remote_address)
                try:
                    await old.close(4000, "replaced by new connection")
                except Exception:
                    pass

    async def _send_json(self, ws: ServerConnection, payload: dict[str, Any]) -> None:
        await ws.send(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))

    async def _send_status(self, ws: ServerConnection, codec: str) -> None:
        sink_fields = self._sink_fields()
        await self._send_json(
            ws,
            {
                "type": "status",
                "ok": sink_fields["sink_ok"],
                **sink_fields,
                "codec": codec,
            },
        )

    async def _handler(self, ws: ServerConnection) -> None:
        request = ws.request
        if not self._authorized(request):
            await ws.close(4001, "unauthorized")
            return
        remote = f"{ws.remote_address[0]}:{ws.remote_address[1]}"
        await self._replace_active(ws)
        self.sink.begin_stream()
        sink_fields = self._sink_fields()
        self.state.update(
            connected=True,
            remote=remote,
            codec="",
            rms=0.0,
            buffer_ms=0.0,
            **sink_fields,
            frames=0,
            bytes=0,
            last_seq=None,
            started_at=time.time(),
            last_frame_at=None,
            connections=self.state.connections + 1,
            last_error=sink_fields["sink_error"],
        )
        log.info("手机已连接: %s", remote)
        hello_done = False
        declared_codec = ""
        try:
            async for message in ws:
                if isinstance(message, str):
                    hello_done, declared_codec = await self._handle_text(
                        ws, message, hello_done, declared_codec
                    )
                else:
                    if not hello_done:
                        await ws.close(4003, "hello required")
                        break
                    await self._handle_binary(ws, message, declared_codec)
        except ConnectionClosed:
            pass
        except Exception:
            log.exception("连接处理异常: %s", remote)
            self.state.update(last_error="连接处理异常")
        finally:
            try:
                stats = self.sink.stats()
                jitter = stats.get("jitter", {})
                log.info(
                    "连接统计: frames=%s buffer=%.0fms underruns=%s underrun_ms=%.1f "
                    "missing=%s dropped=%s late=%s duplicates=%s",
                    self.state.frames,
                    float(stats.get("buffer_ms", 0.0)),
                    stats.get("underruns", 0),
                    float(stats.get("underrun_ms", 0.0)),
                    jitter.get("missing", 0),
                    jitter.get("dropped", 0),
                    jitter.get("late", 0),
                    jitter.get("duplicates", 0),
                )
            except Exception:
                log.debug("读取连接统计失败", exc_info=True)
            if self._active is ws:
                self._active = None
                self.sink.end_stream()
                self.state.update(connected=False, rms=0.0, buffer_ms=0.0)
            log.info("手机已断开: %s", remote)

    async def _handle_text(
        self,
        ws: ServerConnection,
        message: str,
        hello_done: bool,
        declared_codec: str,
    ) -> tuple[bool, str]:
        try:
            payload = json.loads(message)
        except json.JSONDecodeError:
            log.warning("忽略非法 JSON 文本帧")
            return hello_done, declared_codec
        if not isinstance(payload, dict):
            return hello_done, declared_codec
        msg_type = payload.get("type")
        if msg_type == "hello":
            codec = str(payload.get("codec", "")).lower()
            try:
                sample_rate = int(payload.get("sample_rate", 0))
                channels = int(payload.get("channels", 0))
                frame_ms = int(payload.get("frame_ms", 0))
            except (TypeError, ValueError):
                await ws.close(4002, "unsupported audio format")
                return hello_done, declared_codec
            if (
                codec not in {"adpcm", "pcm"}
                or sample_rate != 16000
                or channels != 1
                or frame_ms != 20
            ):
                log.warning(
                    "不支持的音频格式: codec=%s rate=%s ch=%s frame=%s",
                    codec,
                    sample_rate,
                    channels,
                    frame_ms,
                )
                await ws.close(4002, "unsupported audio format")
                return hello_done, declared_codec
            if not hello_done:
                self.sink.begin_stream()
            self.state.update(codec=codec)
            await self._send_status(ws, codec)
            log.info("hello: codec=%s rate=%d ch=%d frame=%dms", codec, sample_rate, channels, frame_ms)
            return True, codec
        if msg_type == "ping":
            ts = payload.get("ts")
            if not isinstance(ts, int):
                return hello_done, declared_codec
            sink_fields = self._sink_fields()
            await self._send_json(
                ws,
                {
                    "type": "pong",
                    "ts": ts,
                    "server_rms": round(float(self.sink.rms), 4),
                    "buffer_ms": int(round(float(self.sink.buffer_ms))),
                    "ok": sink_fields["sink_ok"],
                    **sink_fields,
                },
            )
            return hello_done, declared_codec
        if msg_type == "bye":
            await ws.close(1000, "bye")
            return hello_done, declared_codec
        log.debug("忽略未知文本帧: %s", payload)
        return hello_done, declared_codec

    async def _handle_binary(
        self, ws: ServerConnection, message: bytes, declared_codec: str
    ) -> None:
        try:
            frame = decode_audio_frame(message)
        except ValueError as exc:
            self.state.update(last_error=f"坏帧: {exc}")
            log.warning("坏帧: %s", exc)
            await ws.close(4004, "bad audio frame")
            return
        expected = CODEC_ADPCM if declared_codec == "adpcm" else CODEC_PCM
        if frame.codec_id != expected:
            self.state.update(last_error="编码与 hello 不一致")
            await ws.close(4004, "codec mismatch")
            return
        accepted = self.sink.push(frame.seq, frame.pcm, frame.sample_count)
        if accepted:
            frames = self.state.frames + 1
            self.state.update(
                frames=frames,
                bytes=self.state.bytes + len(frame.pcm),
                last_seq=frame.seq,
                rms=round(float(self.sink.rms), 4),
                buffer_ms=round(float(self.sink.buffer_ms), 1),
                last_frame_at=time.time(),
            )
            if frames % 500 == 0:
                stats = self.sink.stats()
                jitter = stats.get("jitter", {})
                elapsed = max(
                    0.001,
                    float(self.state.last_frame_at or time.time())
                    - float(self.state.started_at or time.time()),
                )
                log.info(
                    "音频统计: frames=%d fps=%.3f buffer=%.0fms jitter=%.0fms "
                    "pending=%.0fms inflight=%s out_chunks=%s underruns=%s underrun_ms=%.1f "
                    "missing=%s dropped=%s late=%s duplicates=%s",
                    frames,
                    frames / elapsed,
                    float(stats.get("buffer_ms", 0.0)),
                    float(stats.get("jitter_queued_ms", 0.0)),
                    float(stats.get("pending_ms", 0.0)),
                    stats.get("inflight", 0),
                    stats.get("chunks_written", 0),
                    stats.get("underruns", 0),
                    float(stats.get("underrun_ms", 0.0)),
                    jitter.get("missing", 0),
                    jitter.get("dropped", 0),
                    jitter.get("late", 0),
                    jitter.get("duplicates", 0),
                )

    async def serve_until_stopped(self) -> None:
        await self.start()
        assert self._stop_event is not None
        await self._stop_event.wait()
        await self.close()


class ServerThread:
    def __init__(self, app: ServerApp) -> None:
        self.app = app
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._error: BaseException | None = None

    @property
    def error(self) -> BaseException | None:
        return self._error

    def start(self) -> None:
        def runner() -> None:
            loop = asyncio.new_event_loop()
            self._loop = loop
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(self.app.serve_until_stopped())
            except BaseException as exc:
                self._error = exc
                log.exception("服务线程退出")
            finally:
                try:
                    loop.run_until_complete(loop.shutdown_asyncgens())
                finally:
                    loop.close()

        self._thread = threading.Thread(target=runner, name="ws-server", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self.app.request_stop()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())


def print_banner(config: dict[str, Any], app: ServerApp) -> None:
    lan_ip = get_lan_ip()
    print("=" * 64)
    print("frp 无线麦 PC 接收端")
    print(f"Token      : {config['token']}")
    print(f"监听       : {config['host']}:{app.actual_port}")
    print(f"本机入口   : ws://127.0.0.1:{app.actual_port}/ws?token={config['token']}")
    print(f"局域网入口 : ws://{lan_ip}:{app.actual_port}/ws?token={config['token']}")
    print(f"输出声卡   : {app.sink.device_name} ({'OK' if app.sink.ok else '不可用'})")
    print("=" * 64)


async def _headless_loop(app: ServerApp, status_interval: float) -> None:
    await app.start()
    print_banner(app.config, app)
    assert app._stop_event is not None
    try:
        while not app._stop_event.is_set():
            try:
                await asyncio.wait_for(app._stop_event.wait(), timeout=status_interval)
            except asyncio.TimeoutError:
                snap = app.state.snapshot()
                if snap["connected"]:
                    print(
                        f"[{time.strftime('%H:%M:%S')}] {snap['remote']} "
                        f"{snap['codec'] or '-'} rms={snap['rms']:.3f} "
                        f"buffer={snap['buffer_ms']:.0f}ms frames={snap['frames']}"
                    )
                else:
                    print(f"[{time.strftime('%H:%M:%S')}] 等待手机连接...")
    finally:
        await app.close()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="frp wireless microphone PC receiver")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--device", default=None, help="输出设备名关键词")
    parser.add_argument("--gain", type=float, default=None)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--list-devices", action="store_true")
    parser.add_argument("--status-interval", type=float, default=3.0)
    parser.add_argument("--log-level", default="INFO")
    return parser


def load_and_override(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    if args.host is not None:
        config["host"] = args.host
    if args.port is not None:
        config["port"] = args.port
    if args.device is not None:
        config["device_keyword"] = args.device
    if args.gain is not None:
        config["gain"] = args.gain
    return config


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.list_devices:
        for item in list_output_devices():
            print(f'{item["index"]}: {item["name"]}')
        return 0
    setup_logging(console=True, level=args.log_level)
    config = load_and_override(args)
    app = ServerApp(config)
    try:
        asyncio.run(_headless_loop(app, args.status_interval))
    except KeyboardInterrupt:
        log.info("收到 Ctrl+C，正在退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
