"""Real microphone backend using ``sounddevice`` (PortAudio).

Only this file imports sounddevice, so everything else (and every unit test)
works without audio hardware or drivers.

Windows notes
-------------
* Devices are listed for the DEFAULT host API only (normally "MME"). Windows
  exposes each microphone several times (MME, DirectSound, WASAPI, WDM-KS);
  showing one list avoids confusing duplicates.
* MME resamples in the driver, so we can request 16 kHz from a 44.1/48 kHz mic.
* PortAudio caches the device list at start-up. ``refresh=True`` restarts
  PortAudio to notice a re-plugged microphone. Only call it while no stream is open.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from app.core.errors import AudioDeviceError
from app.voice.audio_devices import InputDevice

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

logger = logging.getLogger(__name__)


def _sd() -> Any:
    try:
        import sounddevice
    except (ImportError, OSError) as exc:  # OSError: PortAudio library missing
        raise AudioDeviceError(f"sounddevice/PortAudio is not available: {exc}") from exc
    return sounddevice


class SounddeviceInputStream:
    def __init__(self, stream: Any) -> None:
        self._stream = stream

    def read(self, frames: int) -> tuple[NDArray[np.int16], bool]:
        sd = _sd()
        try:
            data, overflowed = self._stream.read(frames)
        except sd.PortAudioError as exc:
            raise AudioDeviceError(f"Microphone read failed: {exc}") from exc
        return data[:, 0].copy(), bool(overflowed)  # (frames, channels) -> mono 1-D

    def close(self) -> None:
        sd = _sd()
        try:
            self._stream.stop()
        except sd.PortAudioError as exc:
            logger.debug("Ignoring error while stopping stream: %s", exc)
        finally:
            self._stream.close(ignore_errors=True)


class SounddeviceBackend:
    def __init__(self) -> None:
        _sd()  # fail fast at start-up if sounddevice cannot load

    def list_input_devices(self, refresh: bool = False) -> list[InputDevice]:
        sd = _sd()
        try:
            if refresh:
                sd._terminate()  # documented workaround to rescan devices
                sd._initialize()
            host_api = sd.default.hostapi
            default_input = sd.default.device[0]
            devices = sd.query_devices()
        except sd.PortAudioError as exc:
            raise AudioDeviceError(f"Cannot list audio devices: {exc}") from exc
        return [
            InputDevice(
                index=index,
                name=str(info["name"]),
                max_input_channels=int(info["max_input_channels"]),
                default_sample_rate=float(info["default_samplerate"]),
                is_default=index == default_input,
            )
            for index, info in enumerate(devices)
            if info["max_input_channels"] > 0 and info["hostapi"] == host_api
        ]

    def open_input_stream(
        self, device: InputDevice, *, sample_rate: int, channels: int, chunk_samples: int
    ) -> SounddeviceInputStream:
        sd = _sd()
        try:
            stream = sd.InputStream(
                device=device.index,
                samplerate=sample_rate,
                channels=channels,
                dtype="int16",          # the exact format openWakeWord expects
                blocksize=chunk_samples,
            )
            stream.start()
        except (sd.PortAudioError, ValueError) as exc:
            raise AudioDeviceError(
                f"Cannot open {device.name!r} at {sample_rate} Hz mono 16-bit: {exc}"
            ) from exc
        logger.info("Opened microphone %r at %d Hz, %d samples/chunk", device.name, sample_rate, chunk_samples)
        return SounddeviceInputStream(stream)
