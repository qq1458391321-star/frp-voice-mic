import pytest

import server


@pytest.fixture(autouse=True)
def isolate_runtime_files(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "STATUS_PATH", tmp_path / "status.json")
    monkeypatch.setattr(server, "TUNNEL_PAUSE_FLAG", tmp_path / "paused.flag")
