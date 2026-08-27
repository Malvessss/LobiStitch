"""Local-first model discovery and verified download for semantic workers."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import logging
import os
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .identity import environment_value, legacy_local_data_directory, local_data_directory, set_environment_value
from .runtime_paths import RuntimePaths, runtime_paths


ProgressCallback = Callable[[str, int, int], None]
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelSpec:
    key: str
    filename: str
    url: str
    sha256: str
    expected_size: int


CTD_MODEL = ModelSpec(
    "ctd",
    "comictextdetector.pt.onnx",
    "https://github.com/zyddnys/manga-image-translator/releases/download/beta-0.2.1/comictextdetector.pt.onnx",
    "1a86ace74961413cbd650002e7bb4dcec4980ffa21b2f19b86933372071d718f",
    94_669_756,
)
BALLOON_MODEL = ModelSpec(
    "balloon",
    "best.pt",
    "https://huggingface.co/huyvux3005/manga109-segmentation-bubble/resolve/f9a4108c4955136a810e5e92207972f3fb3a65fd/best.pt?download=true",
    "4028152940f7c910f40192f46ede3b3f6c7129e5c76849c324d3564f8ac50198",
    12_003_405,
)
MODEL_SPECS = (CTD_MODEL, BALLOON_MODEL)


class ModelDownloadCancelled(RuntimeError):
    pass


class ModelValidationError(RuntimeError):
    pass


def model_directory() -> Path:
    return local_data_directory() / "models"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_valid_model(path: Path, spec: ModelSpec, *, verify_hash: bool = True) -> bool:
    if not path.is_file() or path.stat().st_size != spec.expected_size:
        return False
    return not verify_hash or sha256_file(path).casefold() == spec.sha256.casefold()


def _candidate_paths(spec: ModelSpec, paths: RuntimePaths) -> list[Path]:
    candidates = [model_directory() / spec.filename]
    explicit = environment_value("CTD_MODEL" if spec is CTD_MODEL else "BALLOON_MODEL")
    if explicit:
        candidates.append(Path(explicit))
    legacy = legacy_local_data_directory() / "models" / spec.filename
    candidates.append(legacy)
    # Source-only compatibility: existing developer models may be reused but
    # are never copied to a release or treated as bundle data.
    if not paths.frozen:
        candidates.append(paths.application_root / ".runtime" / "models" / spec.filename)
    # The first 0.8B build used a local descriptive name for the same pinned
    # upstream checkpoint. Reuse it when its full verification still passes.
    if spec is BALLOON_MODEL:
        legacy_filename = "manga109-balloon-yolo11n-seg.pt"
        candidates.extend(
            directory / legacy_filename
            for directory in (model_directory(), legacy_local_data_directory() / "models")
        )
        if not paths.frozen:
            candidates.append(paths.application_root / ".runtime" / "models" / legacy_filename)
    return list(dict.fromkeys(candidates))


def locate_model(spec: ModelSpec, paths: RuntimePaths | None = None) -> Path | None:
    resolved = paths or runtime_paths()
    for candidate in _candidate_paths(spec, resolved):
        if is_valid_model(candidate, spec):
            return candidate
    return None


def semantic_models_available(paths: RuntimePaths | None = None) -> bool:
    return all(locate_model(spec, paths) is not None for spec in MODEL_SPECS)


def model_label(spec: ModelSpec) -> str:
    return "modelo de detecção de texto (CTD)" if spec is CTD_MODEL else "modelo de detecção de balões"


def describe_download_error(spec: ModelSpec, error: Exception) -> str:
    """Give the UI a short actionable error without exposing download URLs."""
    label = model_label(spec)
    if isinstance(error, HTTPError):
        if error.code == 404:
            return f"Não foi possível baixar o {label}.\nO arquivo não foi encontrado no servidor (HTTP 404)."
        return f"Não foi possível baixar o {label}.\nO servidor respondeu HTTP {error.code}."
    if isinstance(error, ModelValidationError):
        return f"Não foi possível validar o {label}.\nO arquivo baixado não corresponde ao tamanho ou SHA-256 esperado."
    if isinstance(error, URLError):
        return f"Não foi possível baixar o {label}.\nVerifique a conexão com a internet e tente novamente."
    return f"Não foi possível baixar o {label}.\nTente novamente."


def configure_semantic_environment(paths: RuntimePaths | None = None) -> dict[str, Path | None]:
    """Configure only current-identity variables for this process.

    Explicit valid paths remain usable in source mode.  Frozen builds always
    use the worker Python packaged beside the exe and user-writable models.
    """
    resolved = paths or runtime_paths()
    ctd = locate_model(CTD_MODEL, resolved)
    balloon = locate_model(BALLOON_MODEL, resolved)
    if resolved.worker_python.is_file():
        set_environment_value("CTD_PYTHON", str(resolved.worker_python))
        set_environment_value("BALLOON_PYTHON", str(resolved.worker_python))
    if resolved.ctd_repository.is_dir():
        set_environment_value("CTD_REPO", str(resolved.ctd_repository))
    if ctd:
        set_environment_value("CTD_MODEL", str(ctd))
    if balloon:
        set_environment_value("BALLOON_MODEL", str(balloon))
    # Ultralytics otherwise creates its own roaming profile on first import.
    # Keep every mutable worker setting below the current LobiStitch identity.
    yolo_config_root = local_data_directory()
    # Ultralytics appends ``Ultralytics`` below YOLO_CONFIG_DIR itself.
    (yolo_config_root / "Ultralytics").mkdir(parents=True, exist_ok=True)
    os.environ["YOLO_CONFIG_DIR"] = str(yolo_config_root)
    set_environment_value("CTD_DEVICE", "cpu")
    set_environment_value("BALLOON_DEVICE", "cpu")
    return {"ctd": ctd, "balloon": balloon}


def download_model(
    spec: ModelSpec,
    *,
    destination: Path | None = None,
    progress: ProgressCallback | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> Path:
    """Download one checkpoint atomically, validating its exact size and hash."""
    target = (destination or model_directory() / spec.filename).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    if is_valid_model(target, spec):
        if progress:
            progress(spec.key, spec.expected_size, spec.expected_size)
        return target
    if partial.exists():
        partial.unlink()
    downloaded = 0
    try:
        request = Request(spec.url, headers={"User-Agent": "LobiStitch/0.9"})
        with urlopen(request, timeout=30) as response, partial.open("wb") as output:  # nosec B310: fixed manifests above
            total = int(response.headers.get("Content-Length", spec.expected_size) or spec.expected_size)
            while True:
                if cancelled and cancelled():
                    raise ModelDownloadCancelled("Download cancelado pelo usuário.")
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                downloaded += len(chunk)
                if progress:
                    progress(spec.key, downloaded, total)
        if not is_valid_model(partial, spec):
            raise ModelValidationError(f"O arquivo de {spec.filename} falhou na verificação de tamanho ou SHA-256.")
        os.replace(partial, target)
        return target
    except Exception:
        partial.unlink(missing_ok=True)
        logger.exception("Falha ao baixar %s de %s", spec.key, spec.url)
        raise
