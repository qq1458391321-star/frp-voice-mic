from audio_sink import AudioSink


def test_convert_resamples_to_exact_output_period():
    sink = object.__new__(AudioSink)
    sink.sample_rate = 48000
    sink.channels = 2
    sink.gain = 1.0

    pcm = b"\x00\x00" * 318
    output = sink._convert(pcm, 960)

    assert len(output) == 960 * 2 * 2
