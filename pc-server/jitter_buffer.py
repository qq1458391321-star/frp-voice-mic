"""Sequence-aware audio jitter buffer used by the Windows output sink."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Deque


@dataclass
class BufferedFrame:
    seq: int
    pcm: bytes
    sample_count: int
    duration_ms: float
    arrived_at: float


class JitterBuffer:
    def __init__(
        self,
        sample_rate: int = 16000,
        reorder_wait_ms: float = 25.0,
        max_buffer_ms: float = 200.0,
        target_buffer_ms: float = 60.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.reorder_wait_ms = reorder_wait_ms
        self.max_buffer_ms = max_buffer_ms
        self.target_buffer_ms = target_buffer_ms
        self._pending: dict[int, BufferedFrame] = {}
        self._ready: Deque[BufferedFrame] = deque()
        self._expected: int | None = None
        self._last_emitted: int | None = None
        self._queued_ms = 0.0
        self.dropped = 0
        self.duplicates = 0
        self.late = 0
        self.missing = 0

    @property
    def queued_ms(self) -> float:
        return self._queued_ms

    @property
    def expected_seq(self) -> int | None:
        return self._expected

    def __len__(self) -> int:
        return len(self._ready) + len(self._pending)

    def clear(self) -> None:
        self._pending.clear()
        self._ready.clear()
        self._expected = None
        self._last_emitted = None
        self._queued_ms = 0.0

    def reset_stats(self) -> None:
        self.dropped = 0
        self.duplicates = 0
        self.late = 0
        self.missing = 0

    def push(
        self, seq: int, pcm: bytes, sample_count: int, now: float | None = None
    ) -> bool:
        now = time.monotonic() if now is None else now
        if sample_count <= 0:
            return False
        if self._last_emitted is not None and seq <= self._last_emitted:
            self.late += 1
            return False
        if self._expected is not None and seq < self._expected:
            self.duplicates += 1
            return False
        if seq in self._pending:
            self.duplicates += 1
            return False
        if self._expected is None:
            self._expected = seq
        frame = BufferedFrame(
            seq=seq,
            pcm=pcm,
            sample_count=sample_count,
            duration_ms=sample_count * 1000.0 / self.sample_rate,
            arrived_at=now,
        )
        self._pending[seq] = frame
        self._queued_ms += frame.duration_ms
        self._flush_ready()
        self.enforce_backlog(now)
        return True

    def _flush_ready(self) -> None:
        if self._expected is None:
            return
        while self._expected in self._pending:
            frame = self._pending.pop(self._expected)
            self._ready.append(frame)
            self._expected += 1

    def pop(self, now: float | None = None) -> BufferedFrame | None:
        now = time.monotonic() if now is None else now
        self._flush_ready()
        if self._ready:
            return self._emit_ready()
        if self._pending:
            oldest = min(self._pending.values(), key=lambda item: item.seq)
            if (now - oldest.arrived_at) * 1000.0 >= self.reorder_wait_ms:
                if self._expected is not None and oldest.seq > self._expected:
                    self.missing += oldest.seq - self._expected
                self._expected = oldest.seq
                self._flush_ready()
                if self._ready:
                    return self._emit_ready()
        return None

    def _emit_ready(self) -> BufferedFrame:
        frame = self._ready.popleft()
        self._queued_ms = max(0.0, self._queued_ms - frame.duration_ms)
        self._last_emitted = frame.seq
        return frame

    def enforce_backlog(self, now: float | None = None) -> int:
        if self._queued_ms <= self.max_buffer_ms:
            return 0
        dropped = 0
        while self._queued_ms > self.target_buffer_ms:
            if self._ready:
                frame = self._ready.popleft()
            elif self._pending:
                seq = min(self._pending)
                frame = self._pending.pop(seq)
            else:
                break
            self._queued_ms = max(0.0, self._queued_ms - frame.duration_ms)
            self.dropped += 1
            dropped += 1
        if self._ready:
            self._expected = self._ready[0].seq
        elif self._pending:
            self._expected = min(self._pending)
        return dropped

    def stats(self) -> dict[str, float | int]:
        return {
            "queued_ms": round(self._queued_ms, 2),
            "ready": len(self._ready),
            "pending": len(self._pending),
            "dropped": self.dropped,
            "duplicates": self.duplicates,
            "late": self.late,
            "missing": self.missing,
        }
