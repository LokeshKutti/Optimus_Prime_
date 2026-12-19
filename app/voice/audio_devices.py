"""Microphone discovery and selection.

The *backend* (real: sounddevice; tests: a fake) lists devices and opens
streams. ``select_input_device`` is pure logic, so the selection rules are
fully testable without hardware.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from app.core.errors import MicrophoneNotFoundError

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

logger = logging.getLogger(__name__)

NO_DEVICE_HELP = (
    "Connect a microphone and check Windows Settings > Privacy & security > Microphone "
    "(allow desktop apps to access the microphone)."
)


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    max_input_channels: int
    default_sample_rate: float
    is_default: bool = False


class AudioInputStream(Protocol):
    def read(self, frames: int) -> tuple[NDArray[np.int16], bool]:
        """Block until ``frames`` samples are available. Returns (mono samples, overflowed)."""
        ...

    def close(self) -> None: ...


class AudioBackend(Protocol):
    def list_input_devices(self, refresh: bool = False) -> list[InputDevice]:
        """Input-capable devices. ``refresh=True`` rescans hardware (after unplug/replug)."""
        ...

    def open_input_stream(
        self, device: InputDevice, *, sample_rate: int, channels: int, chunk_samples: int
    ) -> AudioInputStream: ...


def select_input_device(devices: list[InputDevice], preference: str) -> InputDevice:
    """Choose a microphone.

    ``preference``:
      * ``""``            -> the system default input (or the first one if no default)
      * ``"3"``           -> device index 3
      * ``"realtek"``     -> first device whose name contains the text (case-insensitive)
    """
    if not devices:
        raise MicrophoneNotFoundError(f"No microphone found. {NO_DEVICE_HELP}")

    preference = preference.strip()
    if not preference:
        for device in devices:
            if device.is_default:
                return device
        return devices[0]

    if preference.isdigit():
        index = int(preference)
        for device in devices:
            if device.index == index:
                return device
        raise MicrophoneNotFoundError(
            f"No microphone with index {index}. Available: {_describe(devices)}"
        )

    matches = [d for d in devices if preference.lower() in d.name.lower()]
    if not matches:
        raise MicrophoneNotFoundError(
            f"No microphone name contains {preference!r}. Available: {_describe(devices)}"
        )
    if len(matches) > 1:
        logger.info("Several microphones match %r; using %r", preference, matches[0].name)
    return matches[0]


def _describe(devices: list[InputDevice]) -> str:
    return ", ".join(f"[{d.index}] {d.name}" for d in devices)
