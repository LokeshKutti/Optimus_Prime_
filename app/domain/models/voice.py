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


class SpeakerRole(str, Enum):
    """What an enrolled person may do.

    OWNER: the first person enrolled on this computer. Only a verified owner may
    add or remove other people's voice profiles.
    MEMBER: may activate the assistant and dictate, but not manage profiles.
    """

    OWNER = "owner"
    MEMBER = "member"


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


class ListeningMode(str, Enum):
    """What the microphone audio is used for right now (Phase 3).

    Not an application state: it is DERIVED from the state (plus an explicit
    enrollment request), so it can never disagree with the state machine.
    """

    OFF = "off"                    # microphone closed
    WAKE_PHRASE = "wake_phrase"    # wake-word engine scores every 80 ms frame
    VERIFICATION = "verification"  # capture ONE sentence to verify the speaker
    DICTATION = "dictation"        # capture sentences for speech-to-text
    ENROLLMENT = "enrollment"      # capture the owner's enrollment sentences (user-started only)


# Microphone use per state. States not listed keep the microphone CLOSED.
# ENROLLMENT is never derived from a state: only the user's explicit
# "Enroll my voice" request turns it on (no silent enrollment).
LISTENING_MODES: dict[AppState, ListeningMode] = {
    AppState.STANDBY: ListeningMode.WAKE_PHRASE,
    AppState.INTERFACE_READY: ListeningMode.WAKE_PHRASE,
    AppState.AUTHENTICATING: ListeningMode.VERIFICATION,
    AppState.ACTIVE: ListeningMode.DICTATION,
}


def mode_for_state(state: AppState) -> ListeningMode:
    return LISTENING_MODES.get(state, ListeningMode.OFF)
