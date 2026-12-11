"""Windows waveOut audio sink implemented with ctypes only.

The sink keeps a small number of 20 ms buffers in the waveOut queue.  A
sequence-aware jitter buffer absorbs network jitter, drops old audio when the
backlog exceeds the configured ceiling, and pads underruns with silence.
"""

from __future__ import annotations

import ctypes
import logging
import math
import threading
import time
from array import array
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

from codec import pcm_rms
from jitter_buffer import JitterBuffer

log = logging.getLogger(__name__)

winmm = ctypes.WinDLL("winmm")

WAVE_FORMAT_PCM = 1
CALLBACK_NULL = 0
WHDR_DONE = 0x00000001
WAVE_MAPPER = (1 << (8 * ctypes.sizeof(ctypes.c_void_p))) - 1
MMSYSERR_NOERROR = 0
DEVICE_RETRY_COUNT = 6
DEVICE_RETRY_INTERVAL_MS = 750


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class WAVEOUTCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
        ("dwSupport", wintypes.DWORD),
    ]


class WAVEINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
    ]


class WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_void_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_size_t),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_size_t),
    ]


winmm.waveOutGetNumDevs.argtypes = []
winmm.waveOutGetNumDevs.restype = wintypes.UINT
winmm.waveOutGetDevCapsW.argtypes = [
    ctypes.c_size_t, ctypes.POINTER(WAVEOUTCAPSW), wintypes.UINT
]
winmm.waveOutGetDevCapsW.restype = wintypes.UINT
winmm.waveOutOpen.argtypes = [
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.UINT,
    ctypes.POINTER(WAVEFORMATEX),
    ctypes.c_size_t,
    ctypes.c_size_t,
    wintypes.DWORD,
]
winmm.waveOutOpen.restype = wintypes.UINT
winmm.waveOutPrepareHeader.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT
]
winmm.waveOutPrepareHeader.restype = wintypes.UINT
winmm.waveOutUnprepareHeader.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT
]
winmm.waveOutUnprepareHeader.restype = wintypes.UINT
winmm.waveOutWrite.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT
]
winmm.waveOutWrite.restype = wintypes.UINT
winmm.waveOutReset.argtypes = [ctypes.c_void_p]
winmm.waveOutReset.restype = wintypes.UINT
winmm.waveOutClose.argtypes = [ctypes.c_void_p]
winmm.waveOutClose.restype = wintypes.UINT
winmm.waveOutGetErrorTextW.argtypes = [
    wintypes.UINT, wintypes.LPWSTR, wintypes.UINT
]
winmm.waveOutGetErrorTextW.restype = wintypes.UINT


class AudioSinkError(RuntimeError):
    pass


