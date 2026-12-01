"""Real microphone and speaker via ``sounddevice`` (WASAPI on Windows).

``sounddevice`` is imported lazily. Unverified on real hardware in CI: tests
marked ``needs_mic`` exercise it on the owner's laptop.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
from collections import deque
from typing import Any, AsyncIterator

import numpy as np

from kairo.voice.audio.frames import FRAME_MS, SAMPLE_RATE, AudioFrame
from kairo.voice.clock import Clock, RealClock

logger = logging.getLogger(__name__)


def _sd() -> Any:
    try:
        import sounddevice as sd
    except (ImportError, OSError) as exc:  # OSError: PortAudio library missing
        raise RuntimeError(
            "sounddevice (and PortAudio) is required for the microphone/speaker: "
            "pip install sounddevice"
        ) from exc
    return sd


def _wasapi(sd: Any, kind: str) -> tuple[Any, Any]:
    """(device, extra_settings) preferring WASAPI shared mode on Windows."""
    if sys.platform != "win32":
        return None, None
    for api in sd.query_hostapis():
        if "WASAPI" in str(api.get("name", "")):
            dev = api.get(f"default_{kind}_device", -1)
            make = getattr(sd, "WasapiSettings", None)
            # auto_convert lets shared-mode WASAPI accept 16 kHz mono.
            extra = make(auto_convert=True) if make is not None else None
            return (dev if isinstance(dev, int) and dev >= 0 else None), extra
    return None, None


class SoundDeviceSource:
    """Microphone as 20 ms int16 frames. Reopens the default device if the
    stream dies (headset unplugged)."""

    def __init__(
        self,
        *,
        device: str | int | None = None,
        clock: Clock | None = None,
        queue_frames: int = 50,
    ) -> None:
        self.sample_rate = SAMPLE_RATE
        self._device = device
        self._clock = clock or RealClock()
        self._queue_frames = queue_frames
        self._closed = False
        self._stream: Any = None
        self.overflows = 0

    def _open(self, loop: asyncio.AbstractEventLoop, q: asyncio.Queue[Any]) -> None:
        sd = _sd()
        dev, extra = _wasapi(sd, "input")
        blocksize = SAMPLE_RATE * FRAME_MS // 1000

        def callback(indata: Any, frames: int, _time: Any, status: Any) -> None:
            if status and status.input_overflow:
                self.overflows += 1
            block = np.frombuffer(bytes(indata), dtype=np.int16).copy()
            loop.call_soon_threadsafe(_put, q, block)

        self._stream = sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=blocksize,
            channels=1,
            dtype="int16",
            device=self._device if self._device is not None else dev,
            extra_settings=extra,
            latency="low",
            callback=callback,
            finished_callback=lambda: loop.call_soon_threadsafe(_put, q, None),
        )
        self._stream.start()

    async def frames(self) -> AsyncIterator[AudioFrame]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[Any] = asyncio.Queue(maxsize=self._queue_frames)
        self._open(loop, q)
        try:
            while not self._closed:
                block = await q.get()
                if block is None:  # device vanished: reopen the default one
                    if self._closed:
                        return
                    logger.warning("microphone stream ended; reopening default device")
                    self._device = None
                    await asyncio.sleep(0.5)
                    self._open(loop, q)
                    continue
                t = self._clock.now_ms() - FRAME_MS
                yield AudioFrame(block, SAMPLE_RATE, t)
        finally:
            self._stop()

    def _stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # pragma: no cover - device specific
                logger.debug("closing input stream failed", exc_info=True)
            self._stream = None

    async def close(self) -> None:
        self._closed = True
        self._stop()


def _put(q: asyncio.Queue[Any], item: Any) -> None:
    if q.full():  # drop the oldest frame rather than block the audio thread
        q.get_nowait()
    q.put_nowait(item)


class SoundDeviceSink:
    """Speaker with a ring buffer the PortAudio callback drains."""

    def __init__(
        self, *, sample_rate: int = 24000, device: str | int | None = None
    ) -> None:
        self.sample_rate = sample_rate
        self._device = device
        self._lock = threading.Lock()
        self._chunks: deque[np.ndarray] = deque()
        self._pending = 0
        self._stream: Any = None
        self.underruns = 0

    def _ensure(self) -> None:
        if self._stream is not None:
            return
        sd = _sd()
        dev, extra = _wasapi(sd, "output")
        self._stream = sd.OutputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            device=self._device if self._device is not None else dev,
            extra_settings=extra,
            latency="low",
            callback=self._callback,
        )
        self._stream.start()

    def _callback(self, outdata: Any, frames: int, _time: Any, status: Any) -> None:
        out = np.zeros(frames, np.int16)
        filled = 0
        with self._lock:
            while filled < frames and self._chunks:
                head = self._chunks[0]
                take = min(frames - filled, len(head))
                out[filled : filled + take] = head[:take]
                filled += take
                if take == len(head):
                    self._chunks.popleft()
                else:
                    self._chunks[0] = head[take:]
            self._pending -= filled
        outdata[:, 0] = out

    def write(self, samples: np.ndarray) -> None:
        self._ensure()
        with self._lock:
            self._chunks.append(np.asarray(samples, dtype=np.int16).copy())
            self._pending += len(samples)

    def buffered_ms(self) -> float:
        with self._lock:
            return 1000.0 * self._pending / self.sample_rate

    def flush(self) -> int:
        with self._lock:
            dropped = self._pending
            self._chunks.clear()
            self._pending = 0
        return dropped

    async def close(self) -> None:
        if self._stream is not None:
            stream, self._stream = self._stream, None
            await asyncio.to_thread(stream.close)


__all__ = ["SoundDeviceSink", "SoundDeviceSource"]
