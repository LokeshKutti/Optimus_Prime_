"""Visual theme: colours and the Qt stylesheet, kept in one place."""

from __future__ import annotations

from app.domain.models.app_state import AppState

# Colour for each state; used by the badge, stage tracker and visualizer.
STATE_COLORS: dict[AppState, str] = {
    AppState.INITIALIZING: "#7a8599",
    AppState.STANDBY: "#3d7bd9",
    AppState.INTERFACE_READY: "#e0a526",
    AppState.AUTHENTICATING: "#b06ee0",
    AppState.ACTIVE: "#27c281",
    AppState.EXECUTING: "#27c2c2",
    AppState.SUSPENDED: "#d9473d",
    AppState.ERROR: "#ff2d55",
    AppState.SHUTDOWN: "#4a4f5c",
}

INDICATOR_OFF = "#4a4f5c"
INDICATOR_ON = "#27c281"

STYLESHEET = """
QWidget { background-color: #10131a; color: #d8dde8; font-family: 'Segoe UI'; font-size: 10pt; }
QGroupBox {
    border: 1px solid #2a3040; border-radius: 8px; margin-top: 14px; padding: 10px;
    font-weight: 600; color: #9aa4b8;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QLabel#title { font-size: 22pt; font-weight: 800; letter-spacing: 6px; color: #e8ecf5; }
QLabel#subtitle { color: #7a8599; }
QLabel#hint { color: #9aa4b8; font-size: 11pt; }
QLabel#simulationWarning { color: #e0a526; font-weight: 600; }
QLabel#announcement { color: #e8ecf5; font-size: 15pt; font-weight: 700; letter-spacing: 2px; min-height: 28px; }
QLabel#errorText { color: #ff6b5f; }
QProgressBar { background-color: #0b0d12; border: 1px solid #2a3040; border-radius: 4px; }
QPushButton {
    background-color: #1d2230; border: 1px solid #2f3647; border-radius: 6px; padding: 7px 12px;
}
QPushButton:hover:enabled { background-color: #262d3f; }
QPushButton:disabled { color: #4f5668; border-color: #232836; }
QPushButton#emergencyStop {
    background-color: #b3261e; border: 2px solid #ff5a4f; color: white;
    font-size: 13pt; font-weight: 800; letter-spacing: 2px; padding: 12px 28px;
}
QPushButton#emergencyStop:hover:enabled { background-color: #d32f26; }
QPushButton#emergencyStop:disabled { background-color: #3a1f1f; border-color: #5a2a2a; color: #8a6a6a; }
QListWidget { background-color: #0b0d12; border: 1px solid #2a3040; border-radius: 6px; font-family: Consolas; font-size: 9pt; }
QListWidget#transcripts { font-family: "Segoe UI"; font-size: 11pt; color: #b5efff; }
QListWidget#transcripts::item { padding: 3px 2px; }
QLabel#notExecuted { color: #e0a526; font-weight: 600; }
QScrollArea { border: none; background: transparent; }
QStatusBar { color: #9aa4b8; }
QTabWidget::pane { border: 1px solid #2a3040; border-radius: 8px; top: -1px; }
QTabBar::tab {
    background-color: #161a24; border: 1px solid #2a3040; border-bottom: none;
    border-top-left-radius: 6px; border-top-right-radius: 6px; padding: 7px 22px; color: #9aa4b8;
}
QTabBar::tab:selected { background-color: #10131a; color: #e8ecf5; font-weight: 700; }
QFrame#card { background-color: #161a24; border: 1px solid #2a3040; border-radius: 10px; padding: 6px; }
QFrame#card QLabel { background: transparent; }
QLabel#cardTitle { font-size: 13pt; font-weight: 700; color: #e8ecf5; }
QPushButton#primary {
    background-color: #1f4f9a; border: 1px solid #3d7bd9; color: white; font-weight: 700; padding: 9px 18px;
}
QPushButton#primary:hover:enabled { background-color: #2a62b8; }
"""
