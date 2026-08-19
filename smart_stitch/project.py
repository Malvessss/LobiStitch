"""Small, versioned and inspectable LobiStitch project files.

Projects contain user decisions and lightweight planning metadata only.  They
never embed source pixels, detector models, semantic cache or exported files.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .image_io import load_image_item
from .models import CutCandidate, CutStatus, ImageItem, WatermarkPlacement


FORMAT_VERSION = 1
PROJECT_SUFFIX = ".smartstitch"
logger = logging.getLogger(__name__)


class ProjectError(ValueError):
    pass


@dataclass(frozen=True)
class ProjectLoadResult:
    path: Path
    payload: dict[str, Any]
    items: tuple[ImageItem, ...]
    missing_sources: tuple[str, ...] = ()
    changed_sources: tuple[str, ...] = ()

    @property
    def analysis_stale(self) -> bool:
        return bool(self.missing_sources or self.changed_sources)


def quick_fingerprint(path: Path) -> dict[str, int | str]:
    """Fingerprint metadata plus bounded content samples (at most 128 KiB)."""
    stat = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as source:
        first = source.read(64 * 1024)
        digest.update(first)
        if stat.st_size > len(first):
            source.seek(max(0, stat.st_size - 64 * 1024))
            digest.update(source.read(64 * 1024))
    digest.update(str(stat.st_size).encode("ascii"))
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sample_sha256": digest.hexdigest()}


def fingerprint_changed(expected: dict[str, Any] | None, current: dict[str, Any]) -> bool:
    """Conservative session/project check: metadata drift invalidates prior analysis."""
    if not expected:
        return True
    return any(expected.get(key) != current.get(key) for key in ("size", "mtime_ns", "sample_sha256"))


def _stored_path(source: Path, project_path: Path) -> dict[str, str]:
    source = source.resolve()
    base = project_path.resolve().parent
    try:
        relative = source.relative_to(base)
        return {"path": relative.as_posix(), "path_mode": "relative"}
    except ValueError:
        try:
            nearby = Path(os.path.relpath(source, base))
            leading_parents = sum(part == ".." for part in nearby.parts)
            if leading_parents <= 2:
                return {"path": nearby.as_posix(), "path_mode": "relative"}
        except ValueError:  # Different Windows drive.
            pass
        return {"path": str(source), "path_mode": "absolute"}


def resolve_source_path(record: dict[str, Any], project_path: Path) -> Path:
    raw = Path(str(record.get("path", "")))
    if record.get("path_mode") == "relative":
        return (project_path.parent / raw).resolve()
    return raw.resolve()


def payload_reference_path(payload: dict[str, Any], loaded_path: Path) -> Path:
    recovery_project = payload.get("recovery", {}).get("project_path") if isinstance(payload.get("recovery"), dict) else None
    return Path(recovery_project).resolve() if recovery_project else loaded_path.resolve()


def source_record(item: ImageItem, project_path: Path) -> dict[str, Any]:
    return {
        **_stored_path(item.path, project_path),
        "name": item.name,
        "width": item.width,
        "height": item.height,
        "format": item.image_format,
        "fingerprint": quick_fingerprint(item.path),
    }


def cut_record(cut: CutCandidate) -> dict[str, Any]:
    return {
        "ideal_y": cut.ideal_y,
        "current_y": cut.suggested_y,
        "score": cut.score,
        "risk": cut.risk,
        "status": cut.status.value,
        "reason": cut.reason,
        "automatic_y": cut.automatic_y,
        "automatic_status": cut.automatic_status.value if cut.automatic_status else None,
        "automatic_score": cut.automatic_score,
        "automatic_risk": cut.automatic_risk,
        "automatic_reason": cut.automatic_reason,
        "automatic_review_level": cut.automatic_review_level,
        "automatic_review_reasons": list(cut.automatic_review_reasons or []),
        "manual_max_override": cut.manual_max_override,
        "review_level": cut.review_level,
        "review_reasons": list(cut.review_reasons),
    }


def cut_from_record(record: dict[str, Any]) -> CutCandidate:
    try:
        return CutCandidate(
            ideal_y=int(record["ideal_y"]), suggested_y=int(record["current_y"]),
            score=record.get("score"), status=CutStatus(str(record["status"])), reason=str(record.get("reason", "Projeto restaurado.")),
            risk=record.get("risk"), semantic_status="project_restored",
            automatic_y=int(record.get("automatic_y", record["current_y"])),
            automatic_status=CutStatus(str(record.get("automatic_status") or record["status"])),
            automatic_score=record.get("automatic_score"), automatic_risk=record.get("automatic_risk"),
            automatic_reason=str(record.get("automatic_reason") or record.get("reason", "Projeto restaurado.")),
            automatic_review_level=str(record.get("automatic_review_level") or "none"),
            automatic_review_reasons=[str(value) for value in record.get("automatic_review_reasons", [])],
            manual_max_override=bool(record.get("manual_max_override", False)),
            review_level=str(record.get("review_level", "none")),
            review_reasons=[str(value) for value in record.get("review_reasons", [])],
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ProjectError("O projeto contém um corte inválido.") from error


def placement_record(placement: WatermarkPlacement) -> dict[str, Any]:
    return asdict(placement)


def placement_from_record(record: dict[str, Any]) -> WatermarkPlacement:
    allowed = WatermarkPlacement.__dataclass_fields__.keys()
    try:
        return WatermarkPlacement(**{key: value for key, value in record.items() if key in allowed})
    except (TypeError, ValueError) as error:
        raise ProjectError("O projeto contém uma posição de marca d'água inválida.") from error


def preserve_human_cuts(old_cuts: list[CutCandidate], new_cuts: list[CutCandidate], total_height: int, compatible_geometry: bool) -> tuple[list[CutCandidate], tuple[int, ...]]:
    """Carry final human decisions onto fresh automatic diagnostics when safe."""
    if not compatible_geometry or len(old_cuts) != len(new_cuts):
        return new_cuts, ()
    positions = [
        old.suggested_y if old.status in {CutStatus.MANUAL, CutStatus.REVIEWED_ACCEPTED} else new.suggested_y
        for old, new in zip(old_cuts, new_cuts)
    ]
    if positions != sorted(set(positions)) or not all(0 < value < total_height for value in positions):
        return new_cuts, ()
    result = list(new_cuts)
    preserved: list[int] = []
    for index, (old, new) in enumerate(zip(old_cuts, new_cuts)):
        if old.status not in {CutStatus.MANUAL, CutStatus.REVIEWED_ACCEPTED}:
            continue
        result[index] = replace(
            new, suggested_y=old.suggested_y, status=old.status,
            reason="Decisão humana preservada após reanálise compatível.",
            manual_max_override=old.manual_max_override,
            review_level=old.review_level, review_reasons=list(old.review_reasons),
        )
        preserved.append(index)
    return result, tuple(preserved)


def build_payload(
    *, project_path: Path, sources: list[ImageItem], planning: dict[str, Any],
    cuts: list[CutCandidate], production: dict[str, Any], watermark: dict[str, Any],
    placements: list[WatermarkPlacement], interface: dict[str, Any] | None = None,
) -> dict[str, Any]:
    watermark_data = dict(watermark)
    watermark_image = str(watermark_data.pop("image_path", "") or "")
    if watermark_image:
        watermark_data["image_path_ref"] = _stored_path(Path(watermark_image), project_path)
    return {
        "format_version": FORMAT_VERSION,
        "saved_at": datetime.now(timezone.utc).isoformat(),
        "sources": [source_record(item, project_path) for item in sources],
        "planning": planning,
        "cuts": [cut_record(cut) for cut in cuts],
        "production": production,
        "watermark": {**watermark_data, "placements": [placement_record(item) for item in placements]},
        "interface": interface or {},
    }


def save_payload(path: str | Path, payload: dict[str, Any]) -> Path:
    destination = Path(path).resolve()
    if destination.suffix.casefold() != PROJECT_SUFFIX:
        destination = destination.with_suffix(PROJECT_SUFFIX)
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    # Validate before touching the destination.
    decoded = json.loads(data)
    if decoded.get("format_version") != FORMAT_VERSION:
        raise ProjectError("Versão interna do projeto inválida.")
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination.stem}_", suffix=".tmp", dir=destination.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        logger.exception("Falha no salvamento atômico do projeto %s", destination)
        raise
    logger.info("Projeto salvo: %s", destination)
    return destination


def load_project(path: str | Path) -> ProjectLoadResult:
    project_path = Path(path).resolve()
    try:
        payload = json.loads(project_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        logger.warning("Projeto inválido ou ilegível %s: %s", project_path, error)
        raise ProjectError(f"Não foi possível ler o projeto: {error}") from error
    version = payload.get("format_version")
    if version != FORMAT_VERSION:
        raise ProjectError(f"Versão de projeto não suportada: {version!r}. Esta versão aceita somente {FORMAT_VERSION}.")
    if not isinstance(payload.get("sources"), list) or not isinstance(payload.get("planning", {}), dict):
        raise ProjectError("Estrutura de projeto inválida.")
    items: list[ImageItem] = []
    missing: list[str] = []
    changed: list[str] = []
    reference_path = payload_reference_path(payload, project_path)
    for record in payload["sources"]:
        source_path = resolve_source_path(record, reference_path)
        if not source_path.is_file():
            missing.append(str(source_path))
            continue
        try:
            item = load_image_item(source_path)
            current = quick_fingerprint(source_path)
        except (OSError, ValueError):
            changed.append(str(source_path))
            continue
        expected = record.get("fingerprint", {})
        if item.width != record.get("width") or item.height != record.get("height") or fingerprint_changed(expected, current):
            changed.append(str(source_path))
        items.append(item)
    result = ProjectLoadResult(project_path, payload, tuple(items), tuple(missing), tuple(changed))
    logger.info("Projeto aberto: %s; fontes=%d ausentes=%d alteradas=%d", project_path, len(items), len(missing), len(changed))
    return result


def relink_missing_sources(payload: dict[str, Any], project_path: Path, directory: str | Path) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Relink by original basename and fingerprint; ambiguous/mismatched files remain missing."""
    root = Path(directory).resolve()
    unresolved: list[str] = []
    updated = json.loads(json.dumps(payload))
    reference_path = payload_reference_path(updated, project_path)
    for record in updated.get("sources", []):
        current = resolve_source_path(record, reference_path)
        if current.is_file():
            continue
        candidate = root / str(record.get("name", Path(str(record.get("path", ""))).name))
        if not candidate.is_file():
            unresolved.append(str(current))
            continue
        try:
            item = load_image_item(candidate)
            fingerprint = quick_fingerprint(candidate)
        except (OSError, ValueError):
            unresolved.append(str(current))
            continue
        expected = record.get("fingerprint", {})
        if item.width != record.get("width") or item.height != record.get("height") or fingerprint.get("sample_sha256") != expected.get("sample_sha256"):
            unresolved.append(str(current))
            continue
        record.update(_stored_path(candidate, reference_path))
    return updated, tuple(unresolved)


def recovery_directory() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SmartStitch" / "recovery"


def recovery_path(project_path: Path | None, session_id: str) -> Path:
    identity = str(project_path.resolve()) if project_path else f"untitled:{session_id}"
    name = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
    return recovery_directory() / f"{name}.smartstitch"


def newer_recoveries() -> list[Path]:
    root = recovery_directory()
    if not root.is_dir():
        return []
    candidates: list[Path] = []
    for path in root.glob(f"*{PROJECT_SUFFIX}"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("format_version") != FORMAT_VERSION:
                continue
            project_value = payload.get("recovery", {}).get("project_path")
            project_path = Path(project_value).resolve() if project_value else None
            if project_path and project_path.is_file() and path.stat().st_mtime_ns <= project_path.stat().st_mtime_ns:
                continue
            candidates.append(path)
        except (OSError, ValueError, TypeError):
            logger.warning("Recuperação inválida ignorada: %s", path)
    return sorted(candidates, key=lambda path: path.stat().st_mtime_ns, reverse=True)
