import struct

import pytest

from codec import (
    CODEC_ADPCM,
    CODEC_PCM,
    decode_audio_frame,
    decode_pcm16le,
    encode_adpcm_frame,
    encode_pcm_frame,
    make_sine,
    pcm_rms,
)


def test_adpcm_reference_vector_decodes_exactly():
    payload = struct.pack("<hBB", 1000, 0, 0) + bytes([0x77, 0x77])
    frame = struct.pack("<BBII", 0xA1, CODEC_ADPCM, 9, 5) + payload
    decoded = decode_audio_frame(frame)
    assert decoded.seq == 9
    assert decoded.sample_count == 5
    assert decode_pcm16le(decoded.pcm) == [1000, 1011, 1041, 1104, 1240]


def test_adpcm_fixed_encoder_bytes():
    frame = encode_adpcm_frame([1000, 1000, 1000, 1000, 1000], seq=0)
    assert frame.hex() == "a1020000000005000000e80300000000"
    assert decode_pcm16le(decode_audio_frame(frame).pcm) == [1000] * 5


def test_adpcm_roundtrip_sine_precision():
    samples = make_sine(320, 440, 16000, 0.5)
    frame = encode_adpcm_frame(samples, seq=7)
    decoded = decode_audio_frame(frame)
    result = decode_pcm16le(decoded.pcm)
    assert decoded.seq == 7
    assert decoded.sample_count == 320
    assert len(result) == 320
    errors = [abs(a - b) for a, b in zip(samples, result)]
    assert max(errors) < 600
    assert sum(errors) / len(errors) < 250


def test_pcm_frame_roundtrip():
    samples = [-32768, -1, 0, 1, 32767]
    frame = encode_pcm_frame(samples, seq=3)
    decoded = decode_audio_frame(frame)
    assert decoded.codec_id == CODEC_PCM
    assert decoded.seq == 3
    assert decode_pcm16le(decoded.pcm) == samples


def test_adpcm_single_sample():
    frame = encode_adpcm_frame([-1234], seq=0)
    decoded = decode_audio_frame(frame)
    assert decode_pcm16le(decoded.pcm) == [-1234]


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xa1\x02\x00",
        b"\x00\x02\x00\x00\x00\x00\x05\x00\x00\x00" + b"\x00" * 6,
        b"\xa1\x02\x00\x00\x00\x00\x05\x00\x00\x00" + b"\x00" * 5,
        b"\xa1\x09\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00",
    ],
)
def test_invalid_frames_raise(data):
    with pytest.raises(ValueError):
        decode_audio_frame(data)


def test_pcm_rms():
    assert pcm_rms(b"") == 0.0
    assert pcm_rms(encode_pcm_frame([0] * 10)[10:]) == 0.0
    assert 0.4 < pcm_rms(encode_pcm_frame([16384] * 10)[10:]) < 0.6
