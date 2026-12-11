import pytest

import audio_sink
from audio_sink import AudioSink, AudioSinkError, WAVE_MAPPER, resolve_output_route


def test_convert_resamples_to_exact_output_period():
    sink = object.__new__(AudioSink)
    sink.sample_rate = 48000
    sink.channels = 2
    sink.gain = 1.0

    pcm = b"\x00\x00" * 318
    output = sink._convert(pcm, 960)

    assert len(output) == 960 * 2 * 2


def test_resolve_output_route_retries_until_device_is_ready(monkeypatch):
    devices = [
        {"index": 0, "name": "扬声器 (Realtek(R) Audio)"},
        {"index": 3, "name": "CABLE Input (VB-Audio Virtual C"},
    ]
    responses = [[devices[0]], [devices[0]], devices]
    calls = []
    sleeps = []

    def fake_list_output_devices():
        calls.append(True)
        return responses.pop(0)

    monkeypatch.setattr(audio_sink, "list_output_devices", fake_list_output_devices)
    monkeypatch.setattr(audio_sink.time, "sleep", sleeps.append)

    route = resolve_output_route(
        "CABLE Input",
        retry_count=3,
        retry_interval_ms=10,
    )

    assert len(calls) == 3
    assert sleeps == [0.01, 0.01]
    assert route.ok is True
    assert route.fallback is False
    assert route.device_id == 3
    assert route.device_name.startswith("CABLE Input")


def test_resolve_output_route_marks_fallback_abnormal(monkeypatch):
    monkeypatch.setattr(
        audio_sink,
        "list_output_devices",
        lambda: [{"index": 0, "name": "扬声器 (Realtek(R) Audio)"}],
    )

    route = resolve_output_route(
        "CABLE Input",
        fallback_to_default=True,
        retry_count=1,
        retry_interval_ms=0,
    )

    assert route.device_id == WAVE_MAPPER
    assert route.fallback is True
    assert route.ok is False
    assert "回退" in route.error
    assert "CABLE Input" in route.error


def test_resolve_output_route_strict_mode_does_not_fallback(monkeypatch):
    monkeypatch.setattr(
        audio_sink,
        "list_output_devices",
        lambda: [{"index": 0, "name": "扬声器 (Realtek(R) Audio)"}],
    )

    with pytest.raises(AudioSinkError, match="CABLE Input"):
        resolve_output_route(
            "CABLE Input",
            fallback_to_default=False,
            retry_count=1,
            retry_interval_ms=0,
        )
