"""Voice-related domain concepts (pure Python)."""

from __future__ import annotations

from enum import Enum

from app.domain.models.app_state import AppState


class PhraseId(str, Enum):
    """The two activation phrases, identified by PURPOSE, not by their words.

    The spoken text ("OPTIMUS PRIME", "ROLL ON") is configuration; the purpose
    is fixed: WAKE opens the interface, ACTIVATION enables the assistant.
    """

    WAKE = "wake"
    ACTIVATION = "activation"


class MicrophoneStatus(str, Enum):
    STOPPED = "STOPPED"          # capture intentionally closed (privacy: mic is off)
    CONNECTING = "CONNECTING"    # trying to open the device
    CONNECTED = "CONNECTED"      # stream open, audio flowing
    SILENT = "SILENT"            # stream open but only zeros (often Windows privacy settings)
    DISCONNECTED = "DISCONNECTED"  # device lost while streaming; reconnecting
    UNAVAILABLE = "UNAVAILABLE"  # no usable device found; retrying


# Which phrase the voice module listens for in each state. States not listed
# keep the microphone CLOSED. This is the single source of truth for
# "ignore ROLL ON in STANDBY" and "OPTIMUS PRIME never activates directly".
LISTENING_PLAN: dict[AppState, frozenset[PhraseId]] = {
    AppState.STANDBY: frozenset({PhraseId.WAKE}),
    AppState.INTERFACE_READY: frozenset({PhraseId.ACTIVATION}),
}


def phrases_for_state(state: AppState) -> frozenset[PhraseId]:
    return LISTENING_PLAN.get(state, frozenset())
