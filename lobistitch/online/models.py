from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path


class OnlineErrorCode(StrEnum):
    ENGINE_NOT_INSTALLED = "ENGINE_NOT_INSTALLED"
    ENGINE_START_FAILED = "ENGINE_START_FAILED"
    ENGINE_TIMEOUT = "ENGINE_TIMEOUT"
    ENGINE_INCOMPATIBLE = "ENGINE_INCOMPATIBLE"
    STORE_UNAVAILABLE = "STORE_UNAVAILABLE"
    EXTENSION_NOT_INSTALLED = "EXTENSION_NOT_INSTALLED"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    SEARCH_FAILED = "SEARCH_FAILED"
    CHAPTERS_FAILED = "CHAPTERS_FAILED"
    DOWNLOAD_FAILED = "DOWNLOAD_FAILED"
    DOWNLOAD_CANCELLED = "DOWNLOAD_CANCELLED"


class OnlineError(RuntimeError):
    def __init__(self, code: OnlineErrorCode, message: str, *, detail: str = "") -> None:
        super().__init__(message); self.code = code; self.detail = detail


@dataclass(frozen=True)
class OnlineTitle:
    source_id: str; title_id: str; title: str; canonical_url: str = ""; cover_url: str = ""; author: str = ""; status: str = ""; cover_updated: str = ""; aliases: tuple[str, ...] = ()

    def payload(self) -> dict[str, str]: return asdict(self)


@dataclass(frozen=True)
class OnlineChapter:
    chapter_id: str; title_id: str; name: str; number: str = ""; scanlator: str = ""; published_at: str = ""; canonical_url: str = ""; page_count: int = 0; source_order: str = ""; is_downloaded: bool = False


@dataclass(frozen=True)
class DownloadedChapter:
    chapter: OnlineChapter; ordered_pages: tuple[Path, ...]; source_directory: Path; title: OnlineTitle | None = None; separate_chapter: bool = False; package_name: str = ""


@dataclass(frozen=True)
class PinnedTitleRecord:
    """Local presentation metadata for a pin; content remains Suwayomi-owned."""

    title: OnlineTitle
    latest_known_chapter: str = ""
    chapter_count: int = 0
    refreshed_at: str = ""
    last_imported_chapter_id: str = ""
    last_imported_chapter_name: str = ""
    last_imported_at: str = ""
