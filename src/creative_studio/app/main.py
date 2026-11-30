"""Application bootstrap.

Start-up order:
1. resolve directories, 2. load settings, 3. configure logging,
4. install exception hooks, 5. create the Qt application and main window.

``--smoke-test`` starts the full application, shows the window, waits for the start-up
FFmpeg check to finish, and exits with code 0 (3 on timeout).
It is used to verify that the app launches.
"""

from __future__ import annotations

import argparse
import logging
import platform
import sys
from collections.abc import Sequence

from creative_studio import APP_ID, APP_NAME, __version__
from creative_studio.app import exception_hook
from creative_studio.app.context import AppContext
from creative_studio.app.logging_setup import setup_logging
from creative_studio.errors import CreativeStudioError
from creative_studio.storage.paths import AppPaths
from creative_studio.storage.settings import SettingsStore

log = logging.getLogger(__name__)

SMOKE_TEST_TIMEOUT_MS = 120_000


def parse_args(argv: Sequence[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(prog="creative_studio", description=APP_NAME)
    parser.add_argument("--smoke-test", action="store_true", help="launch, wait for the FFmpeg check, then exit")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    return parser.parse_known_args(list(argv))  # unknown args are passed to Qt


def main(argv: Sequence[str] | None = None) -> int:
    args, qt_args = parse_args(sys.argv[1:] if argv is None else argv)

    paths = AppPaths.default()
    try:
        paths.ensure()
    except CreativeStudioError as exc:
        print(f"{APP_NAME}: {exc.user_message}\n{exc}", file=sys.stderr)
        return 2

    store = SettingsStore(paths.settings_file)
    settings = store.load()
    effective = paths.with_cache_dir(settings.cache_dir)

    log_file = setup_logging(paths.log_dir, args.log_level or settings.log_level)
    exception_hook.install()
    log.info(
        "Starting %s %s (Python %s, %s)",
        APP_NAME, __version__, platform.python_version(), platform.platform(),
    )
    log.info("Settings: %s | Logs: %s | Cache: %s", paths.settings_file, log_file, effective.cache_dir)

    context = AppContext.create(paths, store, settings)
    try:
        return _run_gui(args, qt_args, context)
    finally:
        context.shutdown()


def _run_gui(args: argparse.Namespace, qt_args: list[str], context: AppContext) -> int:
    from PySide6.QtWidgets import QApplication

    from creative_studio.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([sys.argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ID)
    app.setApplicationVersion(__version__)

    window = MainWindow(context)
    window.show()
    if args.smoke_test:
        _arm_smoke_test(app, window)
    window.start()

    exit_code = app.exec()
    log.info("%s exited with code %s", APP_NAME, exit_code)
    if args.smoke_test and exit_code == 0:
        log.info("Smoke test passed: application launched, main window shown, FFmpeg check finished (%s)",
                 context.environment.status.state.value)
    return exit_code


def _arm_smoke_test(app, window) -> None:
    """Quit once the start-up FFmpeg check has finished; fail if it takes too long."""
    from PySide6.QtCore import QTimer

    from creative_studio.services.environment import FFmpegState

    def on_status(status) -> None:
        if status.state in (FFmpegState.AVAILABLE, FFmpegState.UNAVAILABLE):
            QTimer.singleShot(0, app.quit)

    window.env_signals.status_changed.connect(on_status)
    QTimer.singleShot(SMOKE_TEST_TIMEOUT_MS, lambda: (log.error("Smoke test timed out"), app.exit(3)))
