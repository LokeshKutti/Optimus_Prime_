"""Voice Settings: choose the speech model, language and speaker threshold.

(Enrolling people is in the Voice profiles window, profiles_dialog.py.)
The dialog only calls a settings-saving callback; it never touches the
microphone or the models itself.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.errors import OptimusError

logger = logging.getLogger(__name__)

SaveSettings = Callable[[str, Mapping[str, str | int | float | bool]], Path]


class VoiceSettingsDialog(QDialog):
    def __init__(
        self,
        *,
        whisper_models: tuple[str, ...],
        current_model: str,
        current_language: str,
        current_threshold: float,
        save_settings: SaveSettings | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Voice Settings")
        self.setMinimumWidth(480)
        self._save_settings = save_settings

        layout = QVBoxLayout(self)
        layout.addWidget(self._build_speech_box(whisper_models, current_model, current_language, current_threshold))
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)


    # ------------------------------------------------------------ layout

    def _build_speech_box(self, models: tuple[str, ...], model: str, language: str,
                          threshold: float) -> QGroupBox:
        box = QGroupBox("Speech recognition and verification")
        form = QFormLayout(box)
        self.model_combo = QComboBox()
        self.model_combo.addItems(list(models))
        self.model_combo.setCurrentText(model)
        self.language_edit = QLineEdit(language)
        self.language_edit.setPlaceholderText('e.g. "en"; empty = auto-detect (multilingual models only)')
        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(0.10, 0.95)
        self.threshold_spin.setSingleStep(0.05)
        self.threshold_spin.setDecimals(2)
        self.threshold_spin.setValue(threshold)
        self.save_button = QPushButton("Save (applies after restart)")
        self.save_button.clicked.connect(self._save)
        self.save_button.setEnabled(self._save_settings is not None)
        self.save_label = QLabel(
            "Saved to config/settings.local.toml. A new model must be downloaded first: "
            "python scripts/download_speech_models.py --whisper <model>")
        self.save_label.setObjectName("subtitle")
        self.save_label.setWordWrap(True)
        form.addRow("Speech model:", self.model_combo)
        form.addRow("Language:", self.language_edit)
        form.addRow("Speaker threshold:", self.threshold_spin)
        form.addRow(self.save_button)
        form.addRow(self.save_label)
        return box

    # ------------------------------------------------------------ behaviour

    def refresh(self) -> None:
        """Nothing changes while the dialog is open (kept for symmetry with ProfilesDialog)."""

    def _save(self) -> None:
        if self._save_settings is None:
            return
        language = self.language_edit.text().strip()
        model = self.model_combo.currentText()
        if model.endswith(".en") and language not in ("", "en"):
            self.save_label.setText(f"{model} is English-only: choose a multilingual model for {language!r}.")
            return
        try:
            self._save_settings("speech_recognition", {"model": model, "language": language or "en"
                                                       if model.endswith(".en") else language})
            path = self._save_settings("speaker_verification", {"threshold": round(self.threshold_spin.value(), 2)})
        except (OSError, OptimusError) as exc:
            self.save_label.setText(f"Could not save: {exc}")
            return
        self.save_label.setText(f"Saved to {path}. Restart OPTIMUS PRIME to apply.")
