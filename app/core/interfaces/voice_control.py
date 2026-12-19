"""What the UI may ask of the voice module: just turn the microphone on/off.

The UI depends on this tiny Protocol instead of the whole voice controller,
so it cannot accidentally reach into audio internals.
"""

from __future__ import annotations

from typing import Protocol


class MicrophoneControl(Protocol):
    @property
    def microphone_enabled(self) -> bool: ...

    def set_microphone_enabled(self, enabled: bool) -> None:
        """False closes the microphone immediately, whatever the state."""
        ...
