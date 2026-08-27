from __future__ import annotations
import logging
import shutil
from time import perf_counter
import unicodedata
from pathlib import Path
from .engine import OnlineEngineManager
from .adapter import SuwayomiAdapter
from .library import PinnedLibrary
from .keiyoushi_catalog import load_catalog
from .models import OnlineTitle

logger = logging.getLogger(__name__)

class OnlineBackend:
    """UI-free façade. Network schema operations are deliberately adapter-owned."""
    def __init__(self, engine: OnlineEngineManager | None = None) -> None:
        self.engine=engine or OnlineEngineManager(); self.library=PinnedLibrary(self.engine.root/'state'/'pinned.json'); self._adapter=SuwayomiAdapter(self.engine); self.performance_samples: list[dict[str, float | str]] = []
    def _timed(self, phase, function):
        started = perf_counter()
        try:
            return function()
        finally:
            elapsed = perf_counter() - started
            self.performance_samples.append({"phase": phase, "wall_seconds": elapsed})
            logger.debug("online_performance phase=%s wall_seconds=%.6f", phase, elapsed)
    @property
    def is_installed(self) -> bool: return self.engine.is_installed
    @property
    def install_size(self) -> int: return self.engine.install_size
    def start(self, **kwargs)->None:return self._timed("engine_start_to_ready", lambda: self._adapter.start(**kwargs))
    def stop(self)->None:self._adapter.stop()
    def resolve_server_url(self, url: str) -> str: return self._adapter.resolve_server_url(url)
    def extensions(self): return self._timed("extensions", self._adapter.extensions)
    def visual_catalog(self, *, force: bool = False, cancellation=None): return self._timed("catalog", lambda: load_catalog(self.engine.root, force=force, cancellation=cancellation))
    def install_extension(self,pkg_name:str):return self._adapter.install_extension(pkg_name)
    def update_extension(self,pkg_name:str):return self._adapter.update_extension(pkg_name)
    def uninstall_extension(self,pkg_name:str):return self._adapter.uninstall_extension(pkg_name)
    def sources_for_extension(self,extension):return self._adapter.sources_for_extension(extension)
    def source_for_extension(self,extension,**kwargs):return self._adapter.source_for_extension(extension,**kwargs)
    @staticmethod
    def _normalized_title(value: str) -> str:
        decomposed = unicodedata.normalize("NFKD", value)
        return " ".join("".join(char for char in decomposed if not unicodedata.combining(char)).casefold().split())
    def search(self,source_id:str|int,query:str):
        # One controlled request only. If trusted metadata from an existing
        # pin knows this exact alias, query the source by its canonical title.
        # The current Suwayomi Manga fields do not expose aliases, so none are
        # fabricated and no external scraping is performed.
        normalized = self._normalized_title(query)
        canonical = query
        for title in self.library.list():
            if title.source_id == str(source_id) and normalized in {self._normalized_title(alias) for alias in title.aliases}:
                canonical = title.title
                break
        return self._timed("search", lambda: self._adapter.search(source_id,canonical))
    def browse(self,source_id:str|int):return self._timed("browse_popular", lambda: self._adapter.browse(source_id))
    def refresh_chapters(self,title):
        chapters = self._timed("chapters", lambda: self._adapter.refresh_chapters(title)); self.library.record_refresh(title, chapters); return chapters
    def download_chapter(self, chapter, **kwargs):
        self._adapter.last_download_metrics = {}
        try:
            return self._timed("download", lambda: self._adapter.download_chapter(chapter, **kwargs))
        finally:
            for phase, elapsed in self._adapter.last_download_metrics.items():
                self.performance_samples.append({"phase": f"download_{phase}", "wall_seconds": elapsed})
                logger.debug("online_performance phase=download_%s wall_seconds=%.6f", phase, elapsed)
    def pin_title(self,title:OnlineTitle)->None:self.library.pin(title)
    def unpin_title(self,title:OnlineTitle)->None:self.library.unpin(title)
    def list_pinned_titles(self)->tuple[OnlineTitle,...]:return self.library.list()
    def list_pinned_records(self): return self.library.records()
    def record_import(self,title,chapter)->None:self.library.record_import(title, chapter)
    def remove_component(self) -> None:
        """Remove binaries and transient server data without touching LobiStitch pins."""
        self.stop()
        # Staging can already be referenced by a LobiStitch project, so it is
        # treated as user input and is deliberately never removed here.
        for name in ("engine", "jre", "data", "downloads", "logs"):
            shutil.rmtree(self.engine.root / name, ignore_errors=True)
