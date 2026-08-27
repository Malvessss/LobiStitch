from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys
import types
from urllib.error import HTTPError

import pytest
from PySide6.QtWidgets import QApplication

from tools import build_windows
from lobistitch import model_manager
from lobistitch.model_manager import ModelDownloadCancelled, ModelSpec, ModelValidationError, describe_download_error, download_model, is_valid_model
from lobistitch.runtime_paths import RuntimePaths, runtime_paths


def test_candidate_metadata_uses_the_09_beta3_identity_and_excludes_both_models() -> None:
    root = Path(__file__).resolve().parents[1]
    build_script = (root / "tools" / "build_windows.py").read_text(encoding="utf-8")
    notices = (root / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")

    assert "LobiStitch-0.9-beta.3-candidate-windows-x64.zip" in build_script
    assert "já existe e não será sobrescrito" in build_script
    assert '"best.pt"' in build_script
    assert "LobiStitch 0.9 Beta 3" in notices
    assert "LobiStitch 0.9 Beta 3 Candidate" not in notices
    assert "Suwayomi Server" in notices
    assert "Eclipse Temurin JRE" in notices
    assert "Keiyoushi" in notices


def test_pyinstaller_build_uses_only_python_and_windows_dll_search_roots(monkeypatch) -> None:
    captured: dict[str, str] = {}
    fake_package = types.ModuleType("PyInstaller")
    fake_package.__path__ = []  # type: ignore[attr-defined]
    fake_main = types.ModuleType("PyInstaller.__main__")

    def fake_run(_arguments: list[str]) -> None:
        captured["path"] = os.environ["PATH"]

    fake_main.run = fake_run  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "PyInstaller", fake_package)
    monkeypatch.setitem(sys.modules, "PyInstaller.__main__", fake_main)
    monkeypatch.setenv("PATH", r"C:\foreign\poppler;C:\foreign\libheif")

    build_windows.run_pyinstaller()

    roots = captured["path"].split(os.pathsep)
    assert roots[0] == str(Path(sys.executable).resolve().parent)
    assert not any("poppler" in root or "libheif" in root for root in roots)
    assert os.environ["PATH"] == r"C:\foreign\poppler;C:\foreign\libheif"


def test_bundle_audit_rejects_foreign_icu_runtime(tmp_path: Path, monkeypatch) -> None:
    app = tmp_path / "LobiStitch"
    internal = app / "_internal"
    internal.mkdir(parents=True)
    (internal / "icuuc.dll").touch()
    monkeypatch.setattr(build_windows, "APP", app)

    with pytest.raises(RuntimeError, match="Runtime externo contaminou o bundle"):
        build_windows.audit_bundle()


def _spec(data: bytes) -> ModelSpec:
    return ModelSpec("test", "test-model.bin", "https://example.invalid/test-model.bin", hashlib.sha256(data).hexdigest(), len(data))


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_model_validation_checks_size_and_sha256(tmp_path: Path) -> None:
    data = b"valid-model"
    spec = _spec(data)
    path = tmp_path / spec.filename
    path.write_bytes(data)

    assert is_valid_model(path, spec)
    path.write_bytes(b"invalid")
    assert not is_valid_model(path, spec)


def test_download_model_is_atomic_and_reports_progress(tmp_path: Path, monkeypatch) -> None:
    data = b"model-bytes"
    spec = _spec(data)
    updates: list[tuple[str, int, int]] = []

    class Response:
        headers = {"Content-Length": str(len(data))}
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self, _size: int) -> bytes:
            chunk, self.data = getattr(self, "data", data), b""
            return chunk

    monkeypatch.setattr(model_manager, "urlopen", lambda *_args, **_kwargs: Response())
    result = download_model(spec, destination=tmp_path / spec.filename, progress=lambda *args: updates.append(args))

    assert result.read_bytes() == data
    assert not result.with_suffix(result.suffix + ".part").exists()
    assert updates == [("test", len(data), len(data))]


def test_cancelled_download_never_leaves_a_partial_file(tmp_path: Path, monkeypatch) -> None:
    data = b"model-bytes"
    spec = _spec(data)

    class Response:
        headers = {"Content-Length": str(len(data))}
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self, _size: int) -> bytes: return data

    monkeypatch.setattr(model_manager, "urlopen", lambda *_args, **_kwargs: Response())
    target = tmp_path / spec.filename
    try:
        download_model(spec, destination=target, cancelled=lambda: True)
    except ModelDownloadCancelled:
        pass
    else:
        raise AssertionError("download cancelado deveria sinalizar ModelDownloadCancelled")
    assert not target.exists()
    assert not target.with_suffix(target.suffix + ".part").exists()


