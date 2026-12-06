import desktop_service
from desktop_service import ServiceController


class FakeState:
    def snapshot(self):
        return {
            "connected": False,
            "sink": "CABLE Input",
            "sink_ok": True,
            "rms": 0.0,
            "buffer_ms": 0.0,
            "codec": "",
            "remote": "",
            "connected_for": 0,
            "frames": 0,
            "last_error": "",
        }


class FakeSink:
    device_name = "CABLE Input"

    def stop(self):
        pass


class FakeApp:
    def __init__(self, config):
        self.state = FakeState()
        self.sink = FakeSink()
        self.started = True

    def wait_started(self, timeout=5.0):
        return self.started


class FakeThread:
    error = None

    def __init__(self, app):
        self.app = app
        self.stopped = False

    def start(self):
        pass

    def stop(self, timeout=5.0):
        self.stopped = True


def test_service_controller_start_stop(monkeypatch, tmp_path):
    monkeypatch.setattr(desktop_service, "ServerApp", FakeApp)
    monkeypatch.setattr(desktop_service, "ServerThread", FakeThread)
    controller = ServiceController({}, tmp_path / "config.json")

    assert controller.start()
    assert controller.state == "running"
    assert controller.snapshot()["service_state"] == "running"

    controller.stop()
    assert controller.state == "stopped"
    assert controller.snapshot()["service_state"] == "stopped"


def test_service_controller_start_failure(monkeypatch, tmp_path):
    class FailingApp(FakeApp):
        def wait_started(self, timeout=5.0):
            return False

    class FailingThread(FakeThread):
        error = RuntimeError("port busy")

    monkeypatch.setattr(desktop_service, "ServerApp", FailingApp)
    monkeypatch.setattr(desktop_service, "ServerThread", FailingThread)
    controller = ServiceController({}, tmp_path / "config.json")

    assert not controller.start()
    assert controller.state == "error"
    assert "port busy" in controller.last_error
