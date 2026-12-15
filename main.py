"""Barcode Video Retrieval & Management System - Windows desktop entry point."""
from __future__ import annotations

import logging
import shutil
import sys
from datetime import datetime

from config import APP_NAME, resolve_paths, setup_logging

log = logging.getLogger("main")


def _install_excepthook(QMessageBox) -> None:
    def hook(exc_type, exc, tb):
        log.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        try:
            QMessageBox.critical(None, APP_NAME, "An unexpected problem occurred. The details were saved to "
                                                 "logs/app.log. If it keeps happening, restart the application.")
        except Exception:  # noqa: BLE001
            pass
    sys.excepthook = hook


def main(argv=None) -> int:
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)    # app lives in the tray; quits explicitly

    try:
        paths = resolve_paths()
    except PermissionError as exc:
        QMessageBox.critical(None, APP_NAME, str(exc))
        return 2
    setup_logging(paths.logs_dir)
    _install_excepthook(QMessageBox)
    log.info("==== %s starting ====", APP_NAME)

    from core.context import AppContext
    from core.errors import AppError
    try:
        ctx = AppContext.create(paths)
    except AppError as exc:
        log.error("Startup database failure: %s | %s", exc.user_message, exc.detail)
        box = QMessageBox(QMessageBox.Critical, APP_NAME,
                          "The database file could not be opened and may be damaged.\n\n"
                          "You can keep the damaged file (renamed) and start with an empty database, "
                          "then restore a backup from Settings > Restore database.", QMessageBox.NoButton)
        fresh = box.addButton("Start with empty database", QMessageBox.AcceptRole)
        box.addButton("Quit", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not fresh:
            return 1
        damaged = paths.db_file.with_name(f"database.damaged-{datetime.now():%Y%m%d_%H%M%S}.db")
        shutil.move(str(paths.db_file), str(damaged))
        log.warning("Damaged database moved to %s", damaged)
        ctx = AppContext.create(paths)

    from desktop.main_window import MainWindow
    window = MainWindow(ctx)
    from PySide6.QtWidgets import QSystemTrayIcon
    if ctx.settings.start_minimized and ctx.settings.run_in_background and QSystemTrayIcon.isSystemTrayAvailable():
        log.info("Started minimized to the system tray")
    else:
        window.showMaximized()
    return app.exec()


def _run_android() -> None:
    """On Android (Buildozer) this root main.py is the entry point; hand over to android/main.py."""
    import runpy
    from config import app_root
    runpy.run_path(str(app_root() / "android" / "main.py"), run_name="__main__")


if __name__ == "__main__":
    from config import is_android
    if is_android():
        _run_android()
    else:
        sys.exit(main())
