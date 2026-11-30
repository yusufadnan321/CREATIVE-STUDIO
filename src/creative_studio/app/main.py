"""Application bootstrap.

Start-up order:
1. resolve directories, 2. load settings, 3. configure logging,
4. install exception hooks, 5. create the Qt application and main window.

``--smoke-test`` starts the full application, shows the window, and exits with code 0
once the event loop is running. It is used to verify that the app launches.
"""

from __future__ import annotations

import argparse
import logging
import platform
import sys
from collections.abc import Sequence

from creative_studio import APP_ID, APP_NAME, __version__
from creative_studio.app import exception_hook
from creative_studio.app.logging_setup import setup_logging
from creative_studio.errors import CreativeStudioError
from creative_studio.storage.paths import AppPaths
from creative_studio.storage.settings import SettingsStore

log = logging.getLogger(__name__)


def parse_args(argv: Sequence[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(prog="creative_studio", description=APP_NAME)
    parser.add_argument("--smoke-test", action="store_true", help="launch, then exit immediately")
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

    settings = SettingsStore(paths.settings_file).load()
    paths = paths.with_cache_dir(settings.cache_dir)

    log_file = setup_logging(paths.log_dir, args.log_level or settings.log_level)
    exception_hook.install()
    log.info(
        "Starting %s %s (Python %s, %s)",
        APP_NAME, __version__, platform.python_version(), platform.platform(),
    )
    log.info("Settings: %s | Logs: %s | Cache: %s", paths.settings_file, log_file, paths.cache_dir)

    return _run_gui(args, qt_args, paths)


def _run_gui(args: argparse.Namespace, qt_args: list[str], paths: AppPaths) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from creative_studio.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([sys.argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ID)
    app.setApplicationVersion(__version__)

    window = MainWindow(log_dir=paths.log_dir)
    window.show()

    if args.smoke_test:
        QTimer.singleShot(0, app.quit)

    exit_code = app.exec()
    log.info("%s exited with code %s", APP_NAME, exit_code)
    if args.smoke_test and exit_code == 0:
        log.info("Smoke test passed: application launched and main window was shown")
    return exit_code
