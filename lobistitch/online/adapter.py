"""Small, opt-in client for the isolated Suwayomi GraphQL sidecar."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

from ..image_io import load_image_items
from ..stitcher import CancellationToken, OperationCancelled
from .engine import OnlineEngineManager
from .models import DownloadedChapter, OnlineChapter, OnlineError, OnlineErrorCode, OnlineTitle


_EXTENSION_FIELDS = "pkgName versionName apkUrl jarUrl isInstalled hasUpdate source { nodes { id name displayName lang homeUrl } }"
_SOURCE_FIELDS = "id name displayName lang homeUrl"
_MANGA_FIELDS = "id sourceId url realUrl title author artist thumbnailUrl thumbnailUrlLastFetched status"
_CHAPTER_FIELDS = "id mangaId url realUrl name chapterNumber scanlator pageCount sourceOrder isDownloaded"


class SuwayomiAdapter:
    """Network boundary for MVP 0.9A.  Constructing it never starts Java."""

    def __init__(self, engine: OnlineEngineManager, *, timeout: float = 30.0) -> None:
        self.engine = engine
        self.timeout = timeout
        self.last_download_metrics: dict[str, float] = {}

    @property
    def endpoint(self) -> str:
        if self.engine.port is None:
            raise OnlineError(OnlineErrorCode.ENGINE_START_FAILED, "O motor online não está em execução.")
        return f"http://127.0.0.1:{self.engine.port}/api/graphql"

    def resolve_server_url(self, url: str) -> str:
        """Resolve a URL devolvida pelo servidor sem inferir uma URL da fonte."""
        return urllib.parse.urljoin(self.endpoint, url)

    def start(self, **kwargs: Any) -> None:
        self.engine.start(**kwargs)

    def stop(self) -> None:
        self.engine.stop()

    def _execute(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = json.dumps({"query": query, "variables": variables or {}}, ensure_ascii=False).encode("utf8")
        request = urllib.request.Request(self.endpoint, data=payload, headers={"Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                decoded = json.loads(response.read().decode("utf8"))
        except (OSError, ValueError, urllib.error.HTTPError) as error:
            raise OnlineError(OnlineErrorCode.ENGINE_START_FAILED, "Não foi possível comunicar com o Suwayomi local.", detail=str(error)) from error
        if decoded.get("errors"):
            detail = "; ".join(str(error.get("message", error)) for error in decoded["errors"])
            raise OnlineError(OnlineErrorCode.STORE_UNAVAILABLE, "O Suwayomi recusou a operação solicitada.", detail=detail)
        return decoded.get("data") or {}

    @staticmethod
    def _nodes(value: Any) -> list[dict[str, Any]]:
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            nodes = value.get("nodes", value.get("edges", []))
            if isinstance(nodes, list):
                return [item.get("node", item) for item in nodes if isinstance(item, dict)]
        return []

    def fetch_extensions(self) -> list[dict[str, Any]]:
        data = self._execute(f"mutation($input: FetchExtensionsInput!) {{ fetchExtensions(input: $input) {{ extensions {{ {_EXTENSION_FIELDS} }} }} }}", {"input": {}})
        return self._nodes(data.get("fetchExtensions", {}).get("extensions"))

    def extensions(self) -> list[dict[str, Any]]:
        data = self._execute(f"query {{ extensions(first: 2000) {{ nodes {{ {_EXTENSION_FIELDS} }} }} }}")
        return self._nodes(data.get("extensions"))

    def _change_extension(self, package_name: str, action: str) -> dict[str, Any]:
        if action not in {"install", "update", "uninstall"}:
            raise ValueError(f"Ação de extensão inválida: {action}")
        available = {str(item.get("pkgName")): item for item in self.fetch_extensions()}
        extension = available.get(package_name)
        if not extension:
            raise OnlineError(OnlineErrorCode.EXTENSION_NOT_INSTALLED, "A extensão selecionada não foi encontrada na loja configurada.", detail=package_name)
        if action == "install" and extension.get("isInstalled"):
            return extension
        data = self._execute("mutation($input: UpdateExtensionInput!) { updateExtension(input: $input) { extension { " + _EXTENSION_FIELDS + " } } }", {"input": {"id": package_name, "patch": {action: True}}})
        changed = data.get("updateExtension", {}).get("extension") or {}
        for candidate in self.extensions():
            if candidate.get("pkgName") == package_name:
                changed = candidate
                break
        expected_installed = action != "uninstall"
        if bool(changed.get("isInstalled")) != expected_installed:
            message = "A extensão não ficou instalada após a confirmação do Suwayomi." if expected_installed else "A extensão continuou instalada após a remoção solicitada."
            raise OnlineError(OnlineErrorCode.EXTENSION_NOT_INSTALLED, message, detail=package_name)
        return changed

    def install_extension(self, package_name: str) -> dict[str, Any]:
        return self._change_extension(package_name, "install")

    def update_extension(self, package_name: str) -> dict[str, Any]:
        return self._change_extension(package_name, "update")

    def uninstall_extension(self, package_name: str) -> dict[str, Any]:
        return self._change_extension(package_name, "uninstall")

    def sources_for_extension(self, extension: dict[str, Any]) -> tuple[dict[str, Any], ...]:
        sources = self._nodes(extension.get("source"))
        available = tuple(source for source in sources if source.get("id") is not None)
        if not available:
            raise OnlineError(OnlineErrorCode.SOURCE_UNAVAILABLE, "A extensão foi instalada, mas não disponibilizou uma fonte utilizável.", detail=str(extension.get("pkgName", "")))
        return available

    def source_for_extension(self, extension: dict[str, Any], *, preferred_languages: tuple[str, ...] = ("pt-BR", "en")) -> dict[str, Any]:
        sources = self.sources_for_extension(extension)
        normalized = {language.casefold(): index for index, language in enumerate(preferred_languages)}
        return min(sources, key=lambda source: normalized.get(str(source.get("lang", "")).casefold(), len(normalized)))

    def _fetch_source_manga(self, source_id: str | int, *, kind: str, query: str | None = None) -> tuple[OnlineTitle, ...]:
        if kind not in {"SEARCH", "POPULAR", "LATEST"}:
            raise ValueError(f"Tipo de consulta de fonte inválido: {kind}")
        try:
            # Suwayomi exposes source IDs as LongString scalars in GraphQL.
            request = {"source": str(source_id), "type": kind, "page": 1}
            if query is not None:
                request["query"] = query
            data = self._execute("mutation($input: FetchSourceMangaInput!) { fetchSourceManga(input: $input) { mangas { " + _MANGA_FIELDS + " } } }", {"input": request})
        except OnlineError as error:
            raise OnlineError(OnlineErrorCode.SEARCH_FAILED, "Não foi possível consultar obras nesta fonte.", detail=error.detail) from error
        mangas = self._nodes(data.get("fetchSourceManga", {}).get("mangas"))
        return tuple(self._title(item) for item in mangas)

    def search(self, source_id: str | int, query: str) -> tuple[OnlineTitle, ...]:
        return self._fetch_source_manga(source_id, kind="SEARCH", query=query)

    def browse(self, source_id: str | int) -> tuple[OnlineTitle, ...]:
        """Return the source's published popular list when it supports one."""
        return self._fetch_source_manga(source_id, kind="POPULAR")

    def refresh_chapters(self, title: OnlineTitle) -> tuple[OnlineChapter, ...]:
        try:
            data = self._execute("mutation($input: FetchMangaAndChaptersInput!) { fetchMangaAndChapters(input: $input) { chapters { " + _CHAPTER_FIELDS + " } } }", {"input": {"id": int(title.title_id), "fetchManga": True, "fetchChapters": True}})
        except OnlineError as error:
            raise OnlineError(OnlineErrorCode.CHAPTERS_FAILED, "Não foi possível atualizar os capítulos da obra fixada.", detail=error.detail) from error
        chapters = [self._chapter(item) for item in self._nodes(data.get("fetchMangaAndChapters", {}).get("chapters"))]
        return tuple(sorted(chapters, key=lambda item: (self._number(item.source_order), item.chapter_id)))

    def download_chapter(self, chapter: OnlineChapter, *, progress: Callable[[int, str], None] | None = None, cancellation: CancellationToken | None = None, timeout: float = 300.0) -> DownloadedChapter:
        self.last_download_metrics = {}
        if cancellation:
            cancellation.raise_if_cancelled()
        started = time.monotonic()
        metrics: dict[str, float] = {}
        enqueue_started = time.monotonic()
        self._execute("mutation($input: EnqueueChapterDownloadInput!) { enqueueChapterDownload(input: $input) { downloadStatus { __typename } } }", {"input": {"id": int(chapter.chapter_id)}})
        metrics["enqueue_seconds"] = time.monotonic() - enqueue_started
        native_started = time.monotonic()
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                if cancellation:
                    cancellation.raise_if_cancelled()
                current = self._chapter_by_id(chapter.chapter_id)
                if current.is_downloaded:
                    if progress: progress(100, "Download nativo concluído")
                    metrics["native_wait_seconds"] = time.monotonic() - native_started
                    staging_started = time.monotonic()
                    downloaded = self.stage_chapter(current, progress=progress, cancellation=cancellation)
                    metrics["staging_seconds"] = time.monotonic() - staging_started
                    return downloaded
                status = self._download_status(chapter.chapter_id)
                if status and status.get("state") == "ERROR":
                    raise OnlineError(OnlineErrorCode.DOWNLOAD_FAILED, "O downloader nativo reportou falha para este capítulo.", detail=str(status.get("tries", "")))
                if progress:
                    percentage = max(0, min(99, round(100 * float(status.get("progress", 0))))) if status else 0
                    message = f"Download nativo: {status.get('state', 'aguardando').casefold()}" if status else "Aguardando download nativo"
                    progress(percentage, message)
                time.sleep(.5)
        except OperationCancelled as error:
            self._execute("mutation($input: DequeueChapterDownloadInput!) { dequeueChapterDownload(input: $input) { downloadStatus { __typename } } }", {"input": {"id": int(chapter.chapter_id)}})
            raise OnlineError(OnlineErrorCode.DOWNLOAD_CANCELLED, "Download cancelado antes de preparar as páginas.") from error
        finally:
            metrics["total_seconds"] = time.monotonic() - started
            self.last_download_metrics = {name: round(value, 6) for name, value in metrics.items()}
        raise OnlineError(OnlineErrorCode.DOWNLOAD_FAILED, "O download nativo não terminou dentro do prazo configurado.")

    def stage_chapter(self, chapter: OnlineChapter, *, progress: Callable[[int, str], None] | None = None, cancellation: CancellationToken | None = None) -> DownloadedChapter:
        data = self._execute("mutation($input: FetchChapterPagesInput!) { fetchChapterPages(input: $input) { pages } }", {"input": {"chapterId": int(chapter.chapter_id)}})
        pages = data.get("fetchChapterPages", {}).get("pages") or []
        if not isinstance(pages, list) or not pages:
            raise OnlineError(OnlineErrorCode.DOWNLOAD_FAILED, "O Suwayomi não retornou páginas para o capítulo baixado.")
        source = re.sub(r"[^A-Za-z0-9._-]+", "_", chapter.title_id or "source")
        final_dir = self.engine.root / "staging" / source / f"{chapter.chapter_id}-{uuid.uuid4().hex}"
        work_dir = final_dir.with_name(final_dir.name + ".part")
        work_dir.mkdir(parents=True, exist_ok=False)
        try:
            ordered: list[Path] = []
            for index, page in enumerate(pages, start=1):
                if cancellation:
                    cancellation.raise_if_cancelled()
                target = work_dir / f"{index:04d}{self._page_suffix(str(page))}"
                self._download_to(str(page), target, cancellation)
                ordered.append(target)
                if progress: progress(round(100 * index / len(pages)), f"Preparando página {index}/{len(pages)}")
            items, errors = load_image_items(ordered)
            if errors or len(items) != len(ordered):
                raise OnlineError(OnlineErrorCode.DOWNLOAD_FAILED, "As páginas baixadas não são compatíveis com o importador de imagens.", detail="; ".join(errors))
            os.replace(work_dir, final_dir)
            return DownloadedChapter(chapter, tuple(final_dir / item.name for item in items), final_dir)
        except OperationCancelled as error:
            shutil.rmtree(work_dir, ignore_errors=True)
            raise OnlineError(OnlineErrorCode.DOWNLOAD_CANCELLED, "Preparação das páginas cancelada; nenhum capítulo foi publicado no staging.") from error
        except Exception:
            shutil.rmtree(work_dir, ignore_errors=True)
            raise

    def _chapter_by_id(self, chapter_id: str) -> OnlineChapter:
        data = self._execute("query($id: Int!) { chapter(id: $id) { " + _CHAPTER_FIELDS + " } }", {"id": int(chapter_id)})
        return self._chapter(data.get("chapter") or {})

    def _download_status(self, chapter_id: str) -> dict[str, Any] | None:
        data = self._execute("query { downloadStatus { queue { state progress tries position chapter { id } } } }")
        queue = data.get("downloadStatus", {}).get("queue") or []
        return next((item for item in queue if str(item.get("chapter", {}).get("id")) == str(chapter_id)), None)

    def _download_to(self, url: str, target: Path, cancellation: CancellationToken | None) -> Path:
        if cancellation:
            cancellation.raise_if_cancelled()
        full_url = self.resolve_server_url(url)
        part = target.with_suffix(target.suffix + ".part")
        part.unlink(missing_ok=True)
        try:
            request = urllib.request.Request(full_url, headers={"User-Agent": "LobiStitch/0.9A", "Accept": "image/*,application/octet-stream"})
            with urllib.request.urlopen(request, timeout=self.timeout) as remote, part.open("wb") as stream:
                while chunk := remote.read(1024 * 1024):
                    if cancellation:
                        cancellation.raise_if_cancelled()
                    stream.write(chunk)
            os.replace(part, target)
            return target
        except Exception:
            part.unlink(missing_ok=True)
            raise

    @staticmethod
    def _page_suffix(page: str) -> str:
        suffix = Path(urllib.parse.urlparse(page).path).suffix.casefold()
        return suffix if suffix in {".png", ".jpg", ".jpeg", ".webp"} else ".png"

    @staticmethod
    def _number(value: str) -> float:
        try: return float(value)
        except (TypeError, ValueError): return float("inf")

    @staticmethod
    def _title(value: dict[str, Any]) -> OnlineTitle:
        return OnlineTitle(str(value.get("sourceId", "")), str(value.get("id", "")), str(value.get("title", "")), str(value.get("realUrl") or value.get("url") or ""), str(value.get("thumbnailUrl") or ""), str(value.get("author") or ""), str(value.get("status") or ""), str(value.get("thumbnailUrlLastFetched") or ""))

    @staticmethod
    def _chapter(value: dict[str, Any]) -> OnlineChapter:
        return OnlineChapter(str(value.get("id", "")), str(value.get("mangaId", "")), str(value.get("name", "")), str(value.get("chapterNumber") or ""), str(value.get("scanlator") or ""), canonical_url=str(value.get("realUrl") or value.get("url") or ""), page_count=int(value.get("pageCount") or 0), source_order=str(value.get("sourceOrder") or ""), is_downloaded=bool(value.get("isDownloaded")))
