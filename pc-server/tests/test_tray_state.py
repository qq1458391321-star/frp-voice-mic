from tray_icon import tray_presentation


def test_tray_state_waiting():
    state = tray_presentation({"connected": False}, True)
    assert state["color"] == "yellow"
    assert "等待手机连接" in state["title"]


def test_tray_state_connected_includes_latency():
    state = tray_presentation(
        {"connected": True, "buffer_ms": 128.4},
        True,
    )
    assert state["color"] == "green"
    assert "128ms" in state["title"]


def test_tray_state_sink_error_wins():
    state = tray_presentation({"connected": True, "buffer_ms": 80}, False)
    assert state["color"] == "red"
    assert "输出声卡不可用" in state["title"]


def test_tray_state_explicit_fallback_is_alerted():
    state = tray_presentation(
        {"connected": True, "buffer_ms": 80, "fallback": True},
        False,
    )
    assert state["color"] == "red"
    assert "已回退默认声卡" in state["title"]


def test_tray_state_stopped_is_gray():
    state = tray_presentation(
        {"service_state": "stopped", "connected": False},
        False,
    )
    assert state["color"] == "gray"
    assert "服务已停止" in state["title"]


def test_tray_state_starting_is_yellow():
    state = tray_presentation(
        {"service_state": "starting", "connected": False},
        False,
    )
    assert state["color"] == "yellow"
    assert "正在启动" in state["title"]