def test_http_404_names_the_failed_model_and_cleans_partial(tmp_path: Path, monkeypatch) -> None:
    spec = _spec(b"model-bytes")
    error = HTTPError(spec.url, 404, "Not Found", hdrs=None, fp=None)
    monkeypatch.setattr(model_manager, "urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(error))
    target = tmp_path / spec.filename

    try:
        download_model(spec, destination=target)
    except HTTPError as caught:
        message = describe_download_error(spec, caught)
    else:
        raise AssertionError("HTTP 404 deveria propagar para a interface")

    assert "modelo de detecção de balões" in message
    assert "HTTP 404" in message
    assert not target.exists()
    assert not target.with_suffix(target.suffix + ".part").exists()


def test_invalid_hash_cleans_partial_and_preserves_no_final_file(tmp_path: Path, monkeypatch) -> None:
    spec = _spec(b"expected")

    class Response:
        headers = {"Content-Length": "5"}
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self, _size: int) -> bytes:
            chunk, self.data = getattr(self, "data", b"wrong"), b""
            return chunk

    monkeypatch.setattr(model_manager, "urlopen", lambda *_args, **_kwargs: Response())
    target = tmp_path / spec.filename
    try:
        download_model(spec, destination=target)
    except ModelValidationError:
        pass
    else:
        raise AssertionError("hash incorreto deveria impedir a instalação")
    assert not target.exists()
    assert not target.with_suffix(target.suffix + ".part").exists()


def test_first_model_survives_when_second_model_fails(tmp_path: Path, monkeypatch) -> None:
    first_data, second_data = b"ctd", b"balloon"
    first = ModelSpec("ctd", "ctd.bin", "https://example.invalid/ctd", hashlib.sha256(first_data).hexdigest(), len(first_data))
    second = ModelSpec("balloon", "balloon.bin", "https://example.invalid/balloon", hashlib.sha256(second_data).hexdigest(), len(second_data))

    class Response:
        headers = {"Content-Length": str(len(first_data))}
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self, _size: int) -> bytes:
            chunk, self.data = getattr(self, "data", first_data), b""
            return chunk

    def fake_urlopen(request, **_kwargs):
        if request.full_url == first.url:
            return Response()
        raise HTTPError(second.url, 404, "Not Found", hdrs=None, fp=None)

    monkeypatch.setattr(model_manager, "urlopen", fake_urlopen)
    first_target, second_target = tmp_path / first.filename, tmp_path / second.filename
    assert download_model(first, destination=first_target) == first_target
    try:
        download_model(second, destination=second_target)
    except HTTPError:
        pass
    else:
        raise AssertionError("segundo modelo deveria falhar")
    assert is_valid_model(first_target, first)
    assert not second_target.exists()
    assert not second_target.with_suffix(second_target.suffix + ".part").exists()


def test_retry_reuses_valid_first_model_after_another_failure(tmp_path: Path, monkeypatch) -> None:
    data = b"already-valid"
    spec = _spec(data)
    target = tmp_path / spec.filename
    target.write_bytes(data)
    calls = 0

    def fail_if_called(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise AssertionError("modelo validado não deve ser baixado novamente no retry")

    monkeypatch.setattr(model_manager, "urlopen", fail_if_called)
    assert download_model(spec, destination=target) == target
    assert calls == 0


def test_model_dialog_reenables_download_after_a_specific_failure() -> None:
    from lobistitch.ui.model_setup import SemanticModelSetupDialog

    _app()
    dialog = SemanticModelSetupDialog()
    dialog.download_button.setEnabled(False)
    dialog.fallback_button.setEnabled(False)
    dialog._installed_models = ["ctd"]
    dialog._download_failed("balloon", "Não foi possível baixar o modelo de detecção de balões.\nO arquivo não foi encontrado no servidor (HTTP 404).")

    assert dialog.download_button.isEnabled()
    assert dialog.fallback_button.isEnabled()
    assert "foi instalado e será mantido" in dialog.message.text()
    assert "HTTP 404" in dialog.message.text()
    dialog.close()


def test_source_runtime_paths_are_relative_to_the_official_base() -> None:
    paths = runtime_paths()

    assert not paths.frozen
    assert paths.application_root.name == "LobiStitch"
    assert paths.worker_python.name == "python.exe"
    assert "Smart stitch" not in str(paths.application_root)
    assert "Beta Publish" not in str(paths.application_root)


def test_worker_settings_stay_under_current_lobistitch_data_root(tmp_path: Path, monkeypatch) -> None:
    data_root = tmp_path / "LobiStitch"
    worker = tmp_path / "bundle" / "worker-python" / "python.exe"
    worker.parent.mkdir(parents=True)
    worker.touch()
    ctd_repo = tmp_path / "bundle" / "comic-text-detector"
    ctd_repo.mkdir(parents=True)
    paths = RuntimePaths(True, tmp_path / "bundle", tmp_path / "bundle", worker, ctd_repo)

    monkeypatch.setattr(model_manager, "local_data_directory", lambda: data_root)
    monkeypatch.setattr(model_manager, "locate_model", lambda *_args, **_kwargs: None)
    monkeypatch.delenv("YOLO_CONFIG_DIR", raising=False)
    configured = model_manager.configure_semantic_environment(paths)

    assert configured == {"ctd": None, "balloon": None}
    assert os.environ["YOLO_CONFIG_DIR"] == str(data_root)
    assert (data_root / "Ultralytics").is_dir()
    assert "SmartStitch" not in os.environ["YOLO_CONFIG_DIR"]
