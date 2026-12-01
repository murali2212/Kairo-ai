"""sounddevice source/sink logic against a fake ``sounddevice`` module."""

from __future__ import annotations

import sys
import threading
import types

import numpy as np
import pytest

from kairo.voice.audio import devices


class _Status:
    input_overflow = False


def fake_sd(blocks: int) -> types.ModuleType:
    sd = types.ModuleType("sounddevice")
    sd.opened = []  # type: ignore[attr-defined]

    class RawInputStream:
        def __init__(self, **kw):  # noqa: ANN003
            self.kw = kw
            sd.opened.append(kw)  # type: ignore[attr-defined]

        def start(self) -> None:
            def run() -> None:
                for i in range(blocks):
                    data = (np.ones(320, np.int16) * i).tobytes()
                    self.kw["callback"](data, 320, None, _Status())
                self.kw["finished_callback"]()

            threading.Thread(target=run, daemon=True).start()

        def stop(self) -> None: ...

        def close(self) -> None: ...

    class OutputStream:
        def __init__(self, **kw):  # noqa: ANN003
            self.kw = kw

        def start(self) -> None: ...

        def close(self) -> None: ...

    sd.RawInputStream = RawInputStream  # type: ignore[attr-defined]
    sd.OutputStream = OutputStream  # type: ignore[attr-defined]
    sd.query_hostapis = lambda: [{"name": "Windows WASAPI", "default_input_device": 3}]  # type: ignore[attr-defined]
    sd.WasapiSettings = lambda auto_convert: ("wasapi", auto_convert)  # type: ignore[attr-defined]
    return sd


@pytest.mark.asyncio
async def test_source_yields_frames_and_reopens_after_device_loss(monkeypatch) -> None:  # noqa: ANN001
    sd = fake_sd(blocks=3)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    monkeypatch.setattr(devices.asyncio, "sleep", _no_sleep)
    src = devices.SoundDeviceSource()
    got = []
    async for frame in src.frames():
        got.append(int(frame.samples[0]))
        if len(got) == 5:  # 3 from the first stream, 2 after reopening
            break
    await src.close()
    assert got == [0, 1, 2, 0, 1]
    assert len(sd.opened) == 2 and sd.opened[0]["samplerate"] == 16000
    assert sd.opened[0]["blocksize"] == 320 and sd.opened[0]["dtype"] == "int16"


async def _no_sleep(_s: float) -> None:
    return None


def test_sink_ring_buffer_flush_and_callback(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd(0))
    sink = devices.SoundDeviceSink(sample_rate=1000)
    sink.write(np.arange(30, dtype=np.int16))
    sink.write(np.arange(30, dtype=np.int16))
    assert sink.buffered_ms() == 60
    out = np.zeros((40, 1), np.int16)
    sink._callback(out, 40, None, None)
    assert out[:30, 0].tolist() == list(range(30)) and out[30:, 0].tolist() == list(
        range(10)
    )
    assert sink.buffered_ms() == 20
    assert sink.flush() == 20 and sink.buffered_ms() == 0
    out = np.ones((5, 1), np.int16)
    sink._callback(out, 5, None, None)
    assert not out.any()  # underrun plays silence


@pytest.mark.asyncio
async def test_missing_portaudio_is_a_clear_error(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    with pytest.raises(RuntimeError, match="sounddevice"):
        devices.SoundDeviceSink().write(np.zeros(10, np.int16))