def _mm_error(code: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    if winmm.waveOutGetErrorTextW(code, buffer, len(buffer)) == MMSYSERR_NOERROR:
        return f"{code}: {buffer.value}"
    return str(code)


@dataclass(frozen=True)
class OutputRoute:
    device_id: int
    device_name: str
    requested_device: str
    fallback: bool
    ok: bool
    error: str
    available_devices: tuple[str, ...] = ()


def list_output_devices() -> list[dict[str, Any]]:
    devices: list[dict[str, Any]] = []
    count = int(winmm.waveOutGetNumDevs())
    for index in range(count):
        caps = WAVEOUTCAPSW()
        rc = winmm.waveOutGetDevCapsW(
            ctypes.c_size_t(index), ctypes.byref(caps), ctypes.sizeof(caps)
        )
        if rc != MMSYSERR_NOERROR:
            continue
        devices.append(
            {
                "index": index,
                "name": caps.szPname,
                "channels": int(caps.wChannels),
            }
        )
    return devices


def resolve_output_route(
    device_keyword: str,
    *,
    fallback_to_default: bool = False,
    retry_count: int = DEVICE_RETRY_COUNT,
    retry_interval_ms: int = DEVICE_RETRY_INTERVAL_MS,
) -> OutputRoute:
    requested = str(device_keyword)
    attempts = max(0, int(retry_count)) + 1
    interval_s = max(0.0, float(retry_interval_ms) / 1000.0)
    devices: list[dict[str, Any]] = []

    for attempt in range(1, attempts + 1):
        devices = list_output_devices()
        match = next(
            (
                item
                for item in devices
                if requested and requested.casefold() in item["name"].casefold()
            ),
            None,
        )
        if match is not None:
            if attempt > 1:
                log.info(
                    "输出设备 %r 在第 %d/%d 次枚举后就绪: %s",
                    requested,
                    attempt,
                    attempts,
                    match["name"],
                )
            return OutputRoute(
                device_id=int(match["index"]),
                device_name=str(match["name"]),
                requested_device=requested,
                fallback=False,
                ok=True,
                error="",
                available_devices=tuple(str(item["name"]) for item in devices),
            )
        if attempt < attempts:
            log.warning(
                "未找到目标输出设备 %r（第 %d/%d 次），%.2f 秒后重试",
                requested,
                attempt,
                attempts,
                interval_s,
            )
            if interval_s > 0:
                time.sleep(interval_s)

    available = tuple(str(item["name"]) for item in devices)
    message = (
        f"未找到目标输出设备 {requested!r}；可用输出设备: "
        + (", ".join(available) if available else "无")
    )
    if fallback_to_default:
        message += "；已明确回退到默认输出设备，但不会视为目标声卡就绪"
        log.warning(message)
        return OutputRoute(
            device_id=int(WAVE_MAPPER),
            device_name="默认输出设备 (WAVE_MAPPER)",
            requested_device=requested,
            fallback=True,
            ok=False,
            error=message,
            available_devices=available,
        )

    log.error(message)
    raise AudioSinkError(message)


def _open_wave_out(device_id: int, rate: int, channels: int) -> ctypes.c_void_p:
    fmt = WAVEFORMATEX(
        wFormatTag=WAVE_FORMAT_PCM,
        nChannels=channels,
        nSamplesPerSec=rate,
        nAvgBytesPerSec=rate * channels * 2,
        nBlockAlign=channels * 2,
        wBitsPerSample=16,
        cbSize=0,
    )
    handle = ctypes.c_void_p()
    rc = winmm.waveOutOpen(
        ctypes.byref(handle),
        wintypes.UINT(device_id & 0xFFFFFFFF),
        ctypes.byref(fmt),
        0,
        0,
        CALLBACK_NULL,
    )
    if rc != MMSYSERR_NOERROR:
        raise AudioSinkError(f"waveOutOpen failed for {rate}Hz/{channels}ch: {_mm_error(rc)}")
    return handle


class AudioSink:
    ok = False

    def __init__(
        self,
        device_keyword: str = "CABLE Input",
        sample_rate: int = 48000,
        channels: int = 2,
        gain: float = 1.0,
        target_buffer_ms: int = 60,
        max_buffer_ms: int = 200,
        reorder_wait_ms: int = 25,
        fallback_to_default: bool = False,
        device_retry_count: int = DEVICE_RETRY_COUNT,
        device_retry_interval_ms: int = DEVICE_RETRY_INTERVAL_MS,
    ) -> None:
        self.requested_keyword = device_keyword
        self.requested_device = device_keyword
        self.actual_device = ""
        self.fallback = False
        self.gain = max(0.0, min(8.0, float(gain)))
        self.target_buffer_ms = int(target_buffer_ms)
        self.max_buffer_ms = int(max_buffer_ms)
        self._lock = threading.RLock()
        self._jitter = JitterBuffer(
            sample_rate=16000,
            reorder_wait_ms=reorder_wait_ms,
            max_buffer_ms=max_buffer_ms,
            target_buffer_ms=target_buffer_ms,
        )
        self._pending = bytearray()
        self._active = False
        self._running = False
        self._last_push = 0.0
        self._rms = 0.0
        self._frames = 0
        self._bytes = 0
        self._underruns = 0
        self._underrun_ms = 0.0
        self._chunks_written = 0
        self._error = ""
        self._inflight: list[WAVEHDR] = []
        self._pool: list[tuple[ctypes.Array, WAVEHDR]] = []
        self._handle: ctypes.c_void_p | None = None
        self._thread: threading.Thread | None = None

        route = resolve_output_route(
            device_keyword,
            fallback_to_default=fallback_to_default,
            retry_count=device_retry_count,
            retry_interval_ms=device_retry_interval_ms,
        )
        self.device_id = route.device_id
        self.device_name = route.device_name
        self.actual_device = route.device_name
        self.fallback = route.fallback
        self.ok = route.ok
        self._error = route.error
        if self.fallback:
            log.warning(
                "输出声卡处于异常回退: requested=%r actual=%r",
                self.requested_device,
                self.actual_device,
            )

        candidates: list[tuple[int, int]] = []
        for candidate in (
            (int(sample_rate), int(channels)),
            (int(sample_rate), 1 if channels == 2 else 2),
            (48000, 2),
            (48000, 1),
            (44100, 2),
            (44100, 1),
        ):
            if candidate not in candidates:
                candidates.append(candidate)

        last_error: Exception | None = None
        for rate, ch in candidates:
            try:
                self._handle = _open_wave_out(self.device_id, rate, ch)
                self.sample_rate = rate
                self.channels = ch
                break
            except AudioSinkError as exc:
                last_error = exc
        if self._handle is None:
            raise AudioSinkError(f"无法打开输出设备 {self.device_name}: {last_error}")

        self.period_samples = max(1, self.sample_rate // 50)
        self.period_ms = self.period_samples * 1000.0 / self.sample_rate
        self.buffer_bytes = self.period_samples * self.channels * 2
        self._pool_size = max(6, int(math.ceil(max_buffer_ms / self.period_ms)) + 2)
        for _ in range(self._pool_size):
            data = ctypes.create_string_buffer(self.buffer_bytes)
            header = WAVEHDR()
            header.lpData = ctypes.cast(data, ctypes.c_void_p)
            header.dwBufferLength = self.buffer_bytes
            header.dwFlags = 0
            rc = winmm.waveOutPrepareHeader(
                self._handle, ctypes.byref(header), ctypes.sizeof(header)
            )
            if rc != MMSYSERR_NOERROR:
                self._close_handle()
                raise AudioSinkError(f"waveOutPrepareHeader failed: {_mm_error(rc)}")
            self._pool.append((data, header))

        self._running = True
        self._thread = threading.Thread(
            target=self._writer_loop, name="waveOut-writer", daemon=True
        )
        self._thread.start()
        log.info(
            "输出声卡已打开: %s, %d Hz, %d ch, 周期 %.1f ms",
            self.device_name,
            self.sample_rate,
            self.channels,
            self.period_ms,
        )

    def _close_handle(self) -> None:
        if self._handle is not None:
            try:
                winmm.waveOutClose(self._handle)
            except Exception:
                pass
            self._handle = None

    def _reclaim_locked(self) -> None:
        if not self._inflight:
            return
        self._inflight = [
            header for header in self._inflight if not (header.dwFlags & WHDR_DONE)
        ]

    def _free_header_locked(self) -> WAVEHDR | None:
        busy = {id(header) for header in self._inflight}
        for _data, header in self._pool:
            if id(header) not in busy:
                return header
        return None

    def _take_chunk_locked(self) -> bytes | None:
        base_need = max(1, int(round(16000 * self.period_ms / 1000.0))) * 2
        need = base_need
        while len(self._pending) < need:
            frame = self._jitter.pop()
            if frame is None:
                break
            self._pending.extend(frame.pcm)
        if len(self._pending) >= need:
            chunk = bytes(self._pending[:need])
            del self._pending[:need]
            return chunk
        if not self._active:
            return None
        missing_bytes = need - len(self._pending)
        self._underruns += 1
        self._underrun_ms += (missing_bytes // 2) * 1000.0 / 16000.0
        chunk = bytes(self._pending) + b"\x00" * (need - len(self._pending))
        self._pending.clear()
        return chunk

    def _convert(self, pcm_mono: bytes, out_samples: int | None = None) -> bytes:
        samples = array("h")
        samples.frombytes(pcm_mono)
        if samples.itemsize != 2:
            raise AudioSinkError("unexpected sample size")
        if self.gain != 1.0:
            for index, value in enumerate(samples):
                value = int(value * self.gain)
                samples[index] = 32767 if value > 32767 else (-32768 if value < -32768 else value)
        input_rate = 16000
        if self.sample_rate != input_rate and samples:
            ratio = self.sample_rate / input_rate
            out_len = (
                out_samples
                if out_samples is not None
                else max(1, int(round(len(samples) * ratio)))
            )
            step = len(samples) / out_len
            last = len(samples) - 1
            resampled = array("h", bytes(out_len * 2))
            for out_index in range(out_len):
                pos = out_index * step
                left = int(pos)
                frac = pos - left
                if left >= last:
                    value = samples[last]
                else:
                    value = samples[left] + (samples[left + 1] - samples[left]) * frac
                resampled[out_index] = int(value)
            samples = resampled
        if self.channels == 1:
            return samples.tobytes()
        stereo = array("h", bytes(len(samples) * self.channels * 2))
        for index, value in enumerate(samples):
            base = index * self.channels
            for channel in range(self.channels):
                stereo[base + channel] = value
        return stereo.tobytes()

    def _write_locked(self, header: WAVEHDR, payload: bytes) -> bool:
        if len(payload) != self.buffer_bytes:
            payload = payload[: self.buffer_bytes].ljust(self.buffer_bytes, b"\x00")
        ctypes.memmove(header.lpData, payload, self.buffer_bytes)
        header.dwBufferLength = self.buffer_bytes
        header.dwFlags &= ~WHDR_DONE
        rc = winmm.waveOutWrite(
            self._handle, ctypes.byref(header), ctypes.sizeof(header)
        )
        if rc != MMSYSERR_NOERROR:
            self._error = f"waveOutWrite failed: {_mm_error(rc)}"
            self.ok = False
            log.error(self._error)
            return False
        self._inflight.append(header)
        self._chunks_written += 1
        return True

    def _writer_loop(self) -> None:
        while self._running:
            try:
                wrote = False
                with self._lock:
                    if self._handle is None:
                        break
                    self._reclaim_locked()
                    now = time.monotonic()
                    if self._active:
                        self._jitter.enforce_backlog(now)
                        if (
                            not self._inflight
                            and not self._jitter
                            and not self._pending
                            and now - self._last_push > 1.5
                        ):
                            self._active = False
                        device_ms = (
                            (len(self._pending) / 2.0) * 1000.0 / 16000.0
                            + len(self._inflight) * self.period_ms
                        )
                        while device_ms < self.target_buffer_ms:
                            header = self._free_header_locked()
                            if header is None:
                                break
                            chunk = self._take_chunk_locked()
                            if chunk is None:
                                break
                            if not self._write_locked(
                                header, self._convert(chunk, self.period_samples)
                            ):
                                break
                            device_ms += self.period_ms
                            wrote = True
                if not wrote:
                    time.sleep(0.004)
            except Exception as exc:
                self._error = f"writer loop failed: {exc}"
                self.ok = False
                log.exception("waveOut writer loop failed")
                break

    def begin_stream(self) -> None:
        with self._lock:
            if self._handle is not None and self._inflight:
                winmm.waveOutReset(self._handle)
                self._inflight.clear()
            self._jitter.clear()
            self._jitter.reset_stats()
            self._pending.clear()
            self._active = False
            self._last_push = time.monotonic()
            self._rms = 0.0
            self._underruns = 0
            self._underrun_ms = 0.0
            self._chunks_written = 0

    def end_stream(self) -> None:
        with self._lock:
            self._active = False
            self._jitter.clear()
            self._pending.clear()
            self._rms = 0.0

    def push(self, seq: int, pcm: bytes, sample_count: int) -> bool:
        with self._lock:
            if not self._running:
                return False
            accepted = self._jitter.push(seq, pcm, sample_count)
            if accepted:
                self._active = True
                self._last_push = time.monotonic()
                self._rms = pcm_rms(pcm)
                self._frames += 1
                self._bytes += len(pcm)
            return accepted

    @property
    def buffer_ms(self) -> float:
        with self._lock:
            pending_ms = (len(self._pending) / 2.0) * 1000.0 / 16000.0
            return self._jitter.queued_ms + pending_ms + len(self._inflight) * self.period_ms

    @property
    def rms(self) -> float:
        with self._lock:
            return self._rms

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": self.ok,
                "device": self.device_name,
                "requested_device": self.requested_device,
                "actual_device": self.actual_device,
                "fallback": self.fallback,
                "sample_rate": self.sample_rate,
                "channels": self.channels,
                "gain": self.gain,
                "buffer_ms": round(self.buffer_ms, 1),
                "rms": round(self._rms, 4),
                "active": self._active,
                "frames": self._frames,
                "bytes": self._bytes,
                "underruns": self._underruns,
                "underrun_ms": round(self._underrun_ms, 1),
                "chunks_written": self._chunks_written,
                "inflight": len(self._inflight),
                "jitter_queued_ms": round(self._jitter.queued_ms, 1),
                "pending_ms": round(
                    (len(self._pending) / 2.0) * 1000.0 / 16000.0, 1
                ),
                "error": self._error,
                "jitter": self._jitter.stats(),
            }

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        with self._lock:
            if self._handle is not None:
                winmm.waveOutReset(self._handle)
                time.sleep(0.05)
                for _data, header in self._pool:
                    winmm.waveOutUnprepareHeader(
                        self._handle, ctypes.byref(header), ctypes.sizeof(header)
                    )
                self._pool.clear()
                self._inflight.clear()
                self._close_handle()
        log.info("输出声卡已关闭")

    def __del__(self) -> None:
        try:
            self.stop()
        except Exception:
            pass


class NullSink:
    ok = False

    def __init__(
        self,
        error: str = "未找到输出设备",
        *,
        requested_device: str = "",
        fallback: bool = False,
    ) -> None:
        self.device_name = "未找到输出设备"
        self.requested_device = requested_device
        self.actual_device = self.device_name
        self.fallback = fallback
        self.sample_rate = 16000
        self.channels = 2
        self.gain = 1.0
        self._error = error
        self._rms = 0.0
        self._frames = 0
        self._bytes = 0

    def begin_stream(self) -> None:
        self._rms = 0.0

    def end_stream(self) -> None:
        self._rms = 0.0

    def push(self, seq: int, pcm: bytes, sample_count: int) -> bool:
        self._rms = pcm_rms(pcm)
        self._frames += 1
        self._bytes += len(pcm)
        return True

    @property
    def buffer_ms(self) -> float:
        return 0.0

    @property
    def rms(self) -> float:
        return self._rms

    def stats(self) -> dict[str, Any]:
        return {
            "ok": False,
            "device": self.device_name,
            "requested_device": self.requested_device,
            "actual_device": self.actual_device,
            "fallback": self.fallback,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "gain": self.gain,
            "buffer_ms": 0.0,
            "rms": round(self._rms, 4),
            "active": False,
            "frames": self._frames,
            "bytes": self._bytes,
            "underruns": 0,
            "underrun_ms": 0.0,
            "error": self._error,
            "jitter": {},
        }

    def stop(self) -> None:
        return


def create_sink(config: dict[str, Any]) -> AudioSink | NullSink:
    device_keyword = str(config.get("device_keyword", "CABLE Input"))
    fallback_to_default = bool(config.get("fallback_to_default", False))
    try:
        return AudioSink(
            device_keyword=device_keyword,
            sample_rate=int(config.get("output_sample_rate", 48000)),
            channels=int(config.get("output_channels", 2)),
            gain=float(config.get("gain", 1.0)),
            target_buffer_ms=int(config.get("target_buffer_ms", 120)),
            max_buffer_ms=int(config.get("max_buffer_ms", 400)),
            reorder_wait_ms=int(config.get("reorder_wait_ms", 0)),
            fallback_to_default=fallback_to_default,
            device_retry_count=int(
                config.get("device_retry_count", DEVICE_RETRY_COUNT)
            ),
            device_retry_interval_ms=int(
                config.get("device_retry_interval_ms", DEVICE_RETRY_INTERVAL_MS)
            ),
        )
    except Exception as exc:
        log.error("输出声卡初始化失败: %s", exc)
        return NullSink(
            str(exc),
            requested_device=device_keyword,
            fallback=fallback_to_default,
        )
