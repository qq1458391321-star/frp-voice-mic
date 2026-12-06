"""Binary audio frame codec shared with the Android sender.

Frame layout (little endian)::

    magic:u8 | codec_id:u8 | seq:u32 | sample_count:u32 | payload

codec_id 0x01 is PCM16LE. codec_id 0x02 is a self-contained IMA-ADPCM
block whose first sample is stored in the block header.
"""

from __future__ import annotations

import math
import struct
import sys
from array import array
from dataclasses import dataclass
from typing import Sequence

MAGIC = 0xA1
CODEC_PCM = 0x01
CODEC_ADPCM = 0x02
HEADER_SIZE = 10
HEADER_STRUCT = struct.Struct("<BBII")
ADPCM_HEADER_STRUCT = struct.Struct("<hBB")

INDEX_TABLE = (-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8)
STEP_TABLE = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31,
    34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143,
    157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544,
    598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878,
    2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894,
    6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818,
    18500, 20350, 22385, 24623, 27086, 29794, 32767,
)


@dataclass(frozen=True)
class AudioFrame:
    codec_id: int
    seq: int
    sample_count: int
    pcm: bytes


def _clamp_i16(value: int) -> int:
    if value > 32767:
        return 32767
    if value < -32768:
        return -32768
    return int(value)


def _clamp_index(value: int) -> int:
    if value < 0:
        return 0
    if value > 88:
        return 88
    return int(value)


def _decode_nibble(predictor: int, index: int, code: int) -> tuple[int, int]:
    step = STEP_TABLE[index]
    diffq = step >> 3
    if code & 4:
        diffq += step
    if code & 2:
        diffq += step >> 1
    if code & 1:
        diffq += step >> 2
    predictor = predictor - diffq if code & 8 else predictor + diffq
    predictor = _clamp_i16(predictor)
    index = _clamp_index(index + INDEX_TABLE[code])
    return predictor, index


def _pcm_to_samples(pcm: bytes) -> array:
    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def _samples_to_pcm(samples: Sequence[int]) -> bytes:
    out = array("h", (int(sample) for sample in samples))
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def pcm_rms(pcm: bytes) -> float:
    if not pcm:
        return 0.0
    samples = _pcm_to_samples(pcm)
    if not samples:
        return 0.0
    total = 0
    for sample in samples:
        total += sample * sample
    return min(1.0, math.sqrt(total / len(samples)) / 32768.0)


def decode_adpcm_payload(payload: bytes, sample_count: int) -> bytes:
    if sample_count <= 0:
        raise ValueError("sample_count must be positive")
    expected = ADPCM_HEADER_STRUCT.size + (sample_count - 1 + 1) // 2
    if len(payload) != expected:
        raise ValueError(
            f"ADPCM payload length {len(payload)} != expected {expected}"
        )
    predictor, index, _reserved = ADPCM_HEADER_STRUCT.unpack_from(payload, 0)
    index = _clamp_index(index)
    predictor = _clamp_i16(predictor)
    samples = array("h", [predictor])
    data = payload[ADPCM_HEADER_STRUCT.size:]
    remaining = sample_count - 1
    for byte in data:
        if remaining <= 0:
            break
        predictor, index = _decode_nibble(predictor, index, byte & 0x0F)
        samples.append(predictor)
        remaining -= 1
        if remaining <= 0:
            break
        predictor, index = _decode_nibble(predictor, index, (byte >> 4) & 0x0F)
        samples.append(predictor)
        remaining -= 1
    return _samples_to_pcm(samples)


def decode_audio_frame(data: bytes) -> AudioFrame:
    if len(data) < HEADER_SIZE:
        raise ValueError(f"frame too short: {len(data)} < {HEADER_SIZE}")
    magic, codec_id, seq, sample_count = HEADER_STRUCT.unpack_from(data, 0)
    if magic != MAGIC:
        raise ValueError(f"bad magic 0x{magic:02X}, expected 0x{MAGIC:02X}")
    if sample_count <= 0 or sample_count > 48000:
        raise ValueError(f"invalid sample_count {sample_count}")
    payload = data[HEADER_SIZE:]
    if codec_id == CODEC_PCM:
        expected = sample_count * 2
        if len(payload) != expected:
            raise ValueError(
                f"PCM payload length {len(payload)} != expected {expected}"
            )
        pcm = bytes(payload)
    elif codec_id == CODEC_ADPCM:
        pcm = decode_adpcm_payload(payload, sample_count)
    else:
        raise ValueError(f"unsupported codec_id 0x{codec_id:02X}")
    return AudioFrame(codec_id=codec_id, seq=seq, sample_count=sample_count, pcm=pcm)


