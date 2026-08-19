from __future__ import annotations

import sys
import logging

from PySide6.QtWidgets import QApplication

from .diagnostics import configure_logging
from .ui.main_window import MainWindow
from .version import VERSION_LABEL


logger = logging.getLogger(__name__)


def run() -> int:
    log_path = configure_logging()
    logger.info("Iniciando %s; log=%s", VERSION_LABEL, log_path or "indisponível")
    app = QApplication(sys.argv)
    app.setApplicationName("LobiStitch")
    app.setApplicationDisplayName(VERSION_LABEL)
    app.setApplicationVersion("0.7.0-beta.1")
    # QSettings intentionally keeps the legacy identifiers in MainWindow so
    # existing Smart Stitch preferences remain available in this beta.
    window = MainWindow()
    window.show()
    return app.exec()
