from desktop_ui import choose_device_name
from ui_state import clamp_position, load_state, save_state


def test_ui_state_round_trip(tmp_path):
    path = tmp_path / "ui_state.json"
    save_state(path, 120, 80)
    assert load_state(path) == {"hud_x": 120, "hud_y": 80}


def test_ui_state_bad_file_uses_defaults(tmp_path):
    path = tmp_path / "ui_state.json"
    path.write_text("not json", encoding="utf-8")
    assert load_state(path) == {"hud_x": None, "hud_y": None}


def test_clamp_position_keeps_window_visible():
    assert clamp_position(5000, 5000, 390, 176, 1920, 1080) == (1522, 896)
    assert clamp_position(-20, -20, 390, 176, 1920, 1080) == (8, 8)


def test_choose_device_name_matches_windows_truncated_name():
    names = [
        "扬声器 (Realtek(R) Audio)",
        "CABLE In 16ch (VB-Audio Virtual",
        "CABLE Input (VB-Audio Virtual C",
    ]
    assert choose_device_name(names, "CABLE Input") == names[2]


def test_choose_device_name_falls_back_to_first_device():
    assert choose_device_name(["扬声器", "耳机"], "不存在") == "扬声器"
