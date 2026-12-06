"""Loopback sender used to verify the PC receiver and CABLE routing."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import math
import sys
import time
from array import array
from ctypes import wintypes
from pathlib import Path
from typing import Any

import websockets
from websockets.exceptions import InvalidStatus

from codec import encode_adpcm_frame, encode_pcm_frame
from config import load_config

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
SAMPLE_RATE = 16000
FRAME_SAMPLES = 320


class CableCapture:
    def __init__(self, keyword: str = "CABLE Output", seconds: float = 10.0) -> None:
        self.keyword = keyword
        self.seconds = seconds
        self._winmm = ctypes.WinDLL("winmm")
        self._handle = ctypes.c_void_p()
        self._header: Any = None
        self._buffer: Any = None
        self._device_id: int | None = None
        self._setup_functions()

    def _setup_functions(self) -> None:
        from audio_sink import WAVEFORMATEX, WAVEHDR, WAVEINCAPSW

        self._fmt_type = WAVEFORMATEX
        self._hdr_type = WAVEHDR
        self._caps_type = WAVEINCAPSW
        winmm = self._winmm
        winmm.waveInGetNumDevs.restype = wintypes.UINT
        winmm.waveInGetDevCapsW.argtypes = [
            ctypes.c_size_t, ctypes.POINTER(WAVEINCAPSW), wintypes.UINT
        ]
        winmm.waveInOpen.argtypes = [
            ctypes.POINTER(ctypes.c_void_p),
            wintypes.UINT,
            ctypes.POINTER(WAVEFORMATEX),
            ctypes.c_size_t,
            ctypes.c_size_t,
            wintypes.DWORD,
        ]
        winmm.waveInPrepareHeader.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT
        ]
        winmm.waveInAddBuffer.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT
        ]
        winmm.waveInStart.argtypes = [ctypes.c_void_p]
        winmm.waveInStop.argtypes = [ctypes.c_void_p]
        winmm.waveInReset.argtypes = [ctypes.c_void_p]
        winmm.waveInUnprepareHeader.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT
        ]
        winmm.waveInClose.argtypes = [ctypes.c_void_p]

    def start(self) -> bool:
        count = int(self._winmm.waveInGetNumDevs())
        for index in range(count):
            caps = self._caps_type()
            self._winmm.waveInGetDevCapsW(
                ctypes.c_size_t(index), ctypes.byref(caps), ctypes.sizeof(caps)
            )
            if self.keyword.casefold() in caps.szPname.casefold():
                self._device_id = index
                break
        if self._device_id is None:
            print(f"[capture] 未找到录音设备 {self.keyword!r}")
            return False
        fmt = self._fmt_type(1, 2, 48000, 48000 * 4, 4, 16, 0)
        rc = self._winmm.waveInOpen(
            ctypes.byref(self._handle),
            self._device_id,
            ctypes.byref(fmt),
            0,
            0,
            0,
        )
        if rc != 0:
            print(f"[capture] waveInOpen 失败: {rc}")
            return False
        size = int(48000 * 4 * self.seconds)
        self._buffer = ctypes.create_string_buffer(size)
        self._header = self._hdr_type()
        self._header.lpData = ctypes.cast(self._buffer, ctypes.c_void_p)
        self._header.dwBufferLength = size
        self._winmm.waveInPrepareHeader(
            self._handle, ctypes.byref(self._header), ctypes.sizeof(self._header)
        )
        self._winmm.waveInAddBuffer(
            self._handle, ctypes.byref(self._header), ctypes.sizeof(self._header)
        )
        rc = self._winmm.waveInStart(self._handle)
        if rc != 0:
            print(f"[capture] waveInStart 失败: {rc}")
            return False
        print(f"[capture] 正在录制 {self.keyword} ({self.seconds:.0f}s)")
        return True

    def stop(self) -> float:
        if not self._handle or self._header is None:
            return 0.0
        self._winmm.waveInStop(self._handle)
        self._winmm.waveInReset(self._handle)
        time.sleep(0.1)
        recorded = int(self._header.dwBytesRecorded)
        data = bytes(self._buffer.raw[:recorded])
        rms = 0.0
        if data:
            samples = array("h")
            samples.frombytes(data)
            if samples:
                total = sum(value * value for value in samples)
                rms = math.sqrt(total / len(samples)) / 32768.0
        self._winmm.waveInUnprepareHeader(
            self._handle, ctypes.byref(self._header), ctypes.sizeof(self._header)
        )
        self._winmm.waveInClose(self._handle)
        self._handle = ctypes.c_void_p()
        print(f"[capture] 录到 {recorded} 字节，RMS={rms:.4f}")
        return rms


def sine_frame(phase: float, amplitude: float = 0.35) -> tuple[list[int], float]:
    samples = []
    step = 2.0 * math.pi * 440.0 / SAMPLE_RATE
    for _ in range(FRAME_SAMPLES):
        samples.append(int(32767 * amplitude * math.sin(phase)))
        phase += step
    return samples, phase


async def recv_json(ws: Any, timeout: float = 3.0) -> dict[str, Any]:
    raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
    if isinstance(raw, bytes):
        raise RuntimeError("expected JSON text frame")
    return json.loads(raw)


async def send_phase(
    ws: Any,
    codec: str,
    seconds: float,
    seq_start: int,
    phase: float,
) -> tuple[int, list[float], dict[str, Any]]:
    await ws.send(
        json.dumps(
            {
                "type": "hello",
                "codec": codec,
                "sample_rate": SAMPLE_RATE,
                "channels": 1,
                "frame_ms": 20,
            }
        )
    )
    status = await recv_json(ws)
    print(f"[{codec}] status: {status}")
    frames = int(round(seconds * 50))
    seq = seq_start
    rtts: list[float] = []
    last_pong: dict[str, Any] = {}
    start = time.monotonic()
    for index in range(frames):
        samples, phase = sine_frame(phase)
        if codec == "adpcm":
            frame = encode_adpcm_frame(samples, seq=seq)
        else:
            frame = encode_pcm_frame(samples, seq=seq)
        await ws.send(frame)
        seq += 1
        if index % 10 == 9:
            ts = int(time.time() * 1000)
            sent_at = time.perf_counter()
            await ws.send(json.dumps({"type": "ping", "ts": ts}))
            while True:
                message = await recv_json(ws)
                if message.get("type") == "pong":
                    last_pong = message
                    break
            rtts.append((time.perf_counter() - sent_at) * 1000.0)
        target = start + (index + 1) * 0.02
        await asyncio.sleep(max(0.0, target - time.monotonic()))
    elapsed = time.monotonic() - start
    print(
        f"[{codec}] {frames} 帧 / {elapsed:.2f}s, "
        f"RTT avg={sum(rtts)/max(1,len(rtts)):.1f}ms "
        f"max={max(rtts) if rtts else 0:.1f}ms"
    )
    if last_pong:
        print(
            f"[{codec}] server_rms={last_pong.get('server_rms')} "
            f"buffer_ms={last_pong.get('buffer_ms')} sink={last_pong.get('sink')}"
        )
    return seq, phase, last_pong


async def run(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    token = args.token or str(config["token"])
    port = int(config.get("port", 18765))
    uri = args.url or f"ws://127.0.0.1:{port}/ws?token={token}"
    headers = {"Authorization": f"Bearer {token}"}
    print(f"连接 {uri}")
    capture = None
    if args.capture:
        capture = CableCapture(seconds=max(4.0, args.seconds * 2 + 2))
        capture.start()
    try:
        async with websockets.connect(
            uri,
            additional_headers=headers,
            compression=None,
            max_size=None,
            open_timeout=5,
        ) as ws:
            codecs = ["adpcm", "pcm"] if args.codec == "both" else [args.codec]
            seq = 0
            phase = 0.0
            for codec in codecs:
                seq, phase, _ = await send_phase(
                    ws, codec, args.seconds, seq, phase
                )
            await ws.send(json.dumps({"type": "bye"}))
    except InvalidStatus as exc:
        print(f"鉴权失败: HTTP {exc.response.status_code}")
        return 2
    except Exception as exc:
        print(f"测试失败: {type(exc).__name__}: {exc}")
        return 1
    finally:
        if capture is not None:
            rms = capture.stop()
            if rms < 0.01:
                print("[capture] 警告：录到的声音过小，检查 CABLE 路由")
            else:
                print("[capture] 虚拟声卡回环有效")
    print("测试完成")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="frp wireless microphone loopback client")
    parser.add_argument("--url", default=None)
    parser.add_argument("--token", default=None)
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    parser.add_argument("--codec", choices=["adpcm", "pcm", "both"], default="both")
    parser.add_argument("--seconds", type=float, default=2.0)
    parser.add_argument("--capture", action="store_true", help="同时录 CABLE Output 验证回环")
    return parser


if __name__ == "__main__":
    sys.exit(asyncio.run(run(build_parser().parse_args())))
