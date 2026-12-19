"""Application entry point.

Run with either:
    python -m app.main
    optimus-prime            (after ``pip install -e .``)
"""

from __future__ import annotations

import logging
import sys
import traceback
from types import TracebackType

logger = logging.getLogger("app.main")


def _log_unhandled_exception(
    exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None
) -> None:
    """Last-resort handler: make sure NO crash goes unrecorded."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    logger.critical("Unhandled exception", exc_info=(exc_type, exc, tb))


def _show_fatal_error(message: str) -> None:
    """Show a startup error even if logging is not configured yet."""
    print(f"FATAL: {message}", file=sys.stderr)
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.critical(None, "OPTIMUS PRIME - startup failed", message)
        del app
    except Exception:  # noqa: BLE001 - GUI may be unavailable; stderr already has the message
        traceback.print_exc()


def main() -> int:
    # Imports inside main() keep ``import app.main`` cheap and let us report
    # import errors (e.g. a missing dependency) through _show_fatal_error.
    try:
        from PySide6.QtWidgets import QApplication, QSystemTrayIcon

        from app.bootstrap import build_container
        from app.core.errors import OptimusError
        from app.infrastructure.configuration import save_local_settings
        from app.ui.qt_event_bridge import QtEventBridge
        from app.ui.theme import STYLESHEET
        from app.ui.tray import AssistantTray
        from app.ui.windows.main_window import MainWindow
    except ImportError as exc:
        _show_fatal_error(f"A dependency is missing: {exc}\nDid you activate the virtual environment?")
        return 1

    sys.excepthook = _log_unhandled_exception

    try:
        container = build_container()
    except OptimusError as exc:
        _show_fatal_error(str(exc))
        return 1

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(container.settings.app.name)
    qt_app.setStyleSheet(STYLESHEET)

    bridge = QtEventBridge(container.event_bus)
    window = MainWindow(
        settings=container.settings,
        state_manager=container.state_manager,
        activation=container.activation_service,
        bridge=bridge,
        simulator=container.simulator,
        microphone=container.voice,
        enrollment=container.speaker_enrollment,
        save_settings=lambda section, values: save_local_settings(container.settings.project_root,
                                                                  section, values),
    )

    tray = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        tray = AssistantTray(
            container.settings.app.name,
            bridge,
            show_window=window.reveal,
            emergency_stop=lambda: container.activation_service.request_emergency_stop(source="tray"),
            quit_app=qt_app.quit,
            microphone=container.voice,
            open_profiles=lambda: (window.reveal(), window.open_profiles()),
        )
        tray.show()
        # Keep running in the tray when the window is closed, so the wake phrase can reopen it.
        qt_app.setQuitOnLastWindowClosed(False)
        window.enable_hide_to_tray(lambda: tray.showMessage(
            container.settings.app.name,
            "Still listening in the background. Use the tray icon to show the window or quit.",
        ))

    container.start()

    # Start quietly (tray only) ONLY if the wake phrase can bring the window back AND
    # the owner is enrolled (otherwise the user needs the window to enroll first).
    enrolled = container.speaker_enrollment.is_enrolled()
    start_hidden = (container.settings.ui.start_hidden and container.wake_word_available
                    and tray is not None and enrolled)
    if start_hidden:
        logger.info("Started hidden in the system tray; say the wake phrase to open the interface")
        activation = container.settings.activation
        tray.showMessage(container.settings.app.name, (
            f"Running in the background. Say “{activation.wake_phrase.title()}, "
            f"{activation.activation_phrase.lower()}” to open, or click this icon."))
    else:
        if container.settings.ui.start_hidden:
            logger.info("Showing the window: phrase detection, the tray or a voice profile is missing")
        window.show()
        if not enrolled and container.speaker_verification is not None:
            window.open_profiles()  # first run: guide the owner to enrollment

    try:
        exit_code = qt_app.exec()  # runs the Qt event loop until Quit
    finally:
        if tray is not None:
            tray.hide()
        bridge.close()  # stop UI updates first: the window is already closing
        container.shutdown()  # releases the microphone
    logger.info("Exited with code %d", exit_code)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
