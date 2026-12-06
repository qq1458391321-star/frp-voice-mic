import json

import server
from audio_sink import NullSink
from server import ServerApp, ServerState


def build_app(state):
    config = {
        "host": "127.0.0.1",
        "port": 0,
        "token": "TESTTOKEN",
        "device_keyword": "CABLE Input",
    }
    return ServerApp(config, sink=NullSink("test"), state=state)


def test_write_status_payload(tmp_path, monkeypatch):
    status_path = tmp_path / "status.json"
    pause_flag = tmp_path / "paused.flag"
    monkeypatch.setattr(server, "STATUS_PATH", status_path)
    monkeypatch.setattr(server, "TUNNEL_PAUSE_FLAG", pause_flag)

    state = ServerState()
    state.update(connected=True, remote="127.0.0.1:1234", codec="adpcm", buffer_ms=240.4)
    app = build_app(state)

    app.write_status()

    data = json.loads(status_path.read_text(encoding="utf-8"))
    assert data["connected"] is True
    assert data["remote"] == "127.0.0.1:1234"
    assert data["codec"] == "adpcm"
    assert data["buffer_ms"] == 240.4
    assert data["paused"] is False
    assert data["pid"] > 0
    assert not (tmp_path / "status.json.tmp").exists()

    pause_flag.write_text("paused", encoding="utf-8")
    app.write_status()

    assert json.loads(status_path.read_text(encoding="utf-8"))["paused"] is True
