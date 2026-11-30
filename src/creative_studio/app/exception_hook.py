"""Last-resort handling for exceptions nobody caught.

Uncaught exceptions are logged with full traceback (redacted by the log formatter)
and, when a Qt application is running on the main thread, shown in a dialog with a
plain-language message instead of the process disappearing silently.
"""

from __future__ import annotations

import logging
import sys
import threading
from types import TracebackType

from creative_studio.errors import CreativeStudioError

log = logging.getLogger("creative_studio.uncaught")


def user_message_for(exc: BaseException) -> str:
    if isinstance(exc, CreativeStudioError):
        return exc.user_message
    return "An unexpected error occurred. Details were written to the log file."


def _show_dialog(message: str) -> None:
    try:
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance()
        if app is None or QThread.currentThread() is not app.thread():
            return  # dialogs must only be created on the GUI thread
        QMessageBox.critical(None, "Creative Studio — Error", message)
    except Exception:  # never let the error handler itself crash
        log.exception("Could not display error dialog")


def handle_exception(
    exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None
) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    log.critical("Uncaught exception", exc_info=(exc_type, exc, tb))
    _show_dialog(user_message_for(exc))


def _thread_hook(args: threading.ExceptHookArgs) -> None:
    if args.exc_value is None:
        return
    log.critical(
        "Uncaught exception in thread %s",
        args.thread.name if args.thread else "?",
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


def install() -> None:
    sys.excepthook = handle_exception
    threading.excepthook = _thread_hook
