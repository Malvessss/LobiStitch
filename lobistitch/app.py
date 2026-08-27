from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from .diagnostics import configure_logging
from .identity import DISPLAY_VERSION, PRODUCT_NAME, migrate_local_data
from .model_manager import configure_semantic_environment
from .ui.main_window import MainWindow
from .ui.model_setup import ensure_models_or_fallback


def run() -> int:
    migration = migrate_local_data()
    configure_logging()
    configure_semantic_environment()
    app = QApplication(sys.argv)
    app.setApplicationName(PRODUCT_NAME)
    app.setApplicationDisplayName(f"{PRODUCT_NAME} {DISPLAY_VERSION}")
    app.setOrganizationName(PRODUCT_NAME)
    logging.getLogger(__name__).info("Inicialização %s %s; dados locais: %s", PRODUCT_NAME, DISPLAY_VERSION, migration.status)
    window = MainWindow()
    window.show()
    # The dialog is scheduled after showing the window, so first use remains a
    # native GUI path and never exposes a terminal.
    def prepare_optional_models() -> None:
        if not ensure_models_or_fallback(window):
            window.close()
            app.quit()
    QTimer.singleShot(0, prepare_optional_models)
    return app.exec()
