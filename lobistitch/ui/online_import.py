"""Opt-in online-import dialog.  It only coordinates the UI-free 0.9A API."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
import hashlib
import logging
from pathlib import Path
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QObject, QLocale, QSize, QThread, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
    QStyle, QTabWidget, QVBoxLayout, QWidget,
)

from ..online.models import DownloadedChapter, OnlineChapter, OnlineError, OnlineErrorCode, OnlineTitle
from ..online.service import OnlineBackend
from ..stitcher import CancellationToken, OperationCancelled


MANGADEX_PACKAGE = "eu.kanade.tachiyomi.extension.all.mangadex"
logger = logging.getLogger(__name__)


_LANGUAGE_NAMES = {
    "pt": "Português", "pt-br": "Português (Brasil)", "en": "Inglês",
    "es": "Espanhol", "ja": "Japonês", "ko": "Coreano", "zh": "Chinês",
    "fr": "Francês", "de": "Alemão", "it": "Italiano", "ru": "Russo",
    "id": "Indonésio", "vi": "Vietnamita", "th": "Tailandês", "tr": "Turco",
    "all": "Multi", "other": "Outros", "af": "Africâner", "ar": "Árabe",
    "az": "Azeri", "bn": "Bengali", "bg": "Búlgaro", "ca": "Catalão",
    "cs": "Tcheco", "da": "Dinamarquês", "el": "Grego", "fi": "Finlandês",
    "he": "Hebraico", "hi": "Hindi", "hu": "Húngaro", "ms": "Malaio",
    "nl": "Holandês", "no": "Norueguês", "pl": "Polonês", "ro": "Romeno",
    "sv": "Sueco", "ta": "Tâmil", "te": "Telugu", "uk": "Ucraniano",
}

_LANGUAGE_PRIORITY = ("pt-br", "pt", "en", "ko", "ja", "es", "zh", "fr", "de", "id", "all")
_MAX_COVER_BYTES = 8 * 1024 * 1024
_MAX_ICON_BYTES = 2 * 1024 * 1024


@dataclass
class _BatchEntry:
    chapter: OnlineChapter
    state: str = "Aguardando"
    progress: int = 0
    downloaded: DownloadedChapter | None = None
    error: str = ""


@dataclass(frozen=True)
class _CoverTarget:
    collection: str
    generation: int
    source_id: str
    title_id: str
    cache_path: Path


@dataclass(frozen=True)
class _IconTarget:
    generation: int
    package: str
    cache_path: Path


def _friendly_error(error: Exception) -> str:
    if isinstance(error, OnlineError):
        messages = {
            OnlineErrorCode.SOURCE_UNAVAILABLE: "A fonte não está disponível agora. Suas obras fixadas foram preservadas.",
            OnlineErrorCode.DOWNLOAD_CANCELLED: "O download foi cancelado sem publicar páginas parciais.",
            OnlineErrorCode.EXTENSION_NOT_INSTALLED: "Não foi possível preparar a fonte homologada.",
            OnlineErrorCode.SEARCH_FAILED: "A busca não pôde ser concluída nesta fonte.",
            OnlineErrorCode.CHAPTERS_FAILED: "Não foi possível atualizar os capítulos agora.",
            OnlineErrorCode.DOWNLOAD_FAILED: "Não foi possível baixar este capítulo com segurança.",
            OnlineErrorCode.ENGINE_TIMEOUT: "O componente local demorou mais que o esperado para iniciar.",
            OnlineErrorCode.ENGINE_NOT_INSTALLED: "O componente local não ficou disponível após a preparação.",
            OnlineErrorCode.ENGINE_INCOMPATIBLE: str(error),
            OnlineErrorCode.ENGINE_START_FAILED: str(error),
            OnlineErrorCode.STORE_UNAVAILABLE: str(error),
        }
        return messages.get(error.code, str(error))
    return f"Falha inesperada no componente online ({type(error).__name__}). Consulte os logs locais para obter detalhes."


class _OnlineWorker(QObject):
    progress = Signal(int, str)
    succeeded = Signal(object)
    failed = Signal(Exception)
    cancelled = Signal()
    finished = Signal()

    def __init__(self, operation: Callable[[Callable[[int, str], None], CancellationToken], object]) -> None:
        super().__init__()
        self.operation = operation
        self.cancellation = CancellationToken()

    @Slot()
    def run(self) -> None:
        try:
            result = self.operation(self.progress.emit, self.cancellation)
        except OperationCancelled:
            self.cancelled.emit()
        except OnlineError as error:
            if error.code == OnlineErrorCode.DOWNLOAD_CANCELLED:
                self.cancelled.emit()
            else:
                self.failed.emit(error)
        except Exception as error:  # UI boundary: backend errors are never raised into Qt.
            logger.exception("Falha não classificada na importação online")
            self.failed.emit(error)
        else:
            self.succeeded.emit(result)
        finally:
            self.finished.emit()


class ChapterPreviewDialog(QDialog):
    """Small, read-only staged-page viewer used before importing a chapter."""

    def __init__(self, downloaded: DownloadedChapter, parent: QWidget) -> None:
        super().__init__(parent)
        self.pages = downloaded.ordered_pages
        self.index = 0
        self.setWindowTitle(f"Visualizar capítulo — {downloaded.chapter.name or downloaded.chapter.number or 'capítulo'}")
        self.resize(760, 700)
        self.setMinimumSize(560, 440)
        layout = QVBoxLayout(self)
        self.caption = QLabel(); self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image = QLabel(); self.image.setObjectName("chapterPreviewImage"); self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.image.setScaledContents(False)
        self.page_scroll = QScrollArea(); self.page_scroll.setObjectName("chapterPreviewScroll")
        self.page_scroll.setWidget(self.image); self.page_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        controls = QHBoxLayout()
        self.previous = QPushButton("Anterior"); self.previous.clicked.connect(lambda: self._move(-1))
        self.next = QPushButton("Próxima"); self.next.clicked.connect(lambda: self._move(1))
        controls.addWidget(self.previous); controls.addStretch(); controls.addWidget(self.next)
        layout.addWidget(self.caption); layout.addWidget(self.page_scroll, 1); layout.addLayout(controls)
        self._show_page()

    def _move(self, amount: int) -> None:
        self.index = max(0, min(len(self.pages) - 1, self.index + amount)); self._show_page()

    def _show_page(self) -> None:
        page = self.pages[self.index]
        self._page_pixmap = QPixmap(str(page))
        self.caption.setText(f"Página {self.index + 1}/{len(self.pages)} · {Path(page).name}")
        self.previous.setEnabled(self.index > 0); self.next.setEnabled(self.index + 1 < len(self.pages))
        self._fit_page()

    def _fit_page(self) -> None:
        if self._page_pixmap.isNull():
            return
        viewport = self.page_scroll.viewport().size()
        if viewport.width() <= 0 or viewport.height() <= 0:
            return
        fitted = self._page_pixmap.scaled(viewport, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.image.setPixmap(fitted); self.image.resize(fitted.size())

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().resizeEvent(event)
        QTimer.singleShot(0, self._fit_page)


class OnlineImportDialog(QDialog):
    """Small modal surface for MangaDex only; no browser, login or marketplace."""

    def __init__(self, parent: QWidget, *, backend: OnlineBackend | None = None, import_pages: Callable[..., bool] | None = None) -> None:
        super().__init__(parent)
        self.backend = backend or OnlineBackend()
        self.import_pages = import_pages or (lambda _chapter, _completed: False)
        self._thread: QThread | None = None
        self._worker: _OnlineWorker | None = None
        self._success_callback: Callable[[object], None] | None = None
        self._source: dict[str, Any] | None = None
        self._sources: dict[str, dict[str, Any]] = {}
        self._sources_by_package: dict[str, list[dict[str, Any]]] = {}
        self._catalog_rows: list[dict[str, Any]] = []
        self._visual_by_package: dict[str, dict[str, Any]] = {}
        self._visual_by_source_id: dict[str, dict[str, Any]] = {}
        self._browse_generation = 0
        self._pending_browse: tuple[str, int] | None = None
        self._current_title: OnlineTitle | None = None
        self._close_requested = False
        self._stopping = False
        self._engine_stopped = False
        self._import_pending = False
        self._pending_download: tuple[OnlineTitle, DownloadedChapter] | None = None
        self._pending_batch_entry: _BatchEntry | None = None
        self._active_batch_entry: _BatchEntry | None = None
        self._batch_entries: list[_BatchEntry] = []
        self._batch_index = 0
        self._batch_cancel_requested = False
        self._batch_failed_entry: _BatchEntry | None = None
        self._batch_title: OnlineTitle | None = None
        # Network callbacks must never retain QListWidgetItem instances.  A
        # source change clears the C++ items immediately while replies may
        # still finish on the Qt event loop.
        self._cover_items: dict[str, list[_CoverTarget]] = {}
        self._cover_replies: dict[str, QNetworkReply] = {}
        self._icon_items: dict[str, list[_IconTarget]] = {}
        self._icon_replies: dict[str, QNetworkReply] = {}
        self._pins_generation = 0
        self._results_generation = 0
        self._catalog_generation = 0
        self._catalog_counts = {"catalog": 0, "parsed": 0, "model": 0, "visible": 0, "operational_only": 0}
        self._cover_manager = QNetworkAccessManager(self)
        self._cover_manager.finished.connect(self._cover_finished)
        self._correlation_id = uuid4().hex
        self._trace("dialog_opened")
        self._retry_pending = False
        self.setWindowTitle("Importar online")
        self.setModal(True)
        self.setMinimumSize(700, 520)
        self.resize(760, 560)
        self._build_ui()
        self._reload_pins()
        self._open_timer = QTimer(self)
        self._open_timer.setSingleShot(True)
        self._open_timer.timeout.connect(self._open_component)
        self._open_timer.start(0)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        heading = QLabel("Importar online")
        heading.setObjectName("sectionHeading")
        layout.addWidget(heading)
        self.notice = QLabel("Suas obras fixadas ficam disponíveis neste computador.")
        self.notice.setWordWrap(True)
        self.notice.setObjectName("sectionHint")
        layout.addWidget(self.notice)

        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.main_page = QWidget(); main_layout = QVBoxLayout(self.main_page)
        self.tabs = QTabWidget(); self.tabs.setObjectName("onlineTabs")
        self.pins_list = QListWidget(); self.pins_list.setObjectName("onlinePinsList"); self._configure_title_list(self.pins_list)
        self.pins_list.itemDoubleClicked.connect(self._open_pin)
        pins = QWidget(); pins_layout = QVBoxLayout(pins); pins_layout.addWidget(self.pins_list)
        pin_actions = QHBoxLayout()
        self.refresh_button = QPushButton("Atualizar capítulos")
        self.refresh_button.clicked.connect(self._refresh_selected_pin)
        self.view_button = QPushButton("Ver capítulos")
        self.view_button.clicked.connect(self._open_selected_pin)
        self.unpin_button = QPushButton("Desafixar")
        self.unpin_button.clicked.connect(self._unpin_selected)
        for button in (self.refresh_button, self.view_button, self.unpin_button): pin_actions.addWidget(button)
        pin_actions.addStretch(); pins_layout.addLayout(pin_actions)
        self.tabs.addTab(pins, "Fixadas")

        search = QWidget(); search_layout = QVBoxLayout(search)
        source_row = QHBoxLayout(); source_row.addWidget(QLabel("Fonte")); self.source_combo = QComboBox(); self.source_combo.setObjectName("onlineSourceCombo"); self.source_combo.currentIndexChanged.connect(self._source_extension_changed); source_row.addWidget(self.source_combo, 1); search_layout.addLayout(source_row)
        language_row = QHBoxLayout(); self.source_language_label = QLabel("Idioma"); language_row.addWidget(self.source_language_label); self.source_language_combo = QComboBox(); self.source_language_combo.setObjectName("onlineSourceLanguageCombo"); self.source_language_combo.currentIndexChanged.connect(self._source_language_changed); language_row.addWidget(self.source_language_combo, 1); search_layout.addLayout(language_row)
        variant_row = QHBoxLayout(); self.source_variant_label = QLabel("Source/variante"); variant_row.addWidget(self.source_variant_label); self.source_variant_combo = QComboBox(); self.source_variant_combo.setObjectName("onlineSourceVariantCombo"); self.source_variant_combo.currentIndexChanged.connect(self._source_variant_changed); variant_row.addWidget(self.source_variant_combo, 1); search_layout.addLayout(variant_row)
        search_row = QHBoxLayout(); self.query_edit = QLineEdit(); self.query_edit.setPlaceholderText("Digite o título para buscar")
        self.search_button = QPushButton("Buscar")
        self.search_button.clicked.connect(self._search)
        self.query_edit.returnPressed.connect(self._search)
        search_row.addWidget(self.query_edit, 1); search_row.addWidget(self.search_button); search_layout.addLayout(search_row)
        self.results_list = QListWidget(); self.results_list.setObjectName("onlineSearchResults"); self._configure_title_list(self.results_list)
        self.results_list.itemDoubleClicked.connect(self._pin_selected_result)
        search_layout.addWidget(self.results_list)
        result_actions = QHBoxLayout(); self.pin_button = QPushButton("Fixar obra")
        self.pin_button.clicked.connect(self._pin_selected_result)
        self.result_chapters_button = QPushButton("Ver capítulos")
        self.result_chapters_button.clicked.connect(self._open_selected_result)
        result_actions.addWidget(self.pin_button); result_actions.addWidget(self.result_chapters_button); result_actions.addStretch(); search_layout.addLayout(result_actions)
        self.tabs.addTab(search, "Buscar")

        sources = QWidget(); sources_layout = QVBoxLayout(sources)
        source_help = QLabel("MangaDex é homologada. Outras extensões são experimentais: o LobiStitch não oferece login, WebView/KCEF nem bypass. Fontes sem source utilizável são marcadas para revisão.")
        source_help.setWordWrap(True); source_help.setObjectName("sectionHint"); sources_layout.addWidget(source_help)
        filter_row = QHBoxLayout(); self.extension_query = QLineEdit(); self.extension_query.setPlaceholderText("Pesquisar fonte")
        self.extension_query.textChanged.connect(self._filter_catalog)
        self.language_filter = QComboBox(); self.language_filter.setObjectName("onlineLanguageFilter"); self.language_filter.addItem("Todos os idiomas", "")
        self.language_filter.currentIndexChanged.connect(self._filter_catalog)
        self.refresh_extensions_button = QPushButton("Atualizar catálogo"); self.refresh_extensions_button.clicked.connect(self._refresh_catalog)
        filter_row.addWidget(self.extension_query, 1); filter_row.addWidget(self.language_filter); filter_row.addWidget(self.refresh_extensions_button); sources_layout.addLayout(filter_row)
        self.catalog_summary = QLabel()
        self.catalog_summary.setObjectName("onlineCatalogSummary")
        self.catalog_summary.setProperty("sectionHint", True)
        sources_layout.addWidget(self.catalog_summary)
        self.extensions_list = QListWidget(); self.extensions_list.setObjectName("onlineExtensionsList"); self.extensions_list.itemSelectionChanged.connect(self._update_extension_actions); sources_layout.addWidget(self.extensions_list)
        extension_actions = QHBoxLayout(); self.install_extension_button = QPushButton("Instalar"); self.install_extension_button.clicked.connect(lambda: self._change_extension("install"))
        self.update_extension_button = QPushButton("Atualizar"); self.update_extension_button.clicked.connect(lambda: self._change_extension("update"))
        self.uninstall_extension_button = QPushButton("Desinstalar"); self.uninstall_extension_button.clicked.connect(lambda: self._change_extension("uninstall"))
        for button in (self.install_extension_button, self.update_extension_button, self.uninstall_extension_button): extension_actions.addWidget(button)
        extension_actions.addStretch(); sources_layout.addLayout(extension_actions)
        self.tabs.addTab(sources, "Fontes")
        main_layout.addWidget(self.tabs)
        self.pages.addWidget(self.main_page)

        self.setup_page = QWidget(); setup_layout = QVBoxLayout(self.setup_page); setup_layout.addStretch()
        self.setup_text = QLabel(); self.setup_text.setWordWrap(True); self.setup_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.install_button = QPushButton("Preparar importação online")
        self.install_button.setObjectName("primaryAction"); self.install_button.clicked.connect(self._install_and_open)
        setup_layout.addWidget(self.setup_text); setup_layout.addWidget(self.install_button, alignment=Qt.AlignmentFlag.AlignCenter); setup_layout.addStretch()
        self.pages.addWidget(self.setup_page)

        self.chapters_page = QWidget(); chapters_layout = QVBoxLayout(self.chapters_page)
        self.chapter_title = QLabel(); self.chapter_title.setObjectName("sectionHeading")
        self.chapter_metadata = QLabel(); self.chapter_metadata.setWordWrap(True); self.chapter_metadata.setObjectName("sectionHint")
        self.chapter_list = QListWidget(); self.chapter_list.setObjectName("onlineChaptersList")
        self.chapter_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.chapter_list.itemSelectionChanged.connect(self._update_chapter_metadata)
        self.chapter_selection = QLabel("Nenhum capítulo selecionado"); self.chapter_selection.setObjectName("sectionHint")
        self.select_all_chapters_button = QPushButton("Selecionar visíveis"); self.select_all_chapters_button.clicked.connect(self._select_all_chapters)
        self.clear_chapters_button = QPushButton("Limpar seleção"); self.clear_chapters_button.clicked.connect(self.chapter_list.clearSelection)
        selection_actions = QHBoxLayout(); selection_actions.addWidget(self.chapter_selection); selection_actions.addStretch(); selection_actions.addWidget(self.select_all_chapters_button); selection_actions.addWidget(self.clear_chapters_button)
        chapter_actions = QHBoxLayout(); self.back_button = QPushButton("Voltar")
        self.back_button.clicked.connect(lambda: self.pages.setCurrentWidget(self.main_page))
        self.preview_button = QPushButton("Visualizar capítulo")
        self.preview_button.clicked.connect(self._preview_selected_chapter)
        self.import_button = QPushButton("Baixar e importar selecionados")
        self.import_button.setObjectName("primaryAction"); self.import_button.clicked.connect(self._download_selected_chapter)
        chapter_actions.addWidget(self.back_button); chapter_actions.addStretch(); chapter_actions.addWidget(self.preview_button); chapter_actions.addWidget(self.import_button)
        self.batch_queue = QListWidget(); self.batch_queue.setObjectName("onlineBatchQueue"); self.batch_queue.hide()
        batch_actions = QHBoxLayout(); self.cancel_current_button = QPushButton("Cancelar capítulo atual"); self.cancel_current_button.clicked.connect(self._cancel_current_batch_item)
        self.cancel_batch_button = QPushButton("Cancelar fila"); self.cancel_batch_button.clicked.connect(self._cancel_batch)
        self.cancel_current_button.hide(); self.cancel_batch_button.hide(); batch_actions.addWidget(self.cancel_current_button); batch_actions.addWidget(self.cancel_batch_button); batch_actions.addStretch()
        chapters_layout.addWidget(self.chapter_title); chapters_layout.addWidget(self.chapter_metadata); chapters_layout.addLayout(selection_actions); chapters_layout.addWidget(self.chapter_list); chapters_layout.addWidget(self.batch_queue); chapters_layout.addLayout(batch_actions); chapters_layout.addLayout(chapter_actions)
        self.pages.addWidget(self.chapters_page)

        self.progress = QProgressBar(); self.progress.hide(); layout.addWidget(self.progress)
        bottom = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bottom.rejected.connect(self.close); bottom.accepted.connect(self.close); self.close_button = bottom.button(QDialogButtonBox.StandardButton.Close)
        layout.addWidget(bottom)
        self._set_actions_enabled(False)

    def _trace(self, event: str, **fields: object) -> None:
        recorder = getattr(self.backend.engine, "record_ui_event", None)
        if recorder:
            recorder(event, correlation_id=self._correlation_id, **fields)

    def _set_actions_enabled(self, enabled: bool) -> None:
        for button in (self.refresh_button, self.view_button, self.unpin_button, self.search_button, self.pin_button, self.result_chapters_button, self.preview_button, self.import_button, self.refresh_extensions_button, self.select_all_chapters_button, self.clear_chapters_button):
            button.setEnabled(enabled)
        self.query_edit.setEnabled(enabled)
        self.source_combo.setEnabled(enabled)
        self.source_language_combo.setEnabled(enabled)
        self.source_variant_combo.setEnabled(enabled)
        self.language_filter.setEnabled(enabled)
        self._update_extension_actions()

    @staticmethod
    def _configure_title_list(widget: QListWidget) -> None:
        """Reserve a card-sized vertical thumbnail slot before covers arrive."""
        widget.setIconSize(QSize(72, 104))
        widget.setSpacing(4)

    @staticmethod
    def _title_item(text: str, title: OnlineTitle) -> QListWidgetItem:
        item = QListWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, title)
        item.setSizeHint(QSize(0, 112))
        return item

    def _reload_pins(self) -> None:
        generation = self._reset_title_list("pins")
        for record in self.backend.list_pinned_records():
            title = record.title
            recent = f" · último importado: {record.last_imported_chapter_name}" if record.last_imported_chapter_name else ""
            latest = f" · atualizado: {record.latest_known_chapter}" if record.latest_known_chapter else ""
            source = self._sources.get(title.source_id) or self._visual_by_source_id.get(title.source_id, {})
            source_name = source.get("displayName") or source.get("name") or source.get("extensionName") or "Fonte registrada"
            item = self._title_item(f"{title.title}\n{source_name} · {title.status or 'status não informado'}{latest}{recent}", title)
            item.setToolTip(f"Identificador técnico da fonte: {title.source_id}")
            self._prepare_cover_item(item, title, collection="pins", generation=generation); self.pins_list.addItem(item)
        if not self.pins_list.count():
            item = QListWidgetItem("Nenhuma obra fixada ainda. Use a aba Buscar para adicionar uma.")
            item.setFlags(Qt.ItemFlag.NoItemFlags); self.pins_list.addItem(item)

    @staticmethod
    def _selected(widget: QListWidget) -> Any | None:
        item = widget.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    @staticmethod
    def _language_code(value: object) -> str:
        return str(value or "").strip().casefold().replace("_", "-")

    @classmethod
    def _language_name(cls, value: object) -> str:
        code = cls._language_code(value)
        known = _LANGUAGE_NAMES.get(code)
        if known:
            return known
        if code:
            locale = QLocale(code)
            name = locale.nativeLanguageName() or QLocale.languageToString(locale.language())
            if name and name.casefold() != code:
                return name[:1].upper() + name[1:]
        return str(value).strip() or "Idioma não informado"

    @classmethod
    def _language_sort_key(cls, value: object) -> tuple[int, str, str]:
        code = cls._language_code(value)
        try:
            return (_LANGUAGE_PRIORITY.index(code), "", code)
        except ValueError:
            return (len(_LANGUAGE_PRIORITY), cls._language_name(code).casefold(), code)

    def _visual_extension(self, extension: dict[str, Any]) -> dict[str, Any]:
        return self._visual_by_package.get(str(extension.get("pkgName") or ""), {})

    def _extension_languages(self, extension: dict[str, Any]) -> tuple[str, ...]:
        visual = self._visual_extension(extension)
        sources = visual.get("sources") if isinstance(visual.get("sources"), tuple) else self._nodes(extension.get("source"))
        languages = {self._language_code(source.get("language") or source.get("lang")) for source in sources if self._language_code(source.get("language") or source.get("lang"))}
        if not languages and self._language_code(extension.get("lang")):
            languages.add(self._language_code(extension.get("lang")))
        return tuple(sorted(languages, key=self._language_sort_key))

    def _placeholder_icon(self) -> QIcon:
        return self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)

    def _cover_cache_path(self, title: OnlineTitle) -> Path:
        key = "\x1f".join((title.source_id, title.title_id, title.cover_url, title.cover_updated))
        return self.backend.engine.root / "state" / "covers" / f"{hashlib.sha256(key.encode('utf8')).hexdigest()}.img"

    def _title_list(self, collection: str) -> QListWidget:
        return self.pins_list if collection == "pins" else self.results_list

    def _title_generation(self, collection: str) -> int:
        return self._pins_generation if collection == "pins" else self._results_generation

    def _reset_title_list(self, collection: str) -> int:
        if collection == "pins":
            self._pins_generation += 1
        else:
            self._results_generation += 1
        for url, targets in tuple(self._cover_items.items()):
            remaining = [target for target in targets if target.collection != collection]
            if remaining:
                self._cover_items[url] = remaining
                continue
            self._cover_items.pop(url, None)
            reply = self._cover_replies.pop(url, None)
            if reply is not None and hasattr(reply, "abort"):
                reply.abort()
        self._title_list(collection).clear()
        return self._title_generation(collection)

    @staticmethod
    def _title_matches(title: OnlineTitle, target: _CoverTarget) -> bool:
        return title.source_id == target.source_id and title.title_id == target.title_id

    def _current_title_items(self, target: _CoverTarget) -> list[QListWidgetItem]:
        if target.generation != self._title_generation(target.collection):
            return []
        widget = self._title_list(target.collection)
        items: list[QListWidgetItem] = []
        for index in range(widget.count()):
            item = widget.item(index)
            title = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(title, OnlineTitle) and self._title_matches(title, target):
                items.append(item)
        return items

    def _prepare_cover_item(self, item: QListWidgetItem, title: OnlineTitle, *, collection: str, generation: int) -> None:
        item.setIcon(self._placeholder_icon())
        raw_url = title.cover_url.strip()
        url = self._cover_request_url(raw_url)
        logger.info(
            "Capa online preparada: manga_id=%s source_id=%s title=%r thumbnail_url=%r thumbnail_updated=%r request_url=%r",
            title.title_id, title.source_id, title.title, raw_url, title.cover_updated, url,
        )
        if not url:
            return
        cache = self._cover_cache_path(title)
        if cache.is_file():
            pixmap = QPixmap(str(cache))
            if not pixmap.isNull():
                item.setIcon(QIcon(pixmap)); return
        self._cover_items.setdefault(url, []).append(_CoverTarget(collection, generation, title.source_id, title.title_id, cache))
        if len(self._cover_items[url]) != 1:
            return
        reply = self._cover_manager.get(QNetworkRequest(QUrl(url)))
        reply.setProperty("cover_url", url); reply.setProperty("cover_key", self._cover_cache_path(title).name)
        self._cover_replies[url] = reply

    def _cover_request_url(self, raw_url: str) -> str:
        """Accept Suwayomi's absolute URLs and its own relative thumbnail paths."""
        parsed = QUrl(raw_url)
        if not raw_url or not parsed.isValid():
            return ""
        if parsed.scheme().casefold() in {"http", "https"}:
            return raw_url
        if parsed.scheme():
            return ""
        resolver = getattr(self.backend, "resolve_server_url", None)
        if not callable(resolver):
            return ""
        try:
            resolved = str(resolver(raw_url))
        except Exception:
            logger.debug("Não foi possível resolver a capa relativa do Suwayomi", exc_info=True)
            return ""
        return resolved if QUrl(resolved).isValid() and QUrl(resolved).scheme().casefold() in {"http", "https"} else ""

    def _cover_finished(self, reply: QNetworkReply) -> None:
        icon_url = str(reply.property("icon_url") or "")
        if icon_url:
            if self._icon_replies.get(icon_url) is not reply:
                reply.deleteLater(); return
            targets = self._icon_items.pop(icon_url, [])
            self._icon_replies.pop(icon_url, None)
            if reply.error() == QNetworkReply.NetworkError.NoError:
                data = bytes(reply.readAll()); pixmap = QPixmap()
                if 0 < len(data) <= _MAX_ICON_BYTES and pixmap.loadFromData(data):
                    for cache in {target.cache_path for target in targets}:
                        try:
                            cache.parent.mkdir(parents=True, exist_ok=True); cache.write_bytes(data)
                        except OSError:
                            logger.debug("Não foi possível armazenar o ícone no cache local", exc_info=True)
                    icon = QIcon(pixmap)
                    for target in targets:
                        if target.generation != self._catalog_generation:
                            continue
                        for index in range(self.extensions_list.count()):
                            item = self.extensions_list.item(index)
                            extension = item.data(Qt.ItemDataRole.UserRole)
                            if isinstance(extension, dict) and str(extension.get("pkgName") or "") == target.package:
                                item.setIcon(icon)
            reply.deleteLater(); return
        url = str(reply.property("cover_url") or "")
        if self._cover_replies.get(url) is not reply:
            reply.deleteLater(); return
        targets = self._cover_items.pop(url, [])
        self._cover_replies.pop(url, None)
        error = reply.error()
        content_type = str(reply.header(QNetworkRequest.KnownHeaders.ContentTypeHeader) or "")
        data = bytes(reply.readAll()) if error == QNetworkReply.NetworkError.NoError else b""
        decoded = False
        if error == QNetworkReply.NetworkError.NoError:
            pixmap = QPixmap()
            decoded = 0 < len(data) <= _MAX_COVER_BYTES and pixmap.loadFromData(data)
            if decoded:
                for cache in {target.cache_path for target in targets}:
                    try:
                        cache.parent.mkdir(parents=True, exist_ok=True)
                        part = cache.with_suffix(".part")
                        part.write_bytes(data)
                        part.replace(cache)
                    except OSError:
                        logger.debug("Não foi possível armazenar a capa no cache local", exc_info=True)
                icon = QIcon(pixmap)
                for target in targets:
                    for item in self._current_title_items(target):
                        item.setIcon(icon)
        logger.info(
            "Capa online concluída: request_url=%r status=%s error=%r content_type=%r bytes=%d decoded=%s targets=%d",
            url, reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute), error, content_type, len(data), decoded, len(targets),
        )
        reply.deleteLater()

    def _reset_catalog_icons(self) -> None:
        self._catalog_generation += 1
        for url, reply in tuple(self._icon_replies.items()):
            if hasattr(reply, "abort"):
                reply.abort()
            self._icon_replies.pop(url, None)
        self._icon_items.clear()

    def _prepare_catalog_icon(self, item: QListWidgetItem, url: str, package: str) -> None:
        item.setIcon(self._placeholder_icon())
        if not url or not QUrl(url).isValid() or QUrl(url).scheme().casefold() not in {"http", "https"}: return
        key = hashlib.sha256(url.encode("utf8")).hexdigest() + ".img"
        cache = self.backend.engine.root / "state" / "icons" / key
        if cache.is_file():
            pixmap = QPixmap(str(cache))
            if not pixmap.isNull(): item.setIcon(QIcon(pixmap)); return
        self._icon_items.setdefault(url, []).append(_IconTarget(self._catalog_generation, package, cache))
        if len(self._icon_items[url]) == 1:
            reply = self._cover_manager.get(QNetworkRequest(QUrl(url)))
            reply.setProperty("icon_url", url); reply.setProperty("icon_key", key)
            self._icon_replies[url] = reply

    def _open_component(self) -> None:
        # The inexpensive presence check avoids hashing/downloading on the Qt thread.
        if not (self.backend.engine.jar.is_file() and self.backend.engine.java.is_file()):
            size = self.backend.install_size / 1024 / 1024
            self.setup_text.setText(f"Para importar online, o LobiStitch prepara um componente local de aproximadamente {size:.0f} MB. Nada é instalado no sistema e você pode cancelar a qualquer momento.")
            self.pages.setCurrentWidget(self.setup_page)
            return
        self.notice.setText("Preparando a importação online…")
        self._run("Abrindo importação online", self._ready_operation, self._on_ready)

    def _install_and_open(self) -> None:
        self.install_button.setEnabled(False)
        self._run("Preparando componente local", self._ready_operation, self._on_ready)

    def _ready_operation(self, report: Callable[[int, str], None], cancellation: CancellationToken) -> tuple[dict[str, Any], list[dict[str, Any]], object]:
        total = max(1, self.backend.install_size)
        def installing(done: int, _size: int, name: str) -> None:
            report(min(75, round(done * 75 / total)), f"Baixando componente local ({name})")
        self.backend.engine.ensure_installed(cancellation, installing)
        self.backend.start(cancel=cancellation, progress=report)
        report(85, "Preparando MangaDex")
        extension = self.backend.install_extension(MANGADEX_PACKAGE)
        source = self.backend.source_for_extension(extension)
        report(92, "Carregando apresentação das fontes")
        return source, self.backend.extensions(), self.backend.visual_catalog(cancellation=cancellation)

    def _on_ready(self, source: object) -> None:
        default, extensions, visual = source if isinstance(source, tuple) and len(source) == 3 else ({}, [], None)
        self._source = default if isinstance(default, dict) else None
        self._apply_catalog(extensions, preferred_source=self._source, visual=visual)
        self._engine_stopped = False
        self.pages.setCurrentWidget(self.main_page)
        self.notice.setText("Importação online pronta. Escolha uma fonte, busque uma obra ou atualize uma fixada.")
        self._set_actions_enabled(True)

    def _extension_caption(self, extension: dict[str, Any]) -> str:
        package = str(extension.get("pkgName", ""))
        sources = OnlineImportDialog._nodes(extension.get("source"))
        visual = self._visual_extension(extension)
        name = str(visual.get("name") or extension.get("name") or next((source.get("displayName") or source.get("name") for source in sources if source.get("displayName") or source.get("name")), "Fonte sem nome"))
        languages = self._extension_languages(extension)
        if "all" in languages:
            language = "Multi-idioma"
        elif len(languages) <= 3:
            language = ", ".join(self._language_name(item) for item in languages) or "Idioma não informado"
        else:
            language = "Multi-idioma"
        installed = bool(extension.get("isInstalled"))
        if package == MANGADEX_PACKAGE:
            compatibility = "Homologada"
        elif installed and not sources:
            compatibility = "Requer recurso não suportado ou fonte indisponível"
        else:
            compatibility = "Experimental"
        state = "Atualização disponível" if installed and extension.get("hasUpdate") else ("Instalada" if installed else "Disponível")
        version = str(extension.get("versionName") or visual.get("versionName") or "")
        version_text = f" · versão {version}" if version else ""
        return f"{name}\n{language} · {compatibility} · {state}{version_text}"

    @staticmethod
    def _nodes(value: Any) -> list[dict[str, Any]]:
        if isinstance(value, dict):
            value = value.get("nodes", value.get("edges", []))
        if not isinstance(value, list):
            return []
        return [item.get("node", item) for item in value if isinstance(item, dict)]

    def _apply_catalog(self, extensions: object, *, preferred_source: dict[str, Any] | None = None, visual: object = None) -> None:
        if visual is not None:
            self._visual_by_package = dict(getattr(visual, "by_package", {}) or {})
            self._visual_by_source_id = dict(getattr(visual, "by_source_id", {}) or {})
        operational = {
            str(extension.get("pkgName") or ""): extension
            for extension in extensions if isinstance(extension, dict) and extension.get("pkgName")
        } if isinstance(extensions, list) else {}
        rows: list[dict[str, Any]] = []
        catalog_total = int(getattr(visual, "raw_extension_count", len(self._visual_by_package)) or 0)
        # The published index is the discovery authority. Suwayomi only
        # contributes state and usable sources for installed packages.
        for package, metadata in self._visual_by_package.items():
            overlay = operational.pop(package, {})
            rows.append({
                "pkgName": package,
                "name": str(metadata.get("name") or overlay.get("name") or "Fonte sem nome"),
                "versionName": str(overlay.get("versionName") or metadata.get("versionName") or ""),
                "isInstalled": bool(overlay.get("isInstalled")),
                "hasUpdate": bool(overlay.get("hasUpdate")),
                "source": overlay.get("source") or {"nodes": list(metadata.get("sources") or ())},
            })
        # Preserve an operational extension even if it is absent from a stale
        # presentation cache instead of making it disappear.
        operational_only = len(operational)
        rows.extend(operational.values())
        self._catalog_rows = rows
        if not catalog_total:
            catalog_total = len(rows)
        self._catalog_counts = {
            "catalog": catalog_total,
            "parsed": len(self._visual_by_package) or len(rows),
            "model": len(rows),
            "visible": 0,
            "operational_only": operational_only,
        }
        skipped = dict(getattr(visual, "skipped", {}) or {})
        logger.debug(
            "Catálogo Keiyoushi: catalog=%d parsed=%d model=%d operational_only=%d excluídos=%s",
            self._catalog_counts["catalog"], self._catalog_counts["parsed"], self._catalog_counts["model"], operational_only, skipped,
        )
        self._render_catalog(preferred_source)
        self._reload_pins()

    def _filter_catalog(self, _text: str) -> None:
        self._render_catalog(self._selected_source())

    def _render_catalog(self, preferred_source: dict[str, Any] | None = None) -> None:
        rows = self._catalog_rows
        query = self.extension_query.text().strip().casefold()
        selected_language = str(self.language_filter.currentData() or "")
        available_languages = sorted({language for extension in rows for language in self._extension_languages(extension)}, key=self._language_sort_key)
        self.language_filter.blockSignals(True)
        self.language_filter.clear(); self.language_filter.addItem("Todos os idiomas", "")
        for language in available_languages:
            self.language_filter.addItem(self._language_name(language), language)
            self.language_filter.setItemData(self.language_filter.count() - 1, f"Código técnico: {language}", Qt.ItemDataRole.ToolTipRole)
        index = self.language_filter.findData(selected_language)
        self.language_filter.setCurrentIndex(index if index >= 0 else 0)
        self.language_filter.blockSignals(False)
        selected_language = str(self.language_filter.currentData() or "")
        self._reset_catalog_icons()
        self.extensions_list.clear(); self._sources.clear(); self._sources_by_package.clear()
        for extension in rows:
            caption = self._extension_caption(extension)
            languages = self._extension_languages(extension)
            matches_query = not query or query in caption.casefold()
            matches_language = not selected_language or selected_language in languages
            if matches_query and matches_language:
                item = QListWidgetItem(caption); item.setData(Qt.ItemDataRole.UserRole, extension)
                item.setToolTip(f"Identificador técnico: {extension.get('pkgName', 'não informado')}")
                self._prepare_catalog_icon(item, str(self._visual_extension(extension).get("iconUrl") or ""), str(extension.get("pkgName") or "")); self.extensions_list.addItem(item)
            if not extension.get("isInstalled"):
                continue
            for source in self._nodes(extension.get("source")):
                source_id = str(source.get("id", ""))
                if not source_id:
                    continue
                visual_source = self._visual_by_source_id.get(source_id, {})
                source_data = {**source, **visual_source, "id": source_id, "pkgName": str(extension.get("pkgName", "")), "extensionName": str(visual_source.get("extensionName") or self._visual_extension(extension).get("name") or extension.get("name") or "Fonte sem nome")}
                self._sources[source_id] = source_data
                self._sources_by_package.setdefault(source_data["pkgName"], []).append(source_data)
        if preferred_source:
            source_id = str(preferred_source.get("id", ""))
            if source_id and source_id not in self._sources:
                source_data = {**preferred_source, "pkgName": MANGADEX_PACKAGE, "extensionName": "MangaDex"}
                self._sources[source_id] = source_data
                self._sources_by_package.setdefault(MANGADEX_PACKAGE, []).append(source_data)
        self._render_source_selectors(str(preferred_source.get("id", "")) if preferred_source else "")
        self._catalog_counts["visible"] = self.extensions_list.count()
        self.catalog_summary.setText(
            f"Catálogo: {self._catalog_counts['catalog']} · modelo: {self._catalog_counts['model']} · visíveis: {self._catalog_counts['visible']}"
        )
        logger.debug(
            "Catálogo Keiyoushi visível: catalog=%d model=%d visible=%d",
            self._catalog_counts["catalog"], self._catalog_counts["model"], self._catalog_counts["visible"],
        )
        self._update_extension_actions()

    def _refresh_catalog(self) -> None:
        self._run("Atualizando catálogo de fontes", lambda _report, cancellation: self._catalog_operation(cancellation), self._catalog_ready)

    def _catalog_operation(self, cancellation: CancellationToken) -> tuple[list[dict[str, Any]], object]:
        cancellation.raise_if_cancelled()
        return self.backend.extensions(), self.backend.visual_catalog(force=True, cancellation=cancellation)

    def _catalog_ready(self, result: object) -> None:
        extensions, visual = result if isinstance(result, tuple) and len(result) == 2 else (result, None)
        self._apply_catalog(extensions, preferred_source=self._source, visual=visual)
        self.notice.setText("Catálogo de fontes atualizado.")

    def _selected_extension(self) -> dict[str, Any] | None:
        extension = self._selected(self.extensions_list)
        return extension if isinstance(extension, dict) else None

    def _update_extension_actions(self) -> None:
        ready = self._source is not None and self._thread is None
        extension = self._selected_extension()
        installed = bool(extension and extension.get("isInstalled"))
        self.install_extension_button.setEnabled(bool(extension) and not installed and ready)
        self.update_extension_button.setEnabled(installed and ready)
        self.uninstall_extension_button.setEnabled(installed and ready)

    def _change_extension(self, action: str) -> None:
        extension = self._selected_extension()
        if extension is None:
            return
        package = str(extension.get("pkgName", ""))
        if not package:
            return
        if action == "uninstall" and QMessageBox.question(self, "Desinstalar fonte", "Desinstalar esta extensão? Obras fixadas locais serão preservadas.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self._run(f"{action.capitalize()} extensão", lambda _report, cancellation: self._extension_operation(package, action, cancellation), self._catalog_ready)

    def _extension_operation(self, package: str, action: str, cancellation: CancellationToken) -> list[dict[str, Any]]:
        cancellation.raise_if_cancelled()
        if action == "install": self.backend.install_extension(package)
        elif action == "update": self.backend.update_extension(package)
        else: self.backend.uninstall_extension(package)
        cancellation.raise_if_cancelled()
        return self.backend.extensions()

    def _source_extension_changed(self, _index: int) -> None:
        self._render_source_languages(self._selected_source_id())
        self._queue_source_browse()

    def _source_language_changed(self, _index: int) -> None:
        self._render_source_variants(self._selected_source_id())
        self._queue_source_browse()

    def _source_variant_changed(self, _index: int) -> None:
        self._queue_source_browse()

    def _selected_source_id(self) -> str:
        return str(self.source_variant_combo.currentData() or "")

    def _render_source_selectors(self, preferred_source_id: str = "") -> None:
        current_package = str(self.source_combo.currentData() or "")
        package_for_source = self._sources.get(preferred_source_id, {}).get("pkgName", "")
        self.source_combo.blockSignals(True); self.source_combo.clear()
        for package, sources in self._sources_by_package.items():
            extension_name = str(sources[0].get("extensionName") or sources[0].get("displayName") or sources[0].get("name") or "Fonte sem nome")
            self.source_combo.addItem(extension_name, package)
        desired_package = str(package_for_source or current_package)
        index = self.source_combo.findData(desired_package)
        self.source_combo.setCurrentIndex(index if index >= 0 else (0 if self.source_combo.count() else -1))
        self.source_combo.blockSignals(False)
        self._render_source_languages(preferred_source_id)

    def _render_source_languages(self, preferred_source_id: str = "") -> None:
        package = str(self.source_combo.currentData() or "")
        sources = self._sources_by_package.get(package, [])
        previous_language = str(self.source_language_combo.currentData() or "")
        preferred = self._sources.get(preferred_source_id, {})
        preferred_language = self._language_code(preferred.get("language") or preferred.get("lang"))
        languages = sorted({self._language_code(source.get("language") or source.get("lang")) for source in sources}, key=self._language_sort_key)
        self.source_language_combo.blockSignals(True); self.source_language_combo.clear()
        for language in languages:
            self.source_language_combo.addItem(self._language_name(language), language)
            self.source_language_combo.setItemData(self.source_language_combo.count() - 1, f"Código técnico: {language}", Qt.ItemDataRole.ToolTipRole)
        desired_language = preferred_language or previous_language
        index = self.source_language_combo.findData(desired_language)
        self.source_language_combo.setCurrentIndex(index if index >= 0 else (0 if languages else -1))
        self.source_language_combo.blockSignals(False)
        multiple = len(languages) > 1
        self.source_language_label.setVisible(multiple); self.source_language_combo.setVisible(multiple)
        self._render_source_variants(preferred_source_id)

    def _render_source_variants(self, preferred_source_id: str = "") -> None:
        package = str(self.source_combo.currentData() or "")
        language = str(self.source_language_combo.currentData() or "")
        variants = [source for source in self._sources_by_package.get(package, []) if self._language_code(source.get("language") or source.get("lang")) == language]
        previous = self._selected_source_id()
        self.source_variant_combo.blockSignals(True); self.source_variant_combo.clear()
        for source in variants:
            label = str(source.get("displayName") or source.get("name") or source.get("extensionName") or "Source sem nome")
            self.source_variant_combo.addItem(label, str(source["id"]))
        desired = preferred_source_id if preferred_source_id in {str(source["id"]) for source in variants} else previous
        index = self.source_variant_combo.findData(desired)
        self.source_variant_combo.setCurrentIndex(index if index >= 0 else (0 if variants else -1))
        self.source_variant_combo.blockSignals(False)
        ambiguous = len(variants) > 1
        self.source_variant_label.setVisible(ambiguous); self.source_variant_combo.setVisible(ambiguous)

    def _selected_source(self) -> dict[str, Any] | None:
        return self._sources.get(self._selected_source_id())

    def _queue_source_browse(self) -> None:
        source = self._selected_source()
        if self._source is None or source is None or self._close_requested:
            return
        self._browse_generation += 1
        self._pending_browse = (str(source["id"]), self._browse_generation)
        # Invalidate both visual items and thumbnail replies before a new
        # source can start.  The new result is published only by the matching
        # source/generation callback.
        self._reset_title_list("results")
        loading = QListWidgetItem("Carregando obras da fonte…")
        loading.setFlags(Qt.ItemFlag.NoItemFlags)
        self.results_list.addItem(loading)
        if self._thread is not None:
            if self._worker is not None:
                self._worker.cancellation.cancel()
            return
        QTimer.singleShot(0, self._start_pending_browse)

    def _start_pending_browse(self) -> None:
        pending = self._pending_browse
        self._pending_browse = None
        if pending is None or self._thread is not None or self._close_requested:
            return
        source_id, generation = pending
        if self._selected_source_id() != source_id:
            return
        self._run(
            "Carregando obras da fonte",
            lambda _report, cancellation: self._browse_operation(source_id, cancellation),
            lambda result: self._show_browse_results(source_id, generation, result),
        )
        # Browse is disposable: keep only the selectors active so a new
        # source choice can cancel this request instead of making the user
        # wait for an obsolete response.
        self.source_combo.setEnabled(True)
        self.source_language_combo.setEnabled(True)
        self.source_variant_combo.setEnabled(True)

    def _browse_operation(self, source_id: str, cancellation: CancellationToken) -> tuple[OnlineTitle, ...] | None:
        cancellation.raise_if_cancelled()
        try:
            result = self.backend.browse(source_id)
        except OnlineError:
            logger.info("A fonte %s não ofereceu browse POPULAR", source_id, exc_info=True)
            return None
        cancellation.raise_if_cancelled()
        return result

    def _show_browse_results(self, source_id: str, generation: int, result: object) -> None:
        if generation != self._browse_generation or source_id != self._selected_source_id():
            return
        if result is None:
            self._reset_title_list("results"); self.results_list.addItem("Digite um título para buscar.")
            self.notice.setText("Esta fonte não oferece uma lista inicial. Digite um título para buscar.")
            return
        self._show_results(result)
        if self.results_list.count():
            self.notice.setText("Obras populares da fonte carregadas. Você também pode buscar por título.")

    def _search(self) -> None:
        query = self.query_edit.text().strip()
        source = self._selected_source()
        if not query or source is None: return
        self._browse_generation += 1; self._pending_browse = None
        source_id = str(source["id"]); generation = self._browse_generation
        self._reset_title_list("results")
        loading = QListWidgetItem("Buscando obras…"); loading.setFlags(Qt.ItemFlag.NoItemFlags); self.results_list.addItem(loading)
        self._run(
            "Buscando obras",
            lambda report, cancellation: self._search_operation(source, query, cancellation),
            lambda result: self._show_search_results(source_id, generation, result),
        )

    def _search_operation(self, source: dict[str, Any], query: str, cancellation: CancellationToken) -> tuple[OnlineTitle, ...]:
        cancellation.raise_if_cancelled(); return self.backend.search(str(source["id"]), query)

    def _show_search_results(self, source_id: str, generation: int, result: object) -> None:
        if generation != self._browse_generation or source_id != self._selected_source_id():
            return
        self._show_results(result)

    def _show_results(self, result: object) -> None:
        generation = self._reset_title_list("results")
        for title in result if isinstance(result, tuple) else ():
            source = self._sources.get(title.source_id, {})
            source_name = source.get("displayName") or source.get("name") or "fonte instalada"
            item = self._title_item(f"{title.title}\n{source_name} · {title.author or 'autor não informado'} · {title.status or 'status não informado'}", title)
            self._prepare_cover_item(item, title, collection="results", generation=generation); self.results_list.addItem(item)
        if not self.results_list.count(): self.results_list.addItem("Nenhuma obra encontrada.")

    def _pin_selected_result(self) -> None:
        title = self._selected(self.results_list)
        if not isinstance(title, OnlineTitle): return
        self.backend.pin_title(title); self._reload_pins(); self.tabs.setCurrentIndex(0); self.notice.setText("Obra fixada neste computador.")

    def _open_selected_result(self) -> None:
        title = self._selected(self.results_list)
        if isinstance(title, OnlineTitle): self._open_title(title)

    def _open_selected_pin(self) -> None:
        title = self._selected(self.pins_list)
        if isinstance(title, OnlineTitle): self._open_title(title)

    def _open_pin(self, item: QListWidgetItem) -> None:
        title = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(title, OnlineTitle): self._open_title(title)

    def _refresh_selected_pin(self) -> None:
        title = self._selected(self.pins_list)
        if isinstance(title, OnlineTitle): self._open_title(title)

    def _open_title(self, title: OnlineTitle) -> None:
        self._run("Atualizando capítulos", lambda report, cancellation: self._refresh_operation(title, cancellation), self._show_chapters)

    def _refresh_operation(self, title: OnlineTitle, cancellation: CancellationToken) -> tuple[OnlineTitle, tuple[OnlineChapter, ...]]:
        cancellation.raise_if_cancelled(); return title, self.backend.refresh_chapters(title)

    def _show_chapters(self, result: object) -> None:
        title, chapters = result  # type: ignore[misc]
        self._current_title = title; self.chapter_title.setText(title.title); self.chapter_list.clear()
        self._batch_entries.clear(); self._batch_index = 0; self._batch_cancel_requested = False
        self.batch_queue.clear(); self.batch_queue.hide(); self.cancel_current_button.hide(); self.cancel_batch_button.hide()
        for chapter in chapters:
            caption = chapter.name or (f"Capítulo {chapter.number}" if chapter.number else "Capítulo")
            source_order = chapter.source_order or "não informado"
            item = QListWidgetItem(f"{caption}\nNº {chapter.number or 'não informado'} · ordem da fonte {source_order} · {chapter.scanlator or 'fonte não informada'} · {chapter.page_count or '?'} páginas")
            item.setData(Qt.ItemDataRole.UserRole, chapter); self.chapter_list.addItem(item)
        if not self.chapter_list.count(): self.chapter_list.addItem("Nenhum capítulo disponível.")
        self._reload_pins(); self.pages.setCurrentWidget(self.chapters_page); self._update_chapter_metadata()

    def _selected_chapters(self) -> tuple[OnlineChapter, ...]:
        selected: list[OnlineChapter] = []
        for item in self.chapter_list.selectedItems():
            chapter = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(chapter, OnlineChapter):
                selected.append(chapter)
        return tuple(selected)

    def _select_all_chapters(self) -> None:
        for row in range(self.chapter_list.count()):
            item = self.chapter_list.item(row)
            if isinstance(item.data(Qt.ItemDataRole.UserRole), OnlineChapter):
                item.setSelected(True)
        self._update_chapter_metadata()

    def _update_chapter_metadata(self) -> None:
        chapters = self._selected_chapters()
        self.chapter_selection.setText(f"{len(chapters)} capítulo{'s' if len(chapters) != 1 else ''} selecionado{'s' if len(chapters) != 1 else ''}")
        self.import_button.setEnabled(bool(chapters) and not self._batch_entries and self._thread is None and not self._import_pending)
        chapter = chapters[0] if chapters else self._selected(self.chapter_list)
        if not isinstance(chapter, OnlineChapter):
            self.chapter_metadata.setText("Selecione um capítulo para confirmar número, nome, ordem e páginas antes de importar.")
            return
        date = chapter.published_at or "não informada pela fonte"
        self.chapter_metadata.setText(
            f"Número: {chapter.number or 'não informado'} · Ordem da fonte: {chapter.source_order or 'não informada'} · "
            f"Scanlator: {chapter.scanlator or 'não informado'} · Data: {date} · Páginas: {chapter.page_count or 'não informado'}"
        )

    def _preview_selected_chapter(self) -> None:
        chapter = self._selected(self.chapter_list)
        if not isinstance(chapter, OnlineChapter):
            return
        self._run("Preparando visualização do capítulo", lambda report, cancellation: self.backend.download_chapter(chapter, progress=report, cancellation=cancellation), self._show_preview)

    def _show_preview(self, result: object) -> None:
        if not isinstance(result, DownloadedChapter):
            return
        ChapterPreviewDialog(result, self).exec()

    def _download_selected_chapter(self) -> None:
        chapters = self._selected_chapters()
        if not chapters or self._current_title is None or self._batch_entries:
            return
        self._batch_title = self._current_title
        self._batch_entries = [_BatchEntry(chapter) for chapter in chapters]
        self._batch_index = 0; self._batch_cancel_requested = False
        self.batch_queue.show(); self.cancel_current_button.show(); self.cancel_batch_button.show()
        self._render_batch_queue(); self._start_next_batch_download()

    def _render_batch_queue(self) -> None:
        self.batch_queue.clear()
        for entry in self._batch_entries:
            name = entry.chapter.name or (f"Capítulo {entry.chapter.number}" if entry.chapter.number else "Capítulo")
            detail = f" · {entry.progress}%" if entry.state == "Baixando" else ""
            if entry.error:
                detail += f" · {entry.error}"
            self.batch_queue.addItem(f"{name}\n{entry.state}{detail}")
        total = len(self._batch_entries)
        done = sum(entry.state in {"Importado", "Falhou", "Cancelado", "Não importado"} for entry in self._batch_entries)
        self.notice.setText(f"Fila de capítulos: {done}/{total} concluídos.")

    def _start_next_batch_download(self) -> None:
        if not self._batch_entries:
            return
        if self._batch_cancel_requested:
            for entry in self._batch_entries[self._batch_index:]:
                if entry.state == "Aguardando": entry.state = "Cancelado"
            self._render_batch_queue()
            self._complete_batch(); return
        if self._batch_index >= len(self._batch_entries):
            self._complete_batch(); return
        entry = self._batch_entries[self._batch_index]
        self._active_batch_entry = entry; entry.state = "Baixando"; entry.progress = 0
        self._trace("batch_download_started", chapter_id=entry.chapter.chapter_id, index=self._batch_index + 1, total=len(self._batch_entries))
        self._render_batch_queue()
        self._run(
            f"Baixando capítulo {self._batch_index + 1}/{len(self._batch_entries)}",
            lambda report, cancellation: self.backend.download_chapter(entry.chapter, progress=lambda percent, message: self._batch_progress(entry, percent, message, report), cancellation=cancellation),
            lambda result: self._batch_download_finished(entry, result),
        )

    def _batch_progress(self, entry: _BatchEntry, percent: int, message: str, report: Callable[[int, str], None]) -> None:
        # This callback runs in the online worker.  It only records plain
        # state and emits the existing Qt progress signal; widgets are
        # refreshed later by _progress on the dialog thread.
        entry.progress = max(0, min(100, percent))
        completed = sum(item.state in {"Importado", "Falhou", "Cancelado", "Não importado"} for item in self._batch_entries)
        overall = round(100 * (completed + entry.progress / 100) / max(1, len(self._batch_entries)))
        report(overall, message)

    def _batch_download_finished(self, entry: _BatchEntry, result: object) -> None:
        if not isinstance(result, DownloadedChapter):
            entry.state = "Falhou"; entry.error = "resultado inválido"; self._batch_failed_entry = entry; return
        entry.downloaded = result; entry.progress = 100; entry.state = "Pronto para incorporar"
        self._pending_batch_entry = entry; self._render_batch_queue()

    def _begin_batch_local_import(self, entry: _BatchEntry) -> None:
        if entry.downloaded is None or self._batch_title is None:
            entry.state = "Falhou"; entry.error = "staging indisponível"; self._batch_after_import(entry, False); return
        source = self._sources.get(self._batch_title.source_id, {})
        entry.downloaded = replace(
            entry.downloaded, title=self._batch_title, separate_chapter=True,
            package_name=str(source.get("pkgName", "")),
        )
        self._import_pending = True; entry.state = "Incorporando"; self._render_batch_queue()
        accepted = self.import_pages(entry.downloaded, lambda imported: self._batch_after_import(entry, imported))
        if not accepted and self._import_pending:
            self._batch_after_import(entry, False)

    def _batch_after_import(self, entry: _BatchEntry, imported: bool) -> None:
        if entry is not self._active_batch_entry:
            return
        self._import_pending = False
        if imported and self._batch_title is not None and entry.downloaded is not None:
            self.backend.record_import(self._batch_title, entry.downloaded.chapter); entry.state = "Importado"
        elif entry.state != "Cancelado":
            entry.state = "Não importado"
        self._trace("batch_local_import_finished", chapter_id=entry.chapter.chapter_id, imported=imported)
        self._active_batch_entry = None; self._batch_index += 1; self._render_batch_queue()
        QTimer.singleShot(0, self._start_next_batch_download)

    def _complete_batch(self) -> None:
        imported = sum(entry.state == "Importado" for entry in self._batch_entries)
        failed = sum(entry.state == "Falhou" for entry in self._batch_entries)
        cancelled = sum(entry.state == "Cancelado" for entry in self._batch_entries)
        self._trace("batch_finished", imported=imported, failed=failed, cancelled=cancelled)
        self.notice.setText(f"Fila concluída: {imported} importado(s), {failed} falha(s), {cancelled} cancelado(s).")
        self._batch_entries.clear(); self._active_batch_entry = None; self._batch_title = None; self._batch_cancel_requested = False
        self.cancel_current_button.hide(); self.cancel_batch_button.hide(); self._reload_pins(); self._set_actions_enabled(self._source is not None); self._update_chapter_metadata()

    def _cancel_current_batch_item(self) -> None:
        if self._active_batch_entry is not None and self._worker is not None:
            self._active_batch_entry.state = "Cancelando"; self._worker.cancellation.cancel(); self._render_batch_queue()

    def _cancel_batch(self) -> None:
        self._batch_cancel_requested = True
        if self._active_batch_entry is not None:
            self._active_batch_entry.state = "Cancelando"
        if self._worker is not None:
            self._worker.cancellation.cancel()
        self._render_batch_queue()

    def _import_download(self, title: OnlineTitle, result: object) -> None:
        if not isinstance(result, DownloadedChapter): return
        self._import_pending = True
        self._pending_download = (title, result)
        self._trace("local_import_started", chapter_id=result.chapter.chapter_id)
        self.notice.setText("Incorporando páginas ao projeto…")
        # This method is called from the online worker's success signal. The
        # replacement prompt is modal, so defer it until _finished() has
        # cleared that worker instead of nesting a modal event loop inside its
        # callback.

    def _begin_local_import(self, title: OnlineTitle, result: DownloadedChapter) -> None:
        if result.title is None:
            result = replace(result, title=title, package_name=str(self._sources.get(title.source_id, {}).get("pkgName", "")))
        if not self.import_pages(result, lambda imported: self._online_import_finished(title, result, imported)):
            # MainWindow resolves an immediate refusal through the same
            # callback. Custom embedders may only return False, so complete
            # here solely when no callback was delivered synchronously.
            if self._import_pending:
                self._online_import_finished(title, result, False)

    def _online_import_finished(self, title: OnlineTitle, result: DownloadedChapter, imported: bool) -> None:
        self._import_pending = False
        self._trace("local_import_callback", chapter_id=result.chapter.chapter_id, imported=imported)
        if imported:
            self.backend.record_import(title, result.chapter)
            self._reload_pins(); self.notice.setText("Capítulo importado para as imagens de origem.")
            self.pages.setCurrentWidget(self.main_page)
        elif not self._close_requested:
            self.notice.setText("As páginas não foram incorporadas ao projeto.")
        self._set_actions_enabled(self._source is not None)

    def _unpin_selected(self) -> None:
        title = self._selected(self.pins_list)
        if isinstance(title, OnlineTitle): self.backend.unpin_title(title); self._reload_pins()

    def _run(self, message: str, operation: Callable[[Callable[[int, str], None], CancellationToken], object], success: Callable[[object], None]) -> None:
        if self._thread is not None: return
        self._last_operation = (message, operation, success)
        self._success_callback = success
        self._set_actions_enabled(False); self.progress.setValue(0); self.progress.show(); self.notice.setText(message)
        self._thread = QThread(self); self._worker = _OnlineWorker(operation); self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._progress, Qt.ConnectionType.QueuedConnection)
        self._worker.succeeded.connect(self._operation_succeeded, Qt.ConnectionType.QueuedConnection)
        self._worker.failed.connect(self._failed, Qt.ConnectionType.QueuedConnection)
        self._worker.cancelled.connect(self._cancelled, Qt.ConnectionType.QueuedConnection)
        self._worker.finished.connect(self._thread.quit, Qt.ConnectionType.DirectConnection)
        self._worker.finished.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._thread.deleteLater); self._thread.finished.connect(self._finished); self._thread.start()

    @Slot(object)
    def _operation_succeeded(self, result: object) -> None:
        callback = self._success_callback
        self._success_callback = None
        if callback is not None:
            callback(result)

    def _progress(self, percent: int, message: str) -> None:
        self.progress.setValue(max(0, min(100, percent))); self.notice.setText(message)
        if self._active_batch_entry is not None and self._active_batch_entry.state == "Baixando":
            self._render_batch_queue()

    def _failed(self, error: Exception) -> None:
        self._success_callback = None
        message = _friendly_error(error)
        if self._active_batch_entry is not None:
            self._active_batch_entry.state = "Falhou"; self._active_batch_entry.error = message
            self._batch_failed_entry = self._active_batch_entry
            self._render_batch_queue()
            return
        self.notice.setText(message)
        dialog = QMessageBox(self); dialog.setWindowTitle("Importar online"); dialog.setIcon(QMessageBox.Icon.Warning); dialog.setText(message)
        retry = dialog.addButton("Tentar novamente", QMessageBox.ButtonRole.AcceptRole)
        dialog.addButton(QMessageBox.StandardButton.Close); dialog.exec()
        self._retry_pending = dialog.clickedButton() is retry

    def _cancelled(self) -> None:
        self._success_callback = None
        if self._active_batch_entry is not None:
            self._active_batch_entry.state = "Cancelado"; self._active_batch_entry.error = ""
            self._render_batch_queue()
            return
        self.notice.setText("Operação cancelada com segurança.")

    def _finished(self) -> None:
        self._thread = None; self._worker = None; self.progress.hide()
        if self._stopping:
            self._stopping = False; self._engine_stopped = True
            if self._close_requested:
                self.done(QDialog.DialogCode.Accepted)
            return
        if self._pending_browse is not None and not self._close_requested:
            QTimer.singleShot(0, self._start_pending_browse)
            return
        if self._retry_pending and not self._close_requested:
            self._retry_pending = False
            QTimer.singleShot(0, self._retry_last_operation)
            return
        if self._close_requested:
            self._stop_then_close()
        elif self._batch_failed_entry is not None:
            entry = self._batch_failed_entry; self._batch_failed_entry = None
            if entry is self._active_batch_entry:
                self._active_batch_entry = None; self._batch_index += 1
            QTimer.singleShot(0, self._start_next_batch_download)
        elif self._active_batch_entry is not None and self._active_batch_entry.state == "Cancelado":
            self._active_batch_entry = None; self._batch_index += 1
            QTimer.singleShot(0, self._start_next_batch_download)
        elif self._pending_batch_entry is not None:
            entry = self._pending_batch_entry; self._pending_batch_entry = None
            QTimer.singleShot(0, lambda: self._begin_batch_local_import(entry))
        elif self._pending_download is not None:
            title, downloaded = self._pending_download
            self._pending_download = None
            QTimer.singleShot(0, lambda: self._begin_local_import(title, downloaded))
        else:
            # A download worker ending is not the end of the local
            # incorporation it scheduled. Keep chapter actions disabled until
            # MainWindow's terminal callback closes that second operation.
            self._set_actions_enabled(self._source is not None and not self._import_pending)
            self.install_button.setEnabled(True)

    def _retry_last_operation(self) -> None:
        message, operation, success = self._last_operation
        self._run(message, operation, success)

    def _stop_then_close(self) -> None:
        if self._stopping: return
        self._stopping = True
        self._run("Encerrando importação online", lambda _report, _cancellation: self.backend.stop(), lambda _result: None)

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self._open_timer.stop()
        self._trace("dialog_close_requested", import_pending=self._import_pending, worker_active=self._thread is not None)
        if self._import_pending:
            self.notice.setText("Aguardando a incorporação das páginas ao projeto terminar…")
            event.ignore(); return
        if self._thread is not None:
            if QMessageBox.question(self, "Operação em andamento", "Cancelar a operação e fechar quando for seguro?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes) == QMessageBox.StandardButton.Yes:
                self._close_requested = True
                if self._worker: self._worker.cancellation.cancel()
            event.ignore(); return
        if self._source is not None and not self._stopping and not self._engine_stopped:
            self._close_requested = True; self._stop_then_close(); event.ignore(); return
        super().closeEvent(event)
