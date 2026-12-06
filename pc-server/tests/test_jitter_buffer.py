from jitter_buffer import JitterBuffer


def frame(seq, samples=320):
    return (seq, b"\x00\x00" * samples, samples)


def test_in_order_pop():
    buffer = JitterBuffer()
    for seq in (1, 2, 3):
        assert buffer.push(*frame(seq), now=0.0)
    assert [buffer.pop(now=0.0).seq for _ in range(3)] == [1, 2, 3]
    assert buffer.pop(now=1.0) is None


def test_out_of_order_reorders():
    buffer = JitterBuffer()
    buffer.push(*frame(1), now=0.0)
    buffer.push(*frame(3), now=0.001)
    buffer.push(*frame(2), now=0.002)
    assert [buffer.pop(now=0.002).seq for _ in range(3)] == [1, 2, 3]


def test_missing_sequence_skips_after_wait():
    buffer = JitterBuffer(reorder_wait_ms=25)
    buffer.push(*frame(1), now=0.0)
    buffer.push(*frame(3), now=0.0)
    assert buffer.pop(now=0.0).seq == 1
    assert buffer.pop(now=0.010) is None
    assert buffer.pop(now=0.030).seq == 3


def test_missing_sequence_is_counted():
    buffer = JitterBuffer(reorder_wait_ms=0)
    buffer.push(*frame(1), now=0.0)
    buffer.push(*frame(3), now=0.0)
    assert buffer.pop(now=0.0).seq == 1
    assert buffer.pop(now=0.0).seq == 3
    assert buffer.missing == 1


def test_duplicate_and_late_frames_are_dropped():
    buffer = JitterBuffer()
    buffer.push(*frame(1), now=0.0)
    buffer.push(*frame(1), now=0.001)
    assert buffer.duplicates == 1
    assert buffer.pop(now=0.0).seq == 1
    buffer.push(*frame(1), now=0.002)
    assert buffer.late == 1


def test_backlog_is_trimmed_to_target():
    buffer = JitterBuffer(max_buffer_ms=200, target_buffer_ms=60)
    for seq in range(11):
        buffer.push(*frame(seq), now=0.0)
    assert buffer.dropped > 0
    assert buffer.queued_ms <= 60.0
