import asyncio
import json

import pytest
import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus

from audio_sink import NullSink
from codec import encode_adpcm_frame, encode_pcm_frame, make_sine
from server import ServerApp, ServerState


def run(coro):
    return asyncio.run(coro)


async def with_server(test):
    config = {
        "host": "127.0.0.1",
        "port": 0,
        "token": "TESTTOKEN",
        "device_keyword": "CABLE Input",
    }
    app = ServerApp(config, sink=NullSink("test"), state=ServerState())
    await app.start()
    try:
        await test(app, f"ws://127.0.0.1:{app.actual_port}/ws")
    finally:
        await app.close()


def test_bad_token_returns_401():
    async def scenario(app, base):
        with pytest.raises(InvalidStatus) as exc:
            await websockets.connect(base + "?token=BAD", compression=None)
        assert exc.value.response.status_code == 401

    run(with_server(scenario))


def test_authorization_header_is_accepted():
    async def scenario(app, base):
        async with websockets.connect(
            base,
            additional_headers={"Authorization": "Bearer TESTTOKEN"},
            compression=None,
        ) as ws:
            await ws.send(
                json.dumps(
                    {
                        "type": "hello",
                        "codec": "adpcm",
                        "sample_rate": 16000,
                        "channels": 1,
                        "frame_ms": 20,
                    }
                )
            )
            assert json.loads(await ws.recv())["codec"] == "adpcm"

    run(with_server(scenario))


def test_hello_status_ping_pong_and_frames():
    async def scenario(app, base):
        async with websockets.connect(
            base + "?token=TESTTOKEN", compression=None
        ) as ws:
            await ws.send(
                json.dumps(
                    {
                        "type": "hello",
                        "codec": "adpcm",
                        "sample_rate": 16000,
                        "channels": 1,
                        "frame_ms": 20,
                    }
                )
            )
            status = json.loads(await ws.recv())
            assert status["type"] == "status"
            assert status["ok"] is False
            assert status["sink"] == "未找到输出设备"
            assert status["sink_ok"] is False
            assert status["requested_device"] == "CABLE Input"
            assert status["actual_device"] == "未找到输出设备"
            assert status["fallback"] is False
            assert status["sink_error"] == "test"
            assert status["codec"] == "adpcm"
            await ws.send(json.dumps({"type": "ping", "ts": 123456}))
            pong = json.loads(await ws.recv())
            assert pong["type"] == "pong"
            assert pong["ts"] == 123456
            assert pong["buffer_ms"] == 0
            assert pong["requested_device"] == "CABLE Input"
            assert pong["fallback"] is False
            await ws.send(encode_adpcm_frame(make_sine(320), seq=1))
            await asyncio.sleep(0.05)
            assert app.state.snapshot()["frames"] == 1
            await ws.send(
                json.dumps(
                    {
                        "type": "hello",
                        "codec": "pcm",
                        "sample_rate": 16000,
                        "channels": 1,
                        "frame_ms": 20,
                    }
                )
            )
            assert json.loads(await ws.recv())["codec"] == "pcm"
            await ws.send(encode_pcm_frame(make_sine(320), seq=2))
            await asyncio.sleep(0.05)
            assert app.state.snapshot()["frames"] == 2

    run(with_server(scenario))


def test_new_connection_takes_over():
    async def scenario(app, base):
        ws1 = await websockets.connect(base + "?token=TESTTOKEN", compression=None)
        await ws1.send(
            json.dumps(
                {
                    "type": "hello",
                    "codec": "adpcm",
                    "sample_rate": 16000,
                    "channels": 1,
                    "frame_ms": 20,
                }
            )
        )
        await ws1.recv()
        ws2 = await websockets.connect(base + "?token=TESTTOKEN", compression=None)
        await ws2.send(
            json.dumps(
                {
                    "type": "hello",
                    "codec": "pcm",
                    "sample_rate": 16000,
                    "channels": 1,
                    "frame_ms": 20,
                }
            )
        )
        assert json.loads(await ws2.recv())["codec"] == "pcm"
        with pytest.raises(ConnectionClosed) as exc:
            await asyncio.wait_for(ws1.recv(), timeout=2)
        assert exc.value.code == 4000
        await ws2.close()

    run(with_server(scenario))


def test_hello_required_before_audio():
    async def scenario(app, base):
        async with websockets.connect(
            base + "?token=TESTTOKEN", compression=None
        ) as ws:
            await ws.send(encode_pcm_frame(make_sine(320), seq=0))
            with pytest.raises(ConnectionClosed) as exc:
                await asyncio.wait_for(ws.recv(), timeout=2)
            assert exc.value.code == 4003

    run(with_server(scenario))
