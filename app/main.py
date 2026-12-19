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
        from PySide6.QtWidgets import QApplication

        from app.bootstrap import build_container
        from app.core.errors import OptimusError
        from app.ui.qt_event_bridge import QtEventBridge
        from app.ui.theme import STYLESHEET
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
    )
    container.start()
    window.show()

    try:
        exit_code = qt_app.exec()  # runs the Qt event loop until the window closes
    finally:
        bridge.close()  # stop UI updates first: the window is already closing
        container.shutdown()
    logger.info("Exited with code %d", exit_code)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
