"""Audio format settings used by capture and the wake-word engine."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.errors import ConfigurationError


@dataclass(frozen=True)
class AudioConfig:
    """The exact audio format the pipeline produces.

    openWakeWord needs 16 kHz, mono, 16-bit signed PCM (``int16``), with no
    normalisation or gain applied (the model computes its own features). Other
    providers may need something else, which is why ``check_compatible`` exists.
    """

    sample_rate: int = 16000
    chunk_ms: int = 80
    channels: int = 1
    device: str = ""
    queue_max_chunks: int = 50
    reconnect_interval_seconds: float = 2.0
    silence_warning_seconds: float = 3.0

    @property
    def chunk_samples(self) -> int:
        """Samples per chunk, e.g. 16000 Hz * 0.080 s = 1280."""
        return self.sample_rate * self.chunk_ms // 1000

    def check_compatible(self, *, provider_name: str, sample_rate: int, frame_samples: int) -> None:
        """Raise ConfigurationError if a provider cannot use this audio format."""
        if self.channels != 1:
            raise ConfigurationError(f"{provider_name} needs mono audio (channels=1)")
        if self.sample_rate != sample_rate:
            raise ConfigurationError(
                f"{provider_name} needs {sample_rate} Hz audio but audio.sample_rate is {self.sample_rate}"
            )
        if self.chunk_samples % frame_samples:
            raise ConfigurationError(
                f"{provider_name} needs chunks that are a multiple of {frame_samples} samples "
                f"({frame_samples * 1000 // sample_rate} ms); audio.chunk_ms={self.chunk_ms} "
                f"gives {self.chunk_samples}"
            )
