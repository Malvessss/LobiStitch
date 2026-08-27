"""Small native first-use dialog for optional semantic checkpoints."""

from __future__ import annotations

from threading import Event

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from ..identity import environment_value, set_environment_value
from ..model_manager import MODEL_SPECS, ModelDownloadCancelled, configure_semantic_environment, describe_download_error, download_model, model_label


class _DownloadWorker(QThread):
    progress = Signal(str, int, int)
    model_installed = Signal(str)
    finished_with_error = Signal(str, str)
    finished_successfully = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.cancelled = Event()

    def run(self) -> None:
        try:
            for spec in MODEL_SPECS:
                download_model(spec, progress=self.progress.emit, cancelled=self.cancelled.is_set)
                self.model_installed.emit(spec.key)
            self.finished_successfully.emit()
        except ModelDownloadCancelled:
            self.finished_with_error.emit("", "Download cancelado. A análise semântica continua desativada.")
        except Exception as error:  # visible, bounded first-use failure
            self.finished_with_error.emit(spec.key, describe_download_error(spec, error))


class SemanticModelSetupDialog(QDialog):
    """Offer download, honest fallback, or startup cancellation without a console."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Modelos de detecção")
        self.setModal(True)
        self.setMinimumWidth(440)
        self._worker: _DownloadWorker | None = None
        self._installed_models: list[str] = []
        layout = QVBoxLayout(self)
        self.message = QLabel(
            "Os modelos de detecção de texto e balões ainda não estão instalados.\n\n"
            "Você pode baixá-los agora ou continuar com a análise visual limitada."
        )
        self.message.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.buttons = QDialogButtonBox()
        self.download_button = self.buttons.addButton("Baixar agora", QDialogButtonBox.ButtonRole.AcceptRole)
        self.fallback_button = self.buttons.addButton("Continuar sem detecção semântica", QDialogButtonBox.ButtonRole.ActionRole)
        self.cancel_button = self.buttons.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(self.message)
        layout.addWidget(self.progress)
        layout.addWidget(self.buttons)
        self.download_button.clicked.connect(self._download)
        self.fallback_button.clicked.connect(self._continue_without_models)
        self.cancel_button.clicked.connect(self.reject)

    def _download(self) -> None:
        self.download_button.setEnabled(False)
        self.fallback_button.setEnabled(False)
        self.cancel_button.setText("Cancelar download")
        self.cancel_button.clicked.disconnect()
        self.cancel_button.clicked.connect(self._cancel_download)
        self.progress.setVisible(True)
        self._worker = _DownloadWorker(self)
        self._installed_models = []
        self._worker.progress.connect(self._progress)
        self._worker.model_installed.connect(self._model_installed)
        self._worker.finished_successfully.connect(self._downloaded)
        self._worker.finished_with_error.connect(self._download_failed)
        self._worker.start()

    def _progress(self, key: str, current: int, total: int) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(min(current, total))
        self.message.setText(f"Baixando {key}: {current / 1_000_000:.1f} de {total / 1_000_000:.1f} MB…")

    def _model_installed(self, key: str) -> None:
        if key not in self._installed_models:
            self._installed_models.append(key)

    def _cancel_download(self) -> None:
        if self._worker:
            self._worker.cancelled.set()
            self.cancel_button.setEnabled(False)

    def _downloaded(self) -> None:
        set_environment_value("SEMANTIC_DISABLED", "0")
        configure_semantic_environment()
        self.accept()

    def _download_failed(self, key: str, message: str) -> None:
        self._worker = None
        self.progress.setVisible(False)
        installed = ""
        if self._installed_models:
            installed_labels = ", ".join(
                model_label(next(spec for spec in MODEL_SPECS if spec.key == installed_key))
                for installed_key in self._installed_models
            )
            installed = f"{installed_labels.capitalize()} foi instalado e será mantido.\n\n"
        self.message.setText(installed + message)
        self.download_button.setEnabled(True)
        self.fallback_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.cancel_button.setText("Cancelar")
        self.cancel_button.clicked.disconnect()
        self.cancel_button.clicked.connect(self.reject)

    def _continue_without_models(self) -> None:
        set_environment_value("SEMANTIC_DISABLED", "1")
        self.accept()

    def reject(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancelled.set()
            return
        super().reject()


def ensure_models_or_fallback(parent: QWidget) -> bool:
    """Return False only when startup was explicitly cancelled by the user."""
    if environment_value("SEMANTIC_DISABLED", "0") == "1":
        return True
    configured = configure_semantic_environment()
    if all(configured.values()):
        set_environment_value("SEMANTIC_DISABLED", "0")
        return True
    return SemanticModelSetupDialog(parent).exec() == QDialog.DialogCode.Accepted
