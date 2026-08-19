from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from smart_stitch.diagnostics import log_directory
from smart_stitch.project import FORMAT_VERSION, PROJECT_SUFFIX
from smart_stitch.semantic import YoloBalloonSegmentationAdapter
from smart_stitch.ui.main_window import MainWindow
from smart_stitch.version import DISPLAY_VERSION, PRODUCT_NAME, VERSION, VERSION_LABEL


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_public_version_and_legacy_project_compatibility() -> None:
    assert PRODUCT_NAME == "LobiStitch"
    assert VERSION == "0.7.0-beta.2"
    assert DISPLAY_VERSION == "0.7.0 Beta 2"
    assert VERSION_LABEL == "LobiStitch 0.7.0 Beta 2"
    assert PROJECT_SUFFIX == ".smartstitch"
    assert FORMAT_VERSION == 1


def test_legacy_application_data_path_is_preserved(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert log_directory() == tmp_path / "SmartStitch" / "logs"


def test_main_window_exposes_beta_identity_and_about_action() -> None:
    _app()
    QSettings("SmartStitch", "SmartStitch").clear()
    window = MainWindow()
    try:
        assert window.windowTitle() == "LobiStitch — Sem projeto — 0.7.0 Beta 2"
        actions = [action.text() for action in window.menuBar().actions()]
        assert "Ajuda" in actions
        help_action = next(action for action in window.menuBar().actions() if action.text() == "Ajuda")
        help_menu = help_action.menu()
        assert help_menu is not None
        assert any(action.text() == "Sobre o LobiStitch…" for action in help_menu.actions())
    finally:
        window.close()


def test_portable_launchers_do_not_reference_development_paths() -> None:
    root = Path(__file__).resolve().parents[1]
    for filename in ("LobiStitch.cmd", "Configurar detectores.cmd"):
        content = (root / filename).read_text(encoding="utf-8")
        assert "C:\\Projetos" not in content
        assert "C:\\Users" not in content
        assert "%~dp0" in content


def test_balloon_subprocess_explicitly_disables_third_party_telemetry(monkeypatch, tmp_path: Path) -> None:
    python = tmp_path / "python.exe"
    model = tmp_path / "model.pt"
    python.write_bytes(b"runtime")
    model.write_bytes(b"weights")
    captured: dict[str, object] = {}

    class FakeProcess:
        def poll(self):
            return None

    def fake_popen(*args, **kwargs):
        captured.update(kwargs)
        return FakeProcess()

    monkeypatch.setattr("smart_stitch.semantic.subprocess.Popen", fake_popen)
    adapter = YoloBalloonSegmentationAdapter(python, model)
    adapter._ensure_process()
    environment = captured["env"]
    assert isinstance(environment, dict)
    assert environment["YOLO_OFFLINE"] == "true"
    assert environment["WANDB_MODE"] == "disabled"
    assert environment["WANDB_DISABLED"] == "true"