def _encode_with_index(
    samples: Sequence[int], initial_index: int
) -> tuple[bytes, float]:
    if not samples:
        raise ValueError("samples must not be empty")
    predictor = _clamp_i16(int(samples[0]))
    index = _clamp_index(initial_index)
    out = bytearray(ADPCM_HEADER_STRUCT.pack(predictor, index, 0))
    nibbles: list[int] = []
    error = 0.0
    for sample in samples[1:]:
        step = STEP_TABLE[index]
        diff = int(sample) - predictor
        code = 8 if diff < 0 else 0
        diff = abs(diff)
        diffq = step >> 3
        if diff >= step:
            code |= 4
            diff -= step
            diffq += step
        half = step >> 1
        if diff >= half:
            code |= 2
            diff -= half
            diffq += half
        quarter = step >> 2
        if diff >= quarter:
            code |= 1
            diffq += quarter
        if code & 8:
            predictor -= diffq
        else:
            predictor += diffq
        predictor = _clamp_i16(predictor)
        index = _clamp_index(index + INDEX_TABLE[code])
        delta = int(sample) - predictor
        error += delta * delta
        nibbles.append(code)
    for pos in range(0, len(nibbles), 2):
        low = nibbles[pos]
        high = nibbles[pos + 1] if pos + 1 < len(nibbles) else 0
        out.append((high << 4) | low)
    return bytes(out), error


def encode_adpcm_payload(
    samples: Sequence[int], initial_index: int | None = None
) -> bytes:
    if initial_index is not None:
        return _encode_with_index(samples, initial_index)[0]
    if len(samples) > 4:
        diffs = [
            abs(int(samples[index]) - int(samples[index - 1]))
            for index in range(1, min(len(samples), 65))
        ]
        average = sum(diffs) / max(1, len(diffs))
        estimate = max(7.0, average * 1.4)
        center = min(
            range(len(STEP_TABLE)),
            key=lambda index: abs(STEP_TABLE[index] - estimate),
        )
        candidates = {0, len(STEP_TABLE) - 1}
        candidates.update(range(0, len(STEP_TABLE), 8))
        candidates.update(
            max(0, min(len(STEP_TABLE) - 1, center + delta))
            for delta in range(-6, 7)
        )
        indices = sorted(candidates)
    else:
        indices = range(len(STEP_TABLE))
    best_payload: bytes | None = None
    best_error = float("inf")
    for index in indices:
        payload, error = _encode_with_index(samples, index)
        if error < best_error:
            best_error = error
            best_payload = payload
    assert best_payload is not None
    return best_payload


def encode_adpcm_frame(
    samples: Sequence[int], seq: int = 0, initial_index: int | None = None
) -> bytes:
    payload = encode_adpcm_payload(samples, initial_index=initial_index)
    return HEADER_STRUCT.pack(
        MAGIC, CODEC_ADPCM, seq & 0xFFFFFFFF, len(samples)
    ) + payload


def encode_pcm_frame(samples: Sequence[int], seq: int = 0) -> bytes:
    if not samples:
        raise ValueError("samples must not be empty")
    return HEADER_STRUCT.pack(
        MAGIC, CODEC_PCM, seq & 0xFFFFFFFF, len(samples)
    ) + _samples_to_pcm(samples)


def decode_pcm16le(pcm: bytes) -> list[int]:
    return list(_pcm_to_samples(pcm))


def make_sine(
    sample_count: int, frequency: float = 440.0, sample_rate: int = 16000,
    amplitude: float = 0.35,
) -> list[int]:
    peak = 32767.0 * max(0.0, min(1.0, amplitude))
    return [
        int(peak * math.sin(2.0 * math.pi * frequency * i / sample_rate))
        for i in range(sample_count)
    ]
