"""Common multi-chapter domain used by local and Online imports.

The existing image -> analysis -> review -> production pipeline remains a
single-chapter pipeline.  This module only owns the project-level documents
that select which chapter is currently feeding that pipeline.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Iterable

from .image_io import SUPPORTED_EXTENSIONS, load_image_items, natural_sort_key
from .models import ImageItem, WatermarkPlacement
from .stitcher import ChapterPlan


class ChapterOrigin(StrEnum):
    LOCAL = "local"
    ONLINE = "online"


class ChapterState(StrEnum):
    IMPORTED = "imported"
    QUEUED = "queued"
    ANALYZING = "analyzing"
    ANALYZED = "analyzed"
    NEEDS_REVIEW = "needs_review"
    READY = "ready"
    CANCELLED = "cancelled"
    FAILED = "failed"
    INTERRUPTED = "interrupted"

    @property
    def label(self) -> str:
        return {
            self.IMPORTED: "Importado",
            self.QUEUED: "Na fila",
            self.ANALYZING: "Analisando",
            self.ANALYZED: "Analisado",
            self.NEEDS_REVIEW: "Revisão necessária",
            self.READY: "Pronto",
            self.CANCELLED: "Cancelado",
            self.FAILED: "Falhou",
            self.INTERRUPTED: "Interrompido",
        }[self]


@dataclass
class ChapterDocument:
    chapter_id: str
    name: str
    origin: ChapterOrigin
    items: list[ImageItem] = field(default_factory=list)
    number: str = ""
    work_title: str = ""
    source_id: str = ""
    package_name: str = ""
    manga_id: str = ""
    remote_chapter_id: str = ""
    source_order: str = ""
    scanlator: str = ""
    state: ChapterState = ChapterState.IMPORTED
    queue_position: int | None = None
    error: str = ""
    stale_reasons: list[str] = field(default_factory=list)
    output_subdirectory: str = ""
    plan: ChapterPlan | None = None
    placements: dict[int, WatermarkPlacement] = field(default_factory=dict)
    analyzed_fingerprints: dict[Path, dict[str, int | str]] = field(default_factory=dict)

    @property
    def page_count(self) -> int:
        return len(self.items)

    @property
    def stable_online_key(self) -> tuple[str, str, str] | None:
        if self.origin is not ChapterOrigin.ONLINE:
            return None
        return self.source_id, self.manga_id, self.chapter_id

    @property
    def display_name(self) -> str:
        if self.number:
            return f"Cap. {self.number}" + (f" — {self.name}" if self.name and self.name != self.number else "")
        return self.name or "Capítulo"


def stable_local_chapter_id(directory: Path, items: Iterable[ImageItem]) -> str:
    digest = hashlib.sha256()
    digest.update(str(directory.resolve()).casefold().encode("utf-8"))
    for item in items:
        digest.update(str(item.path.resolve()).casefold().encode("utf-8"))
    return f"local-{digest.hexdigest()[:20]}"


def stable_online_chapter_id(source_id: str, manga_id: str, chapter_id: str) -> str:
    raw = f"{source_id}\0{manga_id}\0{chapter_id}".encode("utf-8")
    return f"online-{hashlib.sha256(raw).hexdigest()[:20]}"


def image_paths_in(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    try:
        return sorted(
            (path for path in directory.iterdir() if path.is_file() and path.suffix.casefold() in SUPPORTED_EXTENSIONS),
            key=lambda path: natural_sort_key(path.name),
        )
    except OSError:
        return []


def discover_chapter_directories(root: str | Path) -> list[Path]:
    """Return valid immediate chapter directories without guessing nesting."""
    directory = Path(root).resolve()
    if not directory.is_dir():
        return []
    try:
        children = sorted((path for path in directory.iterdir() if path.is_dir()), key=lambda path: natural_sort_key(path.name))
    except OSError:
        return []
    valid_children = [path for path in children if image_paths_in(path)]
    if valid_children:
        return valid_children
    return [directory] if image_paths_in(directory) else []


def load_local_chapter_directories(directories: Iterable[str | Path]) -> tuple[list[ChapterDocument], list[str]]:
    documents: list[ChapterDocument] = []
    errors: list[str] = []
    seen: set[Path] = set()
    ordered = sorted((Path(value).resolve() for value in directories), key=lambda path: natural_sort_key(path.name))
    for directory in ordered:
        if directory in seen:
            continue
        seen.add(directory)
        paths = image_paths_in(directory)
        if not paths:
            errors.append(f"Nenhuma imagem compatível em {directory}.")
            continue
        items, item_errors = load_image_items(paths)
        errors.extend(item_errors)
        if not items:
            continue
        documents.append(ChapterDocument(
            chapter_id=stable_local_chapter_id(directory, items),
            name=directory.name,
            origin=ChapterOrigin.LOCAL,
            items=items,
            output_subdirectory=directory.name,
        ))
    return documents, errors


_INVALID_WINDOWS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WINDOWS = {
    "CON", "PRN", "AUX", "NUL", *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


def safe_windows_component(value: str, fallback: str = "Capítulo") -> str:
    cleaned = _INVALID_WINDOWS.sub("_", value).strip().rstrip(". ")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = fallback
    if cleaned.upper() in _RESERVED_WINDOWS:
        cleaned = f"_{cleaned}"
    return cleaned[:120].rstrip(". ") or fallback


def chapter_output_path(root: str | Path, chapter: ChapterDocument, used: set[Path] | None = None) -> Path:
    """Choose a deterministic, collision-safe work/chapter output directory."""
    base = Path(root).resolve()
    work = safe_windows_component(chapter.work_title, "Obra")
    preferred = chapter.output_subdirectory or chapter.display_name
    chapter_name = safe_windows_component(preferred)
    candidate = base / work / chapter_name
    occupied = used if used is not None else set()
    if candidate not in occupied:
        occupied.add(candidate)
        return candidate
    suffix = chapter.chapter_id.removeprefix("local-").removeprefix("online-")[:8]
    candidate = base / work / f"{chapter_name} [{suffix}]"
    counter = 2
    while candidate in occupied:
        candidate = base / work / f"{chapter_name} [{suffix}-{counter}]"
        counter += 1
    occupied.add(candidate)
    return candidate


class SequentialChapterQueue:
    """Small deterministic queue state; execution remains owned by MainWindow."""

    def __init__(self) -> None:
        self.pending: list[str] = []
        self.completed: list[str] = []
        self.current: str | None = None
        self.stop_after_current = False

    def start(self, chapter_ids: Iterable[str]) -> None:
        self.pending = list(dict.fromkeys(chapter_ids))
        self.completed = []
        self.current = None
        self.stop_after_current = False

    def take_next(self) -> str | None:
        if self.current is not None or self.stop_after_current or not self.pending:
            return None
        self.current = self.pending.pop(0)
        return self.current

    def finish_current(self) -> None:
        if self.current is not None:
            self.completed.append(self.current)
        self.current = None

    def cancel_current(self) -> None:
        self.current = None

    def cancel_all(self) -> list[str]:
        cancelled = list(self.pending)
        self.pending.clear()
        self.stop_after_current = True
        return cancelled

    def remove_pending(self, chapter_ids: Iterable[str]) -> list[str]:
        """Remove only waiting entries; the current worker remains owned by MainWindow."""
        requested = set(chapter_ids)
        removed = [chapter_id for chapter_id in self.pending if chapter_id in requested]
        self.pending = [chapter_id for chapter_id in self.pending if chapter_id not in requested]
        return removed

    @property
    def total(self) -> int:
        return len(self.completed) + len(self.pending) + (1 if self.current else 0)

    @property
    def current_ordinal(self) -> int:
        return len(self.completed) + (1 if self.current else 0)
