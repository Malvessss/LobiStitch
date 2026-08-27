from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import datetime
import logging
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QSize, QSettings, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMainWindow, QMenu, QTreeView,
    QColorDialog, QMessageBox, QProgressBar, QPushButton, QRadioButton, QScrollArea, QSpinBox, QSplitter,
    QSizePolicy, QStackedWidget, QStatusBar, QStyle, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget,
)

from ..diagnostics import log_directory
from ..chapters import (
    ChapterDocument, ChapterOrigin, ChapterState, SequentialChapterQueue,
    chapter_output_path, discover_chapter_directories, image_paths_in, load_local_chapter_directories,
    stable_local_chapter_id, stable_online_chapter_id,
)
from ..export import ExportReport, estimate_export_size, export_composition, export_cut_diagnostics
from ..identity import (
    DISPLAY_VERSION, LEGACY_PROJECT_SUFFIX, LEGACY_SETTINGS_APPLICATION,
    LEGACY_SETTINGS_ORGANIZATION, PRODUCT_NAME, PROJECT_SUFFIX,
    SETTINGS_APPLICATION, SETTINGS_ORGANIZATION, migrate_settings_store,
)
from ..image_io import load_image_items
from ..models import CutCandidate, CutStatus, ExportSettings, ImageItem, WatermarkPlacement, WatermarkSettings
from ..online.models import DownloadedChapter
from ..online.engine import ONLINE_MANIFEST
from ..online.service import OnlineBackend
from ..performance import PipelineMetrics, WorkingSetSampler
from ..project import (
    ProjectError, ProjectLoadResult, build_payload, cut_from_record, cut_record, fingerprint_changed, load_project,
    newer_recoveries, payload_reference_path, placement_from_record, placement_record, preserve_human_cuts, quick_fingerprint, recovery_path, relink_missing_sources, resolve_source_path, save_payload,
)
from ..invalidation import InvalidationLevel, InvalidationState
from ..protection_map import ProtectionMap
from ..review import (
    ReviewExportPolicy, ReviewFilter, adjacent_review_index, evaluate_export_review,
    matches_filter, summarize_review,
)
from ..semantic import default_semantic_analyzer
from ..settings import (
    AppSettings, ProcessingProfile, ResolutionMode, SemanticScope, clear_semantic_cache, semantic_cache_size,
    load_settings, save_settings,
)
from ..production import PRODUCTION_PRESETS, WatermarkImageContentError, WatermarkImageUnavailableError, WatermarkPlacementUnavailableError, apply_watermark, assess_resize, clamp_watermark_origin, resize_quality_filter, validate_watermark_settings, watermark_applies, watermark_bounds, watermark_geometry, resolved_watermark_placement
from ..watermark_intelligence import PlacementDiagnostics, consistent_placements, suggest_placement
from ..stitcher import (
    CancellationToken, ChapterPlan, CutEditHistory, MaximumHeightOverrideRequired,
    OperationCancelled, OutputSegment, ProgressCallback, analyze_chapter_semantics,
    build_chapter_plan, plan_chapter_cuts, semantic_layout_indices,
)
from .chapter_view import VirtualChapterView
from .collapsible import CollapsibleSection, ResponsiveFieldGrid
from .online_import import OnlineImportDialog
from .preview import PreviewWidget
from .theme import application_stylesheet
from .workflow import WorkflowPanel, WorkflowStage


logger = logging.getLogger(__name__)


class _WorkerThread(QThread):
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    progress = Signal(int, str)

    def __init__(
        self, function: Callable[[ProgressCallback, CancellationToken], Any],
        parent: QMainWindow,
    ) -> None:
        super().__init__(parent)
        self._function = function
        self.cancellation = CancellationToken()

    def run(self) -> None:
        try:
            self.succeeded.emit(self._function(self.progress.emit, self.cancellation))
        except OperationCancelled:
            logger.info("Operação cancelada com segurança")
            self.cancelled.emit()
        except Exception as error:
            logger.exception("Falha em operação de background")
            self.failed.emit(str(error))


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{PRODUCT_NAME} — {DISPLAY_VERSION}")
        self.resize(1500, 900)
        # The production workspace has three non-collapsible columns.  Below
        # this size action labels cease to be usable before Qt can reflow them.
        self.setMinimumSize(1080, 640)
        self._chapter: ChapterPlan | None = None
        self._chapters: list[ChapterDocument] = []
        self._active_chapter_id = ""
        self._suspend_chapter_sync = False
        self._analysis_queue = SequentialChapterQueue()
        self._analysis_queue_advance_pending = False
        self._analysis_queue_recovery_payload: dict[str, Any] | None = None
        self._analysis_context: dict[str, Any] | None = None
        self._pending_chapter_activation = ""
        self._export_chapter_queue: list[str] = []
        self._export_chapter_total = 0
        self._export_chapter_completed = 0
        self._export_chapter_advance_pending = False
        self._export_chapter_root: Path | None = None
        self._export_chapter_used_paths: set[Path] = set()
        self._history: CutEditHistory | None = None
        self._thread: QThread | None = None
        self._worker: _WorkerThread | None = None
        self._retired_background_objects: dict[int, QThread] = {}
        self._online_backend: OnlineBackend | None = None
        self._online_import_completion: Callable[[bool], None] | None = None
        self._pending_online_import_result: bool | None = None
        self._pending_preview_segment: int | None = None
        self._pending_export_request: tuple[ChapterPlan, str, ExportSettings, bool] | None = None
        self._preview_navigation_anchor = "cut"
        self._review_mode = False
        self._close_when_idle = False
        self._close_after_export = False
        self._has_unexported_results = False
        self._watermark_selected_outputs: set[int] = set()
        self._watermark_placements: dict[int, WatermarkPlacement] = {}
        self._watermark_diagnostics: dict[int, PlacementDiagnostics] = {}
        self._watermark_suggestion_cache: dict[tuple[object, ...], PlacementDiagnostics] = {}
        self._watermark_placement_signature: tuple[object, ...] | None = None
        self._watermark_history: list[tuple[int, WatermarkPlacement | None, WatermarkPlacement | None]] = []
        self._watermark_history_index = 0
        self._project_path: Path | None = None
        self._project_dirty = False
        self._project_session_id = uuid4().hex
        self._invalidation = InvalidationState()
        self._loading_project = False
        self._applying_preset = False
        self._pending_project_load: ProjectLoadResult | None = None
        self._pending_project_materialization: tuple[ProjectLoadResult, bool] | None = None
        self._pending_project_reopen: tuple[Path, bool] | None = None
        self._analyzed_source_fingerprints: dict[Path, dict[str, int | str]] = {}
        self._pending_preserved_cuts: list[CutCandidate] = []
        self._pending_preserved_watermarks: dict[int, WatermarkPlacement] = {}
        self._preserve_human_decisions = False
        self._settings_store = QSettings(SETTINGS_ORGANIZATION, SETTINGS_APPLICATION)
        self._legacy_settings_store = QSettings(LEGACY_SETTINGS_ORGANIZATION, LEGACY_SETTINGS_APPLICATION)
        self._settings_migrated = migrate_settings_store(self._settings_store, self._legacy_settings_store)
        self.settings = load_settings(self._settings_store)
        # Values kept for legacy projects/configurations.  They remain valid
        # internally but are deliberately absent from the simplified UI.
        self._legacy_intelligent_region: str | None = self.settings.watermark_intelligent_region if self.settings.watermark_intelligent_region in {"left", "right"} else None
        self._legacy_fixed_position: str | None = self.settings.watermark_position if self.settings.watermark_position == "center" else None
        self.settings.apply_runtime_environment()
        self._semantic_analyzer = default_semantic_analyzer(self.settings.use_cache)
        self._analyzer_configuration = self._current_analyzer_configuration()
        self._build_local_import_menu()
        self._build_ui()
        self._build_project_menu()
        self._build_primary_toolbar()
        self._build_review_shortcuts()
        self._apply_visual_identity()
        self._enforce_action_minimums()
        self._apply_settings_to_runtime(rebuild_analyzer=False)
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(1800)
        self._autosave_timer.timeout.connect(self._perform_autosave)
        self._restore_window_state()
        self._bind_project_changes()
        self._update_window_title()
        QTimer.singleShot(0, self._update_chapter_button_layout)
        QTimer.singleShot(0, self._update_chapter_action_menus)
        QTimer.singleShot(0, self._offer_recovery)

    def _build_project_menu(self) -> None:
        menu = self.menuBar().addMenu("Arquivo")
        self.project_actions: dict[str, QAction] = {}
        actions = (
            ("Novo projeto", "Ctrl+N", self._new_project),
            ("Abrir projeto…", "Ctrl+O", self._open_project),
            ("Salvar projeto", "Ctrl+S", self._save_project),
            ("Salvar projeto como…", "Ctrl+Shift+S", self._save_project_as),
            ("Fechar projeto", "Ctrl+W", self._close_project),
        )
        for text, shortcut, slot in actions:
            action = QAction(text, self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(slot)
            menu.addAction(action)
            self.project_actions[text] = action
        menu.addSeparator()
        restore_defaults = QAction("Restaurar configurações padrão…", self)
        restore_defaults.triggered.connect(self._restore_defaults)
        menu.addAction(restore_defaults)

        help_menu = self.menuBar().addMenu("Ajuda")
        about = QAction(f"Sobre o {PRODUCT_NAME}", self)
        about.triggered.connect(self._show_about)
        help_menu.addAction(about)

    def _build_local_import_menu(self) -> None:
        self.local_import_menu = QMenu("Importar", self)
        self.local_import_actions: dict[str, QAction] = {}
        for key, text, slot in (
            ("images", "Imagens…", self._import_images),
            ("chapter_folder", "Pasta de capítulo…", self._import_chapter_directory),
            ("work_folder", "Pasta com vários capítulos…", self._import_work_directory),
        ):
            action = self.local_import_menu.addAction(text)
            action.setObjectName(f"localImport{key.title().replace('_', '')}Action")
            action.triggered.connect(slot)
            self.local_import_actions[key] = action

    def _build_primary_toolbar(self) -> None:
        toolbar = QToolBar("Fluxo principal", self)
        toolbar.setObjectName("primaryToolbar")
        toolbar.setMovable(False)
        toolbar.setIconSize(QSize(18, 18))
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)
        project_icons = {
            "Novo projeto": QStyle.StandardPixmap.SP_FileDialogNewFolder,
            "Abrir projeto…": QStyle.StandardPixmap.SP_DialogOpenButton,
            "Salvar projeto": QStyle.StandardPixmap.SP_DialogSaveButton,
        }
        for name, icon in project_icons.items():
            action = self.project_actions[name]
            action.setIcon(self.style().standardIcon(icon))
            toolbar.addAction(action)
        toolbar.addSeparator()
        self.flow_actions: dict[str, QAction] = {}
        for text, slot, tooltip, icon in (
            ("Importar", self._import_images, "Importar páginas PNG, JPG ou WEBP", QStyle.StandardPixmap.SP_DirOpenIcon),
            ("Analisar", self._analyze_from_toolbar, "Abrir Preparar e analisar o capítulo", QStyle.StandardPixmap.SP_MediaPlay),
            ("Revisar", self._review_from_toolbar, "Abrir Revisar e ir para a primeira pendência", QStyle.StandardPixmap.SP_BrowserReload),
            ("Exportar", self._open_export_stage, "Abrir a etapa de exportação", QStyle.StandardPixmap.SP_DialogApplyButton),
        ):
            action = QAction(text, self)
            action.setIcon(self.style().standardIcon(icon))
            action.setToolTip(tooltip)
            action.triggered.connect(slot)
            toolbar.addAction(action)
            button = toolbar.widgetForAction(action)
            if button is not None:
                button.setMinimumWidth(button.sizeHint().width())
                if text in {"Analisar", "Exportar"}:
                    button.setProperty("actionRole", "primary")
            self.flow_actions[text] = action
        import_button = toolbar.widgetForAction(self.flow_actions["Importar"])
        if isinstance(import_button, QToolButton):
            import_button.setMenu(self.local_import_menu)
            import_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        # Keep the familiar local importer as the main flow action, while making
        # the opt-in online flow discoverable before a project has images.
        self.online_import_action = QAction("Importar online…", self)
        self.online_import_action.setObjectName("importOnlineAction")
        self.online_import_action.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DriveNetIcon))
        self.online_import_action.setToolTip("Abrir importação online (MangaDex)")
        self.online_import_action.triggered.connect(self._open_online_import)
        toolbar.addAction(self.online_import_action)
        online_button = toolbar.widgetForAction(self.online_import_action)
        if online_button is not None:
            online_button.setMinimumWidth(online_button.sizeHint().width())
        self._update_edit_buttons()

    def _set_workflow_stage(self, stage: WorkflowStage) -> None:
        self.main_tabs.setCurrentIndex(0)
        self.workflow_panel.set_stage(stage)

    def _analyze_from_toolbar(self) -> None:
        self._set_workflow_stage(WorkflowStage.PREPARE)
        self._analyze()

    def _review_from_toolbar(self) -> None:
        self._set_workflow_stage(WorkflowStage.REVIEW)
        self._start_review_mode()

    def _open_export_stage(self) -> None:
        self._set_workflow_stage(WorkflowStage.EXPORT)

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            f"Sobre o {PRODUCT_NAME}",
            f"<h3>{PRODUCT_NAME}</h3><p>Versão {DISPLAY_VERSION}</p>"
            "<p>Ferramenta local para unir, revisar e exportar capítulos com cortes inteligentes.</p>"
            f"<p><b>Logs locais:</b><br>{log_directory()}</p>",
        )

    def _apply_visual_identity(self) -> None:
        self.setStyleSheet(application_stylesheet())

    def _enforce_action_minimums(self) -> None:
        """Apply label-based limits after the application stylesheet is active."""
        for name in ("sourceImportButton", "sourceOnlineImportButton", "sourceRemoveButton", "sourceClearButton"):
            button = self.findChild(QPushButton, name)
            if button is not None:
                button.setMinimumWidth(button.sizeHint().width())
        online_button: QToolButton | None = None
        for button in self.findChildren(QToolButton):
            if button.defaultAction() is self.online_import_action:
                online_button = button
                break
        if online_button is not None:
            online_button.setMinimumWidth(online_button.sizeHint().width())

    def _build_review_shortcuts(self) -> None:
        self.review_shortcuts = []
        for sequence, slot in (
            ("Return", self._accept_current_review),
            ("Alt+Right", lambda: self._navigate_review(1)),
            ("Alt+Left", lambda: self._navigate_review(-1)),
            ("Ctrl+H", self._go_to_high_risk),
            ("Escape", self._exit_review_mode),
        ):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(slot)
            self.review_shortcuts.append(shortcut)

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(8, 8, 8, 8)
        self.content_stack = QStackedWidget()
        self.empty_state = self._build_empty_state()
        self.main_tabs = QTabWidget()
        self.main_tabs.addTab(self._build_production_tab(), "Produção")
        self.main_tabs.addTab(self._build_configuration_tab(), "Configurações")
        self.content_stack.addWidget(self.empty_state)
        self.content_stack.addWidget(self.main_tabs)
        self.content_stack.setCurrentWidget(self.empty_state)
        layout.addWidget(self.content_stack)
        self._build_status_bar()

    def _build_empty_state(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.addStretch(2)
        title = QLabel(PRODUCT_NAME)
        title.setObjectName("emptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle = QLabel(
            "Importe imagens ou abra um projeto para começar.\n"
            "Depois, siga o fluxo: analisar → revisar → configurar produção → exportar."
        )
        subtitle.setObjectName("emptySubtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setWordWrap(True)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.empty_import_images_button = QPushButton("Importar imagens…")
        self.empty_import_images_button.setObjectName("primaryAction")
        self.empty_import_images_button.clicked.connect(self._import_images)
        self.empty_import_online_button = QPushButton("Importar online…")
        self.empty_import_online_button.setObjectName("emptyImportOnlineButton")
        self.empty_import_online_button.setToolTip("Abrir importação online (MangaDex)")
        self.empty_import_online_button.clicked.connect(self._open_online_import)
        open_button = QPushButton("Abrir projeto…")
        open_button.clicked.connect(self._open_project)
        buttons.addWidget(self.empty_import_images_button)
        buttons.addWidget(self.empty_import_online_button)
        buttons.addWidget(open_button)
        buttons.addStretch()
        outer.addWidget(title)
        outer.addWidget(subtitle)
        outer.addSpacing(16)
        outer.addLayout(buttons)
        outer.addStretch(3)
        return page

    def _update_workspace_state(self) -> None:
        if hasattr(self, "content_stack"):
            self.content_stack.setCurrentWidget(self.main_tabs if self.image_list.count() else self.empty_state)

    def _build_status_bar(self) -> None:
        bar = QStatusBar()
        self.setStatusBar(bar)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setMinimumWidth(160)
        self.progress_bar.setMaximumWidth(260)
        self.progress_bar.hide()
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.clicked.connect(self._cancel_active_operation)
        self.cancel_button.setEnabled(False)
        bar.addPermanentWidget(self.progress_bar)
        bar.addPermanentWidget(self.cancel_button)
        bar.showMessage("Importe imagens para começar.")

    def _build_production_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter = splitter
        splitter.addWidget(self._build_sources_panel())
        splitter.addWidget(self._build_visual_workspace())
        splitter.addWidget(self._build_workflow_panel())
        for index in range(3):
            splitter.setCollapsible(index, False)
        splitter.setSizes([260, 900, 360])
        splitter.setStretchFactor(1, 1)
        splitter.splitterMoved.connect(lambda *_args: self._update_chapter_button_layout())
        layout.addWidget(splitter)
        return page

    def _build_sources_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(250)
        layout = QVBoxLayout(panel)
        chapter_title = QLabel("Capítulos do projeto")
        chapter_title.setObjectName("sectionHeading")
        layout.addWidget(chapter_title)
        self.chapter_list = QListWidget()
        self.chapter_list.setObjectName("chapterList")
        self.chapter_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.chapter_list.setMaximumHeight(180)
        self.chapter_list.currentItemChanged.connect(self._activate_selected_chapter)
        self.chapter_list.itemSelectionChanged.connect(self._update_chapter_action_menus)
        layout.addWidget(self.chapter_list)
        self.chapter_button_panel = QWidget()
        self.chapter_button_panel.setObjectName("chapterActionsPanel")
        chapter_buttons = QGridLayout(self.chapter_button_panel)
        chapter_buttons.setContentsMargins(0, 0, 0, 0)
        chapter_buttons.setHorizontalSpacing(6)
        chapter_buttons.setVerticalSpacing(6)
        self._chapter_action_buttons: list[QToolButton] = []
        self._chapter_action_menus: dict[str, QMenu] = {}
        self._chapter_menu_actions: dict[str, QAction] = {}
        self._chapter_menu_buttons: dict[str, QToolButton] = {}
        menu_specs = (
            (
                "analyze", "Analisar", "analyzeChapterMenuButton",
                (("selection", "Analisar seleção", self._analyze_selected_chapters),
                 ("pending", "Analisar pendentes", self._analyze_pending_chapters)),
            ),
            (
                "export", "Exportar", "exportChapterMenuButton",
                (("selection", "Exportar seleção", self._export_selected_chapters),
                 ("ready", "Exportar prontos", self._export_ready_chapters)),
            ),
            (
                "remove", "Remover", "removeChapterMenuButton",
                (("queue", "Remover da fila", self._remove_selected_from_analysis_queue),
                 ("chapter", "Remover capítulo…", self._remove_selected_chapters)),
            ),
            (
                "queue", "Fila", "queueChapterMenuButton",
                (("stop", "Parar após atual", self._stop_analysis_queue_after_current),
                 ("cancel", "Cancelar fila", self._cancel_analysis_queue)),
            ),
        )
        for menu_key, text, name, actions in menu_specs:
            menu = QMenu(text, self.chapter_button_panel)
            for action_key, action_text, slot in actions:
                action = menu.addAction(action_text)
                action.setObjectName(f"chapter{menu_key.title()}{action_key.title()}Action")
                action.triggered.connect(slot)
                self._chapter_menu_actions[f"{menu_key}.{action_key}"] = action
            button = QToolButton(self.chapter_button_panel)
            button.setObjectName(name)
            button.setText(text)
            button.setMenu(menu)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self._chapter_action_menus[menu_key] = menu
            self._chapter_menu_buttons[menu_key] = button
            self._chapter_action_buttons.append(button)
        layout.addWidget(self.chapter_button_panel)
        self.chapter_queue_label = QLabel("Fila inativa")
        self.chapter_queue_label.setObjectName("chapterQueueStatus")
        layout.addWidget(self.chapter_queue_label)

        title = QLabel("Imagens de origem")
        title.setObjectName("sectionHeading")
        layout.addWidget(title)
        self.image_list = QListWidget()
        self.image_list.setObjectName("sourcesList")
        self.image_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.image_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.image_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.image_list.model().rowsMoved.connect(self._invalidate_plan)
        self.image_list.currentRowChanged.connect(self._navigate_to_source)
        layout.addWidget(self.image_list)
        buttons = QGridLayout()
        source_actions = (("Importar…", "sourceImportButton", self._import_images), ("Importar online", "sourceOnlineImportButton", self._open_online_import), ("Remover", "sourceRemoveButton", self._remove_selected), ("Limpar", "sourceClearButton", self._clear_images))
        for index, (text, object_name, slot) in enumerate(source_actions):
            button = QPushButton(text)
            button.setObjectName(object_name)
            button.setMinimumWidth(max(108, button.sizeHint().width()))
            if object_name == "sourceImportButton":
                button.setMenu(self.local_import_menu)
            else:
                button.clicked.connect(slot)
            buttons.addWidget(button, index // 2, index % 2)
        layout.addLayout(buttons)
        return panel

    def _update_chapter_button_layout(self) -> None:
        """Use two columns only when every compact action still fits."""
        if not hasattr(self, "chapter_button_panel"):
            return
        layout = self.chapter_button_panel.layout()
        if not isinstance(layout, QGridLayout):
            return
        if not self._chapter_action_buttons:
            return
        required_width = (
            2 * max(button.sizeHint().width() for button in self._chapter_action_buttons)
            + layout.horizontalSpacing()
        )
        columns = 2 if self.chapter_button_panel.contentsRect().width() >= required_width else 1
        current_columns = self.chapter_button_panel.property("chapterActionColumns")
        if current_columns == columns:
            return
        for button in self._chapter_action_buttons:
            layout.removeWidget(button)
        for index, button in enumerate(self._chapter_action_buttons):
            layout.addWidget(button, index // columns, index % columns)
        self.chapter_button_panel.setProperty("chapterActionColumns", columns)

    def _update_chapter_action_menus(self) -> None:
        """Keep compact chapter menus aligned with the actual queue state."""
        if not hasattr(self, "_chapter_menu_actions") or not hasattr(self, "chapter_list"):
            return
        can_stop = self._analysis_queue.current is not None and not self._analysis_queue.stop_after_current
        can_cancel = self._analysis_queue.current is not None or bool(self._analysis_queue.pending)
        # The other menus intentionally keep the handlers' established
        # validation/messages.  Queue actions are the only ones whose meaning
        # depends exclusively on a running or pending queue.
        self._chapter_menu_actions["queue.stop"].setEnabled(can_stop)
        self._chapter_menu_actions["queue.cancel"].setEnabled(can_cancel)
        self._chapter_menu_buttons["queue"].setEnabled(can_stop or can_cancel)

    def _build_visual_workspace(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(320)
        layout = QVBoxLayout(panel)
        self.view_tabs = QTabWidget()

        self.original_view = VirtualChapterView()
        self.original_view.zoomChanged.connect(lambda value: self.zoom_label.setText(f"{value}%") if hasattr(self, "zoom_label") else None)
        self.original_view.visibleSourceChanged.connect(self._sync_source_selection)
        self.original_view.setToolTip(
            "Capítulo contínuo na geometria usada pela produção. O conteúdo é renderizado em blocos, sem criar uma imagem gigante."
        )
        self.view_tabs.addTab(self.original_view, "Original contínuo")

        self.output_preview = PreviewWidget()
        self.output_preview.zoomChanged.connect(lambda value: self.zoom_label.setText(f"{value}%") if hasattr(self, "zoom_label") else None)
        self.output_preview.navigateRelative.connect(self._navigate_output)
        self.output_preview.cutMoveRequested.connect(self._request_manual_cut)
        self.output_preview.cutPositionPreviewed.connect(self._preview_cut_safety)
        self.output_preview.watermarkMoveRequested.connect(self._move_watermark_from_preview)
        self.output_preview.watermarkPositionPreviewed.connect(self._preview_watermark_safety)
        self.view_tabs.addTab(self.output_preview, "Saída / Editor")

        comparison = QSplitter(Qt.Orientation.Horizontal)
        self.comparison_splitter = comparison
        self.comparison_original = VirtualChapterView()
        self.comparison_output = PreviewWidget()
        self.comparison_original.zoomChanged.connect(lambda value: self.zoom_label.setText(f"{value}%") if hasattr(self, "zoom_label") else None)
        self.comparison_output.zoomChanged.connect(lambda value: self.zoom_label.setText(f"{value}%") if hasattr(self, "zoom_label") else None)
        self.comparison_output.navigateRelative.connect(self._navigate_output)
        self.comparison_output.cutMoveRequested.connect(self._request_manual_cut)
        self.comparison_output.cutPositionPreviewed.connect(self._preview_cut_safety)
        self.comparison_output.watermarkMoveRequested.connect(self._move_watermark_from_preview)
        self.comparison_output.watermarkPositionPreviewed.connect(self._preview_watermark_safety)
        comparison.addWidget(self.comparison_original)
        comparison.addWidget(self.comparison_output)
        comparison.setSizes([500, 500])
        self.view_tabs.addTab(comparison, "Comparação")
        layout.addWidget(self.view_tabs)

        control_strip = QHBoxLayout()
        control_strip.setSpacing(6)

        zoom_group = QFrame()
        zoom_group.setObjectName("previewControlGroup")
        zoom_layout = QHBoxLayout(zoom_group)
        zoom_layout.setContentsMargins(8, 5, 8, 5)
        zoom_title = QLabel("ZOOM")
        zoom_title.setObjectName("controlGroupTitle")
        zoom_layout.addWidget(zoom_title)
        zoom_out = QPushButton("−")
        zoom_out.setToolTip("Diminuir zoom")
        zoom_out.clicked.connect(self._zoom_out)
        zoom_reset = QPushButton("Ajustar largura")
        zoom_reset.clicked.connect(self._reset_zoom)
        zoom_in = QPushButton("+")
        zoom_in.setToolTip("Aumentar zoom")
        zoom_in.clicked.connect(self._zoom_in)
        self.zoom_label = QLabel("100%")
        zoom_layout.addWidget(zoom_out)
        zoom_layout.addWidget(zoom_reset)
        zoom_layout.addWidget(zoom_in)
        zoom_layout.addWidget(self.zoom_label)
        control_strip.addWidget(zoom_group)

        marker_group = QFrame()
        marker_group.setObjectName("previewControlGroup")
        marker_layout = QVBoxLayout(marker_group)
        marker_layout.setContentsMargins(9, 5, 9, 5)
        marker_title = QLabel("MARCADORES DO CORTE")
        marker_title.setObjectName("controlGroupTitle")
        marker_legend = QLabel(
            "<span style='color:#4cc38a'>━</span> Corte real &nbsp; "
            "<span style='color:#c2c8d0'>┄</span> Ponto ideal &nbsp; "
            "<span style='color:#ef6673'>┄</span> Limite &nbsp; "
            "<span style='color:#7fb5ed'>▧</span> Próxima saída"
        )
        marker_legend.setObjectName("markerLegend")
        marker_legend.setWordWrap(True)
        marker_legend.setToolTip(
            "O corte real é a fronteira exportada. O ponto ideal e o limite são referências; "
            "a área sombreada já pertence ao arquivo seguinte."
        )
        marker_layout.addWidget(marker_title)
        marker_layout.addWidget(marker_legend)
        control_strip.addWidget(marker_group, 1)

        overlay_group = QFrame()
        overlay_group.setObjectName("previewControlGroup")
        overlay_layout = QVBoxLayout(overlay_group)
        overlay_layout.setContentsMargins(9, 5, 9, 5)
        overlay_title = QLabel("OVERLAYS DE DIAGNÓSTICO")
        overlay_title.setObjectName("controlGroupTitle")
        overlay_layout.addWidget(overlay_title)
        overlay_checks = QHBoxLayout()
        self.layer_checks: dict[str, QCheckBox] = {}
        defaults = {
            "text": self.settings.show_text, "balloon": self.settings.show_balloons,
            "inherited": self.settings.show_inherited, "protected": self.settings.show_protection,
        }
        for layer, label in (("text", "Texto"), ("balloon", "Balões"), ("inherited", "Bordas/emendas"), ("protected", "Protection Map")):
            checkbox = QCheckBox(label)
            checkbox.setChecked(defaults[layer])
            checkbox.toggled.connect(lambda visible, name=layer: self._set_layer_visible(name, visible))
            self.layer_checks[layer] = checkbox
            overlay_checks.addWidget(checkbox)
        overlay_layout.addLayout(overlay_checks)
        wheel_hint = QLabel("Roda: rolar · Ctrl + roda: zoom")
        wheel_hint.setObjectName("sectionHint")
        overlay_layout.addWidget(wheel_hint)
        control_strip.addWidget(overlay_group, 1)
        layout.addLayout(control_strip)
        return panel

    def _build_workflow_panel(self) -> QWidget:
        pages = {
            WorkflowStage.PREPARE: self._build_prepare_page(),
            WorkflowStage.REVIEW: self._build_review_page(),
            WorkflowStage.PRODUCTION: self._build_production_page(),
            WorkflowStage.EXPORT: self._build_export_page(),
        }
        self.workflow_panel = WorkflowPanel(pages)
        return self.workflow_panel

    def _build_prepare_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("preparePage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)
        setup = QGroupBox("")
        setup.setProperty("accordionBody", True)
        form = QFormLayout(setup)
        self._configure_settings_form(form)
        self.profile_combo = QComboBox()
        self.profile_combo.addItems([profile.value for profile in ProcessingProfile])
        self.profile_combo.setCurrentText(self.settings.profile.value)
        self.profile_combo.setToolTip(
            "Econômico usa menos CPU; Equilibrado é recomendado; Preciso amplia a cobertura e o custo."
        )
        self.profile_help = QLabel()
        self.profile_help.setWordWrap(True)
        self.keep_original_width_radio = QRadioButton("Manter largura original")
        self.define_width_radio = QRadioButton("Definir largura")
        width_mode = QWidget()
        width_mode_layout = QVBoxLayout(width_mode)
        width_mode_layout.setContentsMargins(0, 0, 0, 0)
        width_mode_layout.setSpacing(4)
        width_mode_layout.addWidget(self.keep_original_width_radio)
        width_mode_layout.addWidget(self.define_width_radio)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(64, 20000)
        self.width_spin.setSuffix(" px")
        self.width_spin.setValue(self.settings.default_output_width or 800)
        self.width_value_widget = QWidget()
        width_value_layout = QHBoxLayout(self.width_value_widget)
        width_value_layout.setContentsMargins(0, 0, 0, 0)
        width_value_layout.addWidget(self.width_spin)
        width_value_layout.addStretch()
        self.keep_original_width_radio.setChecked(self.settings.default_output_width <= 0)
        self.define_width_radio.setChecked(self.settings.default_output_width > 0)
        self.maximum_height_spin = QSpinBox()
        self.maximum_height_spin.setRange(64, 100000)
        self.maximum_height_spin.setValue(self.settings.default_height)
        self.maximum_height_spin.setToolTip("Altura desejada de cada arquivo exportado, em pixels.")
        self.window_spin = QSpinBox()
        self.window_spin.setRange(1, 40)
        self.window_spin.setValue(self.settings.search_window_percent)
        self.window_spin.setToolTip(
            "Define até onde o LobiStitch pode procurar um corte melhor ao redor do ponto ideal."
        )
        self.strict_limit_check = QCheckBox("Respeitar a altura máxima como limite rígido")
        self.strict_limit_check.setChecked(self.settings.strict_height)
        self.strict_limit_check.setToolTip(
            "O planejador automático nunca passa da altura máxima. Um ajuste manual ainda pode pedir confirmação explícita."
        )
        self.upscale_check = QCheckBox("Permitir ampliar imagens menores")
        self.upscale_check.setChecked(self.settings.allow_upscale)
        form.addRow("Perfil", self.profile_combo)
        form.addRow(self.profile_help)
        form.addRow("Largura das imagens", width_mode)
        form.addRow("Largura definida", self.width_value_widget)
        form.addRow("Altura máxima", self.maximum_height_spin)
        form.addRow("Janela (%)", self.window_spin)
        self.window_help_label = QLabel()
        self.window_help_label.setWordWrap(True)
        form.addRow(self.window_help_label)
        form.addRow(self.strict_limit_check)
        form.addRow(self.upscale_check)
        self.prepare_chapter_section = self._collapsible_section(
            "Preparação do capítulo", setup, "workflow_prepare_chapter", expanded=True,
        )
        prepare_scroll = QScrollArea()
        prepare_scroll.setObjectName("prepareSectionsScroll")
        prepare_scroll.setWidgetResizable(True)
        prepare_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        prepare_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        prepare_content = QWidget()
        prepare_content_layout = QVBoxLayout(prepare_content)
        prepare_content_layout.setContentsMargins(0, 0, 0, 0)
        prepare_content_layout.addWidget(self.prepare_chapter_section)
        prepare_content_layout.addStretch()
        prepare_scroll.setWidget(prepare_content)
        self.prepare_sections_scroll = prepare_scroll
        layout.addWidget(prepare_scroll, 1)
        self.analyze_button = QPushButton("Analisar capítulo")
        self.analyze_button.setObjectName("primaryAction")
        self.analyze_button.clicked.connect(self._analyze)
        layout.addWidget(self.analyze_button)
        self.profile_combo.currentTextChanged.connect(self._update_processing_controls)
        self.maximum_height_spin.valueChanged.connect(self._update_cut_window_help)
        self.window_spin.valueChanged.connect(self._update_cut_window_help)
        self.keep_original_width_radio.toggled.connect(self._update_width_controls)
        self.define_width_radio.toggled.connect(self._update_width_controls)
        self._update_width_controls()
        self._update_processing_controls()
        self._update_cut_window_help()
        return page

    def _build_review_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("reviewPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 6)
        outputs = QGroupBox("")
        outputs.setProperty("accordionBody", True)
        outputs_layout = QVBoxLayout(outputs)
        badge_grid = QGridLayout()
        badge_grid.setHorizontalSpacing(5)
        badge_grid.setVerticalSpacing(5)
        self.review_badges: dict[str, QLabel] = {}
        for order, (key, symbol, title) in enumerate((
            ("safe", "✓", "Seguro"), ("review", "?", "Revisar"),
            ("accepted", "✓", "Aceito"), ("manual", "✎", "Manual"),
            ("risk", "!", "Risco alto"),
        )):
            badge = QLabel(f"{symbol} — {title}")
            badge.setObjectName("reviewBadge")
            badge.setProperty("reviewState", key)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge_grid.addWidget(badge, order // 3, order % 3)
            self.review_badges[key] = badge
        outputs_layout.addLayout(badge_grid)
        self.review_summary_label = QLabel("Analise o capítulo para ver o resumo de revisão.")
        self.review_summary_label.setObjectName("reviewSummaryDetail")
        self.review_summary_label.setWordWrap(True)
        outputs_layout.addWidget(self.review_summary_label)
        filter_row = QHBoxLayout()
        self.review_filter_combo = QComboBox()
        self.review_filter_combo.addItems([item.value for item in ReviewFilter])
        self.review_filter_combo.currentIndexChanged.connect(self._refresh_outputs)
        self.start_review_button = QPushButton("Revisar pendentes")
        self.start_review_button.clicked.connect(self._start_review_mode)
        filter_row.addWidget(QLabel("Mostrar"))
        filter_row.addWidget(self.review_filter_combo, 1)
        filter_row.addWidget(self.start_review_button)
        outputs_layout.addLayout(filter_row)
        nav = QHBoxLayout()
        previous = QPushButton("← Anterior")
        previous.clicked.connect(lambda: self._navigate_output(-1))
        next_button = QPushButton("Próxima →")
        next_button.clicked.connect(lambda: self._navigate_output(1))
        nav.addWidget(previous)
        nav.addWidget(next_button)
        outputs_layout.addLayout(nav)
        self.segment_list = QListWidget()
        self.segment_list.setObjectName("outputsList")
        self.segment_list.currentRowChanged.connect(self._select_segment)
        self.segment_list.setMinimumHeight(130)
        self.segment_list.setMaximumHeight(280)
        outputs_layout.addWidget(self.segment_list, 1)
        self.cut_combo = QComboBox()
        self.cut_combo.setMaxVisibleItems(10)
        self.cut_combo.view().setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.cut_combo.currentIndexChanged.connect(self._select_cut_from_combo)
        outputs_layout.addWidget(self.cut_combo)
        review_actions = QGridLayout()
        self.previous_review_button = QPushButton("← Pendência")
        self.previous_review_button.setToolTip("Vai para a pendência de revisão anterior.")
        self.previous_review_button.clicked.connect(lambda: self._navigate_review(-1))
        self.accept_review_button = QPushButton("Aceitar sugestão")
        self.accept_review_button.setObjectName("primaryAction")
        self.accept_review_button.setToolTip(
            "Aceita uma sugestão automática incerta sem mover a linha do corte."
        )
        self.accept_review_button.clicked.connect(self._accept_selected_cut)
        self.edit_review_button = QPushButton("Editar")
        self.edit_review_button.setProperty("actionRole", "secondary")
        self.edit_review_button.setToolTip("Abre a edição manual do corte selecionado.")
        self.edit_review_button.clicked.connect(self._edit_current_review)
        self.next_review_button = QPushButton("Aprovar e próxima →")
        self.next_review_button.setProperty("actionRole", "secondary")
        self.next_review_button.setToolTip(
            "Marca a pendência atual como aceita e avança. Risco alto ainda exige confirmação."
        )
        self.next_review_button.clicked.connect(self._approve_current_and_next)
        self.high_risk_button = QPushButton("Risco alto")
        self.high_risk_button.setProperty("actionRole", "danger")
        self.high_risk_button.clicked.connect(self._go_to_high_risk)
        review_actions.addWidget(self.previous_review_button, 0, 0)
        review_actions.addWidget(self.accept_review_button, 0, 1)
        review_actions.addWidget(self.next_review_button, 0, 2)
        review_actions.addWidget(self.edit_review_button, 1, 0, 1, 2)
        review_actions.addWidget(self.high_risk_button, 1, 2)
        outputs_layout.addLayout(review_actions)
        self.review_outputs_section = self._collapsible_section(
            "Saídas para revisão", outputs, "workflow_review_outputs", expanded=True,
        )
        layout.addWidget(self.review_outputs_section)

        editor = QGroupBox("")
        editor.setProperty("accordionBody", True)
        editor_layout = QVBoxLayout(editor)
        self.cut_safety_label = QLabel("Selecione uma saída com corte.")
        self.cut_safety_label.setWordWrap(True)
        editor_layout.addWidget(self.cut_safety_label)
        self.cut_editor_controls = QWidget()
        cut_editor_controls_layout = QVBoxLayout(self.cut_editor_controls)
        cut_editor_controls_layout.setContentsMargins(0, 0, 0, 0)
        cut_editor_controls_layout.setSpacing(6)
        position_row = QHBoxLayout()
        self.manual_y_spin = QSpinBox()
        self.manual_y_spin.setRange(1, 1_000_000)
        self.apply_manual_button = QPushButton("Aplicar")
        self.apply_manual_button.clicked.connect(self._apply_manual_spin)
        position_row.addWidget(QLabel("Y global"))
        position_row.addWidget(self.manual_y_spin)
        position_row.addWidget(self.apply_manual_button)
        cut_editor_controls_layout.addLayout(position_row)
        history_row = QHBoxLayout()
        self.undo_button = QPushButton("Desfazer")
        self.undo_button.clicked.connect(self._undo_cut)
        self.redo_button = QPushButton("Refazer")
        self.redo_button.clicked.connect(self._redo_cut)
        self.restore_button = QPushButton("Restaurar automático")
        self.restore_button.clicked.connect(self._restore_cut)
        history_row.addWidget(self.undo_button)
        history_row.addWidget(self.redo_button)
        history_row.addWidget(self.restore_button)
        cut_editor_controls_layout.addLayout(history_row)
        editor_layout.addWidget(self.cut_editor_controls)
        self.review_cut_section = self._collapsible_section(
            "Corte selecionado", editor, "workflow_review_cut", expanded=False,
        )
        layout.addWidget(self.review_cut_section)

        diagnostic_content = QGroupBox("")
        diagnostic_content.setProperty("accordionBody", True)
        details_layout = QVBoxLayout(diagnostic_content)
        self.diagnostic_body = QWidget()
        diagnostic_body_layout = QVBoxLayout(self.diagnostic_body)
        diagnostic_body_layout.setContentsMargins(0, 0, 0, 0)
        self.cut_diagnostic_label = QLabel("Selecione um corte.")
        self.cut_diagnostic_label.setWordWrap(True)
        self.cut_diagnostic_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        diagnostic_body_layout.addWidget(self.cut_diagnostic_label)
        details_layout.addWidget(self.diagnostic_body)
        self.review_diagnostic_section = self._collapsible_section(
            "Diagnóstico detalhado", diagnostic_content, "workflow_review_diagnostic", expanded=False,
        )
        # Compatibility alias for existing integrations that toggle the disclosure button.
        self.diagnostic_group = self.review_diagnostic_section.header
        layout.addWidget(self.review_diagnostic_section)
        layout.addStretch()
        self._update_edit_buttons()
        scroll = QScrollArea()
        scroll.setObjectName("reviewPageScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(page)
        return scroll

    def _build_production_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("productionPageScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("productionPage")
        self.production_page_layout = QVBoxLayout(content)
        self.production_page_layout.setContentsMargins(6, 6, 6, 6)
        self.production_page_layout.setSpacing(8)
        scroll.setWidget(content)
        return scroll

    def _build_export_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("exportPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)

        sections_scroll = QScrollArea()
        sections_scroll.setObjectName("exportSectionsScroll")
        sections_scroll.setWidgetResizable(True)
        sections_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sections_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        sections_content = QWidget()
        sections_layout = QVBoxLayout(sections_content)
        sections_layout.setContentsMargins(0, 0, 0, 0)
        sections_layout.setSpacing(8)

        destination = QGroupBox("")
        destination.setProperty("accordionBody", True)
        destination_layout = QVBoxLayout(destination)
        directory_row = QHBoxLayout()
        self.output_directory = QLineEdit(self.settings.output_directory)
        browse = QPushButton("Pasta…")
        browse.clicked.connect(self._select_output_directory)
        directory_row.addWidget(self.output_directory)
        directory_row.addWidget(browse)
        destination_layout.addLayout(directory_row)
        job_form = QFormLayout()
        self._configure_settings_form(job_form)
        self.name_pattern_edit = QLineEdit(self.settings.name_pattern)
        self.existing_combo = QComboBox()
        self.existing_combo.addItems(["Incrementar", "Falhar"])
        self.existing_combo.setCurrentText(self.settings.existing_policy)
        job_form.addRow("Nome ({index})", self.name_pattern_edit)
        job_form.addRow("Arquivo existente", self.existing_combo)
        destination_layout.addLayout(job_form)
        self.export_destination_section = self._collapsible_section(
            "Destino e nomes", destination, "workflow_export_destination", expanded=True,
        )
        sections_layout.addWidget(self.export_destination_section)

        options = QGroupBox("")
        options.setProperty("accordionBody", True)
        options_layout = QVBoxLayout(options)
        self.size_estimate_label = QLabel("Tamanho estimado: ainda não calculado")
        self.estimate_button = QPushButton("Estimar tamanho")
        self.estimate_button.setProperty("actionRole", "secondary")
        self.estimate_button.setMaximumWidth(190)
        self.estimate_button.setToolTip("Usa uma pequena amostra; não executa análise semântica.")
        self.estimate_button.clicked.connect(self._estimate_export_size)
        options_layout.addWidget(self.size_estimate_label)
        options_layout.addWidget(self.estimate_button)
        self.export_options_section = self._collapsible_section(
            "Opções finais", options, "workflow_export_options", expanded=False,
        )
        sections_layout.addWidget(self.export_options_section)
        sections_layout.addStretch()
        sections_scroll.setWidget(sections_content)
        self.export_sections_scroll = sections_scroll
        layout.addWidget(sections_scroll, 1)

        self.diagnostics_button = QPushButton("Exportar diagnóstico CSV…")
        self.diagnostics_button.setProperty("actionRole", "quiet")
        self.diagnostics_button.setMaximumWidth(240)
        self.diagnostics_button.clicked.connect(self._export_diagnostics)
        layout.addWidget(self.diagnostics_button)
        self.export_button = QPushButton("Exportar resultados")
        self.export_button.setObjectName("primaryAction")
        self.export_button.clicked.connect(self._export)
        layout.addWidget(self.export_button)
        return page

    @staticmethod
    def _configure_settings_form(form: QFormLayout) -> None:
        """Keep settings readable on wide screens and wrap instead of squeezing."""
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)

    @staticmethod
    def _settings_hint(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("sectionHint")
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        return label

    def _collapsible_section(
        self,
        title: str,
        content: QWidget,
        key: str,
        *,
        expanded: bool,
    ) -> CollapsibleSection:
        """Create a persisted, presentation-only accordion for dense forms."""
        return CollapsibleSection(
            title,
            content,
            expanded=expanded,
            settings=self._settings_store,
            settings_key=f"ui/accordions/{key}",
        )

    def _build_configuration_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("configurationScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        scroll.viewport().setObjectName("configurationViewport")
        self.configuration_scroll = scroll
        content = QWidget()
        content.setObjectName("configurationContent")
        content.setMaximumWidth(1180)
        self.configuration_content = content
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 10, 12, 14)
        layout.setSpacing(8)
        settings_intro = self._settings_hint(
            "Preferências globais e técnicas. O formato do trabalho atual e a marca d'água "
            "ficam na etapa Produção; opções que exigem conhecimento técnico "
            "permanecem recolhidas em Processamento avançado."
        )
        layout.addWidget(settings_intro)

        processing = QGroupBox("Processamento")
        processing.setProperty("settingsCard", True)
        form = QFormLayout(processing)
        self._configure_settings_form(form)
        self.config_profile_combo = QComboBox()
        self.config_profile_combo.addItems([profile.value for profile in ProcessingProfile])
        self.config_profile_combo.setCurrentText(self.settings.profile.value)
        self.config_profile_combo.setToolTip(
            "Econômico reduz carga; Equilibrado é recomendado; Preciso amplia a cobertura."
        )
        self.config_profile_help = self._settings_hint("")
        self.cache_check = QCheckBox("Usar cache semântico")
        self.cache_check.setChecked(self.settings.use_cache)
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(1, 32)
        self.threads_spin.setValue(self.settings.max_threads)
        self.scope_combo = QComboBox()
        self.scope_combo.addItems([scope.value for scope in SemanticScope])
        self.scope_combo.setCurrentText(self.settings.semantic_scope.value)
        self.prefetch_spin = QSpinBox()
        self.prefetch_spin.setRange(0, 10)
        self.prefetch_spin.setValue(self.settings.prefetch_layouts)
        self.resolution_combo = QComboBox()
        self.resolution_combo.addItems([mode.value for mode in ResolutionMode])
        self.resolution_combo.setCurrentText(self.settings.resolution_mode.value)
        form.addRow("Perfil padrão para novos trabalhos", self.config_profile_combo)
        form.addRow(self.config_profile_help)
        form.addRow(self.cache_check)
        clear_button = QPushButton("Limpar cache")
        clear_button.setProperty("actionRole", "quiet")
        clear_button.setMaximumWidth(180)
        clear_button.clicked.connect(self._clear_cache)
        cache_files, cache_bytes = semantic_cache_size()
        self.cache_size_label = QLabel(f"Cache atual: {cache_files} arquivo(s), {cache_bytes / (1024 * 1024):.1f} MB")
        cache_help = self._settings_hint(
            "Limpar o cache não apaga projetos, mas faz futuras análises semânticas serem recalculadas."
        )
        form.addRow(self.cache_size_label)
        form.addRow(cache_help)
        form.addRow(clear_button)
        processing.setTitle("")
        processing.setProperty("accordionBody", True)
        self.settings_processing_section = self._collapsible_section(
            "Processamento", processing, "settings_processing", expanded=True,
        )
        layout.addWidget(self.settings_processing_section)
        self.config_profile_combo.currentTextChanged.connect(self.profile_combo.setCurrentText)
        self.profile_combo.currentTextChanged.connect(self.config_profile_combo.setCurrentText)

        advanced = QGroupBox("Processamento avançado")
        advanced.setProperty("advanced", True)
        advanced.setTitle("")
        advanced.setProperty("accordionBody", True)
        advanced_layout = QVBoxLayout(advanced)
        advanced_layout.setContentsMargins(10, 10, 10, 10)
        self.advanced_fields = ResponsiveFieldGrid(breakpoint=720)
        advanced_layout.addWidget(self.advanced_fields)
        self.ctd_size_spin = QSpinBox()
        self.ctd_size_spin.setRange(1024, 1024)
        self.ctd_size_spin.setValue(1024)
        self.ctd_size_spin.setToolTip("O checkpoint CTD ONNX oficial deste runtime possui entrada fixa em 1024.")
        self.balloon_size_spin = QSpinBox()
        self.balloon_size_spin.setRange(640, 2560)
        self.balloon_size_spin.setSingleStep(160)
        self.balloon_size_spin.setValue(self.settings.balloon_input_size)
        self.device_combo = QComboBox()
        self.device_combo.setEditable(False)
        self.device_combo.addItem("CPU", "cpu")
        self.device_combo.setToolTip("Esta distribuição usa somente CPU. GPU poderá aparecer aqui apenas quando houver suporte real.")
        self._set_detector_device("cpu")
        for control, maximum_width in (
            (self.threads_spin, 100), (self.prefetch_spin, 100),
            (self.ctd_size_spin, 120), (self.balloon_size_spin, 120),
            (self.scope_combo, 240), (self.resolution_combo, 240), (self.device_combo, 180),
        ):
            control.setMaximumWidth(maximum_width)
        self.advanced_fields.add_field("Máximo de threads", self.threads_spin)
        self.advanced_fields.add_field("Análise semântica", self.scope_combo)
        self.advanced_fields.add_field("Fontes vizinhas antecipadas", self.prefetch_spin)
        self.advanced_fields.add_field("Resolução dos detectores", self.resolution_combo)
        self.advanced_fields.add_field("Entrada CTD", self.ctd_size_spin)
        self.advanced_fields.add_field("Entrada de balões", self.balloon_size_spin)
        self.advanced_fields.add_field("Dispositivo", self.device_combo)
        self.settings_advanced_section = self._collapsible_section(
            "Processamento avançado", advanced, "settings_advanced", expanded=False,
        )
        layout.addWidget(self.settings_advanced_section)
        self.resolution_combo.currentTextChanged.connect(self._update_processing_controls)
        self._update_processing_controls()

        cutting = QGroupBox("Corte inteligente")
        cutting.setProperty("settingsCard", True)
        cut_form = QFormLayout(cutting)
        self._configure_settings_form(cut_form)
        self.config_height_spin = QSpinBox()
        self.config_height_spin.setRange(64, 100000)
        self.config_height_spin.setValue(self.settings.default_height)
        self.config_window_spin = QSpinBox()
        self.config_window_spin.setRange(1, 40)
        self.config_window_spin.setValue(self.settings.search_window_percent)
        self.config_strict_check = QCheckBox("Respeitar a altura máxima como limite rígido")
        self.config_strict_check.setChecked(self.settings.strict_height)
        self.margin_spin = QSpinBox()
        self.margin_spin.setRange(0, 64)
        self.margin_spin.setValue(self.settings.safety_margin)
        self.override_combo = QComboBox()
        self.override_combo.addItems(["Confirmar", "Bloquear"])
        self.override_combo.setCurrentText(self.settings.manual_override_policy)
        self.unsafe_combo = QComboBox()
        self.unsafe_combo.addItem("Exigir revisão manual")
        for control, maximum_width in (
            (self.config_height_spin, 150), (self.config_window_spin, 120),
            (self.margin_spin, 120), (self.override_combo, 180), (self.unsafe_combo, 220),
        ):
            control.setMaximumWidth(maximum_width)
        cut_form.addRow("Altura padrão", self.config_height_spin)
        cut_form.addRow("Janela padrão (%)", self.config_window_spin)
        cut_form.addRow(self.config_strict_check)
        cut_form.addRow("Margem de balão (px)", self.margin_spin)
        cut_form.addRow("Sem corte seguro", self.unsafe_combo)
        cut_form.addRow("Override manual", self.override_combo)
        cutting.setTitle("")
        cutting.setProperty("accordionBody", True)
        self.settings_cutting_section = self._collapsible_section(
            "Corte inteligente", cutting, "settings_cutting", expanded=False,
        )
        layout.addWidget(self.settings_cutting_section)

        review = QGroupBox("Revisão e exportação")
        review.setProperty("settingsCard", True)
        review_form = QFormLayout(review)
        self._configure_settings_form(review_form)
        self.review_policy_combo = QComboBox()
        self.review_policy_combo.addItems([policy.value for policy in ReviewExportPolicy])
        self.review_policy_combo.setCurrentText(self.settings.review_export_policy)
        self.auto_advance_review_check = QCheckBox("Avançar automaticamente após aceitar")
        self.auto_advance_review_check.setChecked(self.settings.auto_advance_review)
        self.review_policy_combo.setMaximumWidth(240)
        review_help = self._settings_hint(
            "Seguir perfil: Econômico admite apenas incerteza baixa com confirmação; "
            "Equilibrado confirma uma vez; Preciso exige revisão individual. Risco alto sempre bloqueia."
        )
        review_form.addRow("Cortes incertos", self.review_policy_combo)
        review_form.addRow(self.auto_advance_review_check)
        review_form.addRow(review_help)
        review.setTitle("")
        review.setProperty("accordionBody", True)
        self.settings_review_section = self._collapsible_section(
            "Revisão e exportação", review, "settings_review", expanded=False,
        )
        layout.addWidget(self.settings_review_section)

        visualization = QGroupBox("Visualização")
        visualization.setProperty("settingsCard", True)
        view_form = QFormLayout(visualization)
        self._configure_settings_form(view_form)
        self.default_zoom_spin = QSpinBox()
        self.default_zoom_spin.setRange(25, 400)
        self.default_zoom_spin.setValue(self.settings.default_zoom)
        self.initial_view_combo = QComboBox()
        self.initial_view_combo.addItems(["Original", "Saídas", "Comparação"])
        self.initial_view_combo.setCurrentText(self.settings.initial_view)
        self.default_zoom_spin.setMaximumWidth(120)
        self.initial_view_combo.setMaximumWidth(180)
        view_form.addRow("Zoom padrão (%)", self.default_zoom_spin)
        view_form.addRow("Modo inicial", self.initial_view_combo)
        self.config_overlay_checks: dict[str, QCheckBox] = {}
        for layer, label, checked in (
            ("text", "Texto visível", self.settings.show_text),
            ("balloon", "Balões visíveis", self.settings.show_balloons),
            ("inherited", "Bordas/emendas visíveis", self.settings.show_inherited),
            ("protected", "Protection Map visível", self.settings.show_protection),
        ):
            checkbox = QCheckBox(label)
            checkbox.setChecked(checked)
            self.config_overlay_checks[layer] = checkbox
            view_form.addRow(checkbox)
        view_form.addRow(self._settings_hint("Roda do mouse rola o conteúdo; Ctrl + roda altera o zoom."))
        visualization.setTitle("")
        visualization.setProperty("accordionBody", True)
        self.settings_visualization_section = self._collapsible_section(
            "Visualização", visualization, "settings_visualization", expanded=False,
        )
        layout.addWidget(self.settings_visualization_section)

        online = QGroupBox("")
        online.setProperty("settingsCard", True)
        online.setProperty("accordionBody", True)
        online_form = QFormLayout(online)
        self._configure_settings_form(online_form)
        self.online_status_label = QLabel()
        self.online_status_label.setWordWrap(True)
        open_online = QPushButton("Abrir importação online")
        open_online.clicked.connect(self._open_online_import)
        repair_online = QPushButton("Verificar e reparar")
        repair_online.setProperty("actionRole", "quiet")
        repair_online.clicked.connect(self._open_online_import)
        remove_online = QPushButton("Remover componente")
        remove_online.setProperty("actionRole", "quiet")
        remove_online.clicked.connect(self._remove_online_component)
        maintenance = QHBoxLayout(); maintenance.addWidget(open_online); maintenance.addWidget(repair_online); maintenance.addWidget(remove_online); maintenance.addStretch()
        online_form.addRow("Estado", self.online_status_label)
        online_form.addRow("Fonte homologada", QLabel("MangaDex"))
        online_form.addRow("Versão do componente", QLabel(ONLINE_MANIFEST.suwayomi_version))
        online_form.addRow(maintenance)
        self.settings_online_section = self._collapsible_section("Importação online", online, "settings_online", expanded=False)
        layout.addWidget(self.settings_online_section)
        self._refresh_online_status()

        production = QGroupBox("Redimensionamento da saída")
        production.setProperty("settingsCard", True)
        production_form = QFormLayout(production)
        self._configure_settings_form(production_form)
        self.production_preset_combo = QComboBox()
        self.production_preset_combo.addItems(["Personalizado", "Alta qualidade", "Compacto", "Lossless"])
        self.production_preset_combo.setCurrentText(self.settings.production_preset)
        self.production_preset_combo.currentTextChanged.connect(self._apply_production_preset)
        # Width is intentionally represented once, in Preparar, by the
        # explicit original/custom choice. Keep this alias for project and
        # preset integration without adding a second ambiguous `0 = original`
        # control to Produção.
        self.config_width_spin = self.width_spin
        self.config_upscale_check = QCheckBox("Permitir upscale")
        self.config_upscale_check.setChecked(self.settings.allow_upscale)
        self.config_resize_quality_combo = QComboBox()
        self.config_resize_quality_combo.addItems(["Rápida", "Padrão", "Alta"])
        self.config_resize_quality_combo.setCurrentText(self.settings.resize_quality)
        self.config_resize_filter_combo = QComboBox()
        self.config_resize_filter_combo.addItems(["lanczos", "bicubic", "bilinear", "nearest"])
        self.config_resize_filter_combo.setCurrentText(self.settings.resize_filter)
        for control, maximum_width in (
            (self.production_preset_combo, 190),
            (self.config_resize_quality_combo, 160), (self.config_resize_filter_combo, 160),
        ):
            control.setMaximumWidth(maximum_width)
        production_form.addRow("Preset", self.production_preset_combo)
        production_form.addRow(self._settings_hint(
            "A largura das imagens é escolhida em Preparar. A qualidade abaixo afeta o redimensionamento de produção."
        ))
        production_form.addRow(self.config_upscale_check)
        production_form.addRow("Qualidade", self.config_resize_quality_combo)
        production_form.addRow("Filtro avançado", self.config_resize_filter_combo)
        production_form.addRow(self._settings_hint(
            "Alterações de largura, upscale ou qualidade após a análise marcam o plano como desatualizado."
        ))
        self.config_upscale_check.toggled.connect(self.upscale_check.setChecked)
        self.upscale_check.toggled.connect(self.config_upscale_check.setChecked)
        self.resize_quality_combo = self.config_resize_quality_combo
        production.setTitle("")
        production.setProperty("accordionBody", True)
        self.production_resize_section = self._collapsible_section(
            "Redimensionamento da saída", production, "production_resize", expanded=True,
        )
        self.production_page_layout.addWidget(self.production_resize_section)

        export = QGroupBox("Formato e qualidade")
        export.setProperty("settingsCard", True)
        export_form = QFormLayout(export)
        self._configure_settings_form(export_form)
        self.format_combo = QComboBox()
        self.format_combo.addItems(["PNG", "JPG", "WEBP"])
        self.format_combo.setCurrentText(self.settings.export_format)
        self.quality_spin = QSpinBox()
        self.quality_spin.setRange(1, 100)
        self.quality_spin.setValue(self.settings.export_quality)
        self.quality_preset_combo = QComboBox()
        self.quality_preset_combo.addItems(["Personalizado", "Baixa (70)", "Média (82)", "Alta (92)", "Máxima (98)"])
        self.quality_preset_combo.setCurrentText("Personalizado")
        self.quality_preset_combo.currentTextChanged.connect(self._apply_quality_preset)
        self.compression_spin = QSpinBox()
        self.compression_spin.setRange(0, 9)
        self.compression_spin.setValue(self.settings.png_compression)
        self.webp_lossless_check = QCheckBox("WEBP sem perda (lossless)")
        self.webp_lossless_check.setChecked(self.settings.webp_lossless)
        self.png_optimize_check = QCheckBox("Otimizar PNG")
        self.png_optimize_check.setChecked(self.settings.png_optimize)
        for control, maximum_width in (
            (self.format_combo, 130), (self.quality_spin, 120),
            (self.quality_preset_combo, 180), (self.compression_spin, 120),
        ):
            control.setMaximumWidth(maximum_width)
        config_directory_row = QHBoxLayout()
        self.config_output_directory = QLineEdit(self.settings.output_directory)
        config_browse = QPushButton("Pasta…")
        config_browse.clicked.connect(self._select_config_output_directory)
        config_directory_row.addWidget(self.config_output_directory)
        config_directory_row.addWidget(config_browse)
        self.format_form = export_form
        export_form.addRow("Formato padrão", self.format_combo)
        export_form.addRow("Preset JPG/WEBP", self.quality_preset_combo)
        export_form.addRow("Qualidade JPG/WEBP (1–100)", self.quality_spin)
        export_form.addRow("Compressão PNG (sem perda)", self.compression_spin)
        export_form.addRow(self.webp_lossless_check)
        export_form.addRow(self.png_optimize_check)
        export.setTitle("")
        export.setProperty("accordionBody", True)
        self.production_format_section = self._collapsible_section(
            "Formato e qualidade", export, "production_format", expanded=False,
        )
        self.production_page_layout.addWidget(self.production_format_section)

        directories = QGroupBox("Diretórios padrão")
        directories.setProperty("settingsCard", True)
        directories_form = QFormLayout(directories)
        self._configure_settings_form(directories_form)
        directories_form.addRow("Pasta padrão de exportação", config_directory_row)
        directories.setTitle("")
        directories.setProperty("accordionBody", True)
        self.settings_directories_section = self._collapsible_section(
            "Diretórios padrão", directories, "settings_directories", expanded=False,
        )
        layout.addWidget(self.settings_directories_section)

        watermark = QGroupBox("")
        watermark.setProperty("settingsCard", True)
        self.watermark_enabled_check = QCheckBox("Ativar marca d'água")
        self.watermark_enabled_check.setChecked(self.settings.watermark_enabled)
        # Compatibility alias: project/export code consumes only the checked state.
        self.watermark_enabled_group = self.watermark_enabled_check
        watermark_form = QFormLayout(watermark)
        self._configure_settings_form(watermark_form)
        self.watermark_form = watermark_form
        self.watermark_kind_combo = QComboBox()
        self.watermark_kind_combo.addItems(["Texto", "Imagem"])
        self.watermark_kind_combo.setCurrentText("Imagem" if self.settings.watermark_kind == "image" else "Texto")
        self.watermark_text_edit = QLineEdit(self.settings.watermark_text)
        self.watermark_text_color_edit = QLineEdit(self.settings.watermark_text_color)
        text_color_button = QPushButton("Cor…")
        text_color_button.clicked.connect(lambda: self._choose_watermark_color(self.watermark_text_color_edit, "Cor do texto"))
        text_color_row = QHBoxLayout(); text_color_row.addWidget(self.watermark_text_color_edit); text_color_row.addWidget(text_color_button)
        self.watermark_text_color_row = text_color_row
        self.watermark_font_edit = QLineEdit(self.settings.watermark_font_path)
        font_browse = QPushButton("Fonte…")
        font_browse.clicked.connect(self._select_watermark_font)
        font_row = QHBoxLayout(); font_row.addWidget(self.watermark_font_edit); font_row.addWidget(font_browse)
        self.watermark_font_row = font_row
        self.watermark_text_size_spin = QSpinBox(); self.watermark_text_size_spin.setRange(8, 512); self.watermark_text_size_spin.setValue(self.settings.watermark_text_size)
        self.watermark_outline_check = QCheckBox("Contorno")
        self.watermark_outline_check.setChecked(self.settings.watermark_outline_enabled)
        self.watermark_outline_color_edit = QLineEdit(self.settings.watermark_outline_color)
        outline_color_button = QPushButton("Cor…")
        outline_color_button.clicked.connect(lambda: self._choose_watermark_color(self.watermark_outline_color_edit, "Cor do contorno"))
        outline_color_row = QHBoxLayout(); outline_color_row.addWidget(self.watermark_outline_color_edit); outline_color_row.addWidget(outline_color_button)
        self.watermark_outline_color_row = outline_color_row
        self.watermark_outline_width_spin = QSpinBox(); self.watermark_outline_width_spin.setRange(0, 32); self.watermark_outline_width_spin.setValue(self.settings.watermark_outline_width)
        self.watermark_image_edit = QLineEdit(self.settings.watermark_image_path)
        image_browse = QPushButton("Imagem…")
        image_browse.clicked.connect(self._select_watermark_image)
        image_row = QHBoxLayout(); image_row.addWidget(self.watermark_image_edit); image_row.addWidget(image_browse)
        self.watermark_image_row = image_row
        self.watermark_scale_spin = QSpinBox(); self.watermark_scale_spin.setRange(1, 400); self.watermark_scale_spin.setValue(self.settings.watermark_image_scale)
        self.watermark_trim_check = QCheckBox("Remover bordas transparentes")
        self.watermark_trim_check.setChecked(self.settings.watermark_trim_transparent)
        self.watermark_opacity_spin = QSpinBox(); self.watermark_opacity_spin.setRange(0, 100); self.watermark_opacity_spin.setValue(self.settings.watermark_opacity)
        self.watermark_rotation_spin = QSpinBox(); self.watermark_rotation_spin.setRange(-360, 360); self.watermark_rotation_spin.setValue(self.settings.watermark_rotation)
        legacy_position = self.settings.watermark_position
        self.watermark_mode_combo = QComboBox()
        self.watermark_mode_combo.addItems(["Fixo", "Personalizado", "Inteligente"])
        self.watermark_mode_combo.setCurrentText("Inteligente" if legacy_position == "intelligent" else "Personalizado" if legacy_position == "custom" else "Fixo")
        self.watermark_position_combo = QComboBox()
        self.watermark_position_combo.addItems(["Superior esquerda", "Superior direita", "Inferior esquerda", "Inferior direita"])
        self.watermark_position_combo.setCurrentText({"top_left": "Superior esquerda", "top_right": "Superior direita", "bottom_left": "Inferior esquerda", "bottom_right": "Inferior direita"}.get(legacy_position, "Inferior direita"))
        self.watermark_region_combo = QComboBox()
        self.watermark_region_combo.addItems(["Superior esquerda", "Superior direita", "Inferior esquerda", "Inferior direita", "Livre"])
        self.watermark_region_combo.setCurrentText({"top_left": "Superior esquerda", "top_right": "Superior direita", "bottom_left": "Inferior esquerda", "bottom_right": "Inferior direita", "free": "Livre"}.get(self.settings.watermark_intelligent_region, "Livre" if self._legacy_intelligent_region else "Inferior direita"))
        if self._legacy_intelligent_region:
            self.watermark_region_combo.setToolTip(f"Projeto/configuração legada preserva a região '{self._legacy_intelligent_region}'. Escolha outra região para substituí-la.")
        self.watermark_allow_outside_region_check = QCheckBox("Permitir fallback fora da região")
        self.watermark_allow_outside_region_check.setChecked(self.settings.watermark_intelligent_allow_outside_region)
        self.watermark_snap_check = QCheckBox("Snap suave nas bordas/cantos")
        self.watermark_snap_check.setChecked(self.settings.watermark_snap_enabled)
        self.watermark_snap_tolerance_spin = QSpinBox(); self.watermark_snap_tolerance_spin.setRange(1, 32); self.watermark_snap_tolerance_spin.setValue(self.settings.watermark_snap_tolerance)
        self.watermark_margin_spin = QSpinBox(); self.watermark_margin_spin.setRange(0, 1000); self.watermark_margin_spin.setValue(self.settings.watermark_margin)
        self.watermark_x_spin = QSpinBox(); self.watermark_x_spin.setRange(0, 100); self.watermark_x_spin.setValue(self.settings.watermark_custom_x)
        self.watermark_y_spin = QSpinBox(); self.watermark_y_spin.setRange(0, 100); self.watermark_y_spin.setValue(self.settings.watermark_custom_y)
        custom_row = QHBoxLayout(); custom_row.addWidget(QLabel("X%")); custom_row.addWidget(self.watermark_x_spin); custom_row.addWidget(QLabel("Y%")); custom_row.addWidget(self.watermark_y_spin)
        self.watermark_custom_row = custom_row
        self.watermark_repeat_check = QCheckBox("Repetir")
        self.watermark_repeat_check.setChecked(self.settings.watermark_repeat)
        self.watermark_spacing_spin = QSpinBox(); self.watermark_spacing_spin.setRange(1, 3000); self.watermark_spacing_spin.setValue(self.settings.watermark_repeat_spacing)
        self.watermark_apply_combo = QComboBox(); self.watermark_apply_combo.addItems(["Todas as saídas", "Saídas selecionadas", "Intervalo / frequência"])
        self.watermark_apply_combo.setCurrentIndex({"all": 0, "selected": 1, "range": 2}.get(self.settings.watermark_apply_to, 0))
        self.watermark_output_list = QListWidget(); self.watermark_output_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection); self.watermark_output_list.setMaximumHeight(100)
        self.watermark_range_start_spin = QSpinBox(); self.watermark_range_start_spin.setRange(1, 100000); self.watermark_range_start_spin.setValue(self.settings.watermark_range_start)
        self.watermark_range_end_spin = QSpinBox(); self.watermark_range_end_spin.setRange(1, 100000); self.watermark_range_end_spin.setValue(self.settings.watermark_range_end)
        self.watermark_range_interval_spin = QSpinBox(); self.watermark_range_interval_spin.setRange(1, 100000); self.watermark_range_interval_spin.setValue(self.settings.watermark_range_interval)
        schedule_row = QHBoxLayout(); schedule_row.addWidget(QLabel("De")); schedule_row.addWidget(self.watermark_range_start_spin); schedule_row.addWidget(QLabel("até")); schedule_row.addWidget(self.watermark_range_end_spin); schedule_row.addWidget(QLabel("a cada")); schedule_row.addWidget(self.watermark_range_interval_spin)
        self.watermark_schedule_row = schedule_row
        self.watermark_intelligent_margin_spin = QSpinBox(); self.watermark_intelligent_margin_spin.setRange(0, 1000); self.watermark_intelligent_margin_spin.setValue(self.settings.watermark_intelligent_margin)
        self.watermark_consistent_check = QCheckBox("Manter posição consistente")
        self.watermark_consistent_check.setChecked(self.settings.watermark_intelligent_consistent)
        self.watermark_show_analysis_check = QCheckBox("Mostrar análise da marca")
        self.watermark_show_analysis_check.setChecked(self.settings.watermark_show_analysis)
        self.recalculate_watermark_button = QPushButton("Recalcular posição inteligente")
        self.recalculate_watermark_button.clicked.connect(self._recalculate_intelligent_watermark)
        self.watermark_manual_button = QPushButton("Aplicar posição manual à saída")
        self.watermark_manual_button.clicked.connect(self._apply_manual_watermark_position)
        self.watermark_restore_button = QPushButton("Restaurar sugestão inteligente")
        self.watermark_restore_button.clicked.connect(self._restore_intelligent_watermark)
        self.watermark_undo_button = QPushButton("Desfazer ajuste")
        self.watermark_undo_button.clicked.connect(self._undo_watermark_edit)
        self.watermark_redo_button = QPushButton("Refazer ajuste")
        self.watermark_redo_button.clicked.connect(self._redo_watermark_edit)
        self.watermark_diagnostic_label = QLabel("Posicionamento inteligente ainda não calculado.")
        self.watermark_diagnostic_label.setWordWrap(True)
        watermark_form.addRow(self.watermark_enabled_check)
        watermark_form.addRow("Tipo", self.watermark_kind_combo)
        watermark_form.addRow("Texto", self.watermark_text_edit)
        watermark_form.addRow("Cor do texto", text_color_row)
        watermark_form.addRow("Fonte (vazio = sistema)", font_row)
        watermark_form.addRow("Tamanho do texto", self.watermark_text_size_spin)
        watermark_form.addRow(self.watermark_outline_check)
        watermark_form.addRow("Cor do contorno", outline_color_row)
        watermark_form.addRow("Espessura do contorno", self.watermark_outline_width_spin)
        watermark_form.addRow("Imagem", image_row)
        watermark_form.addRow("Escala imagem (%)", self.watermark_scale_spin)
        watermark_form.addRow("Enquadramento da imagem", self.watermark_trim_check)
        watermark_form.addRow("Opacidade (%)", self.watermark_opacity_spin)
        watermark_form.addRow("Rotação (°)", self.watermark_rotation_spin)
        watermark_form.addRow("Modo", self.watermark_mode_combo)
        watermark_form.addRow("Posição fixa", self.watermark_position_combo)
        watermark_form.addRow("Região preferida", self.watermark_region_combo)
        watermark_form.addRow(self.watermark_allow_outside_region_check)
        watermark_form.addRow(self.watermark_snap_check)
        watermark_form.addRow("Tolerância do snap (px)", self.watermark_snap_tolerance_spin)
        watermark_form.addRow("Margem (px)", self.watermark_margin_spin)
        watermark_form.addRow("Personalizada", custom_row)
        watermark_form.addRow(self.watermark_repeat_check)
        watermark_form.addRow("Espaçamento (px)", self.watermark_spacing_spin)
        watermark_form.addRow("Aplicar", self.watermark_apply_combo)
        watermark_form.addRow("Saídas", self.watermark_output_list)
        watermark_form.addRow("Intervalo (saídas)", schedule_row)
        watermark_form.addRow("Distância de proteção (px)", self.watermark_intelligent_margin_spin)
        watermark_form.addRow(self.watermark_consistent_check)
        watermark_form.addRow(self.watermark_show_analysis_check)
        watermark_form.addRow(self.recalculate_watermark_button)
        watermark_form.addRow(self.watermark_manual_button)
        watermark_form.addRow(self.watermark_restore_button)
        watermark_form.addRow(self.watermark_undo_button)
        watermark_form.addRow(self.watermark_redo_button)
        watermark_form.addRow(self.watermark_diagnostic_label)
        watermark.setProperty("accordionBody", True)
        self.production_watermark_section = self._collapsible_section(
            "Marca d'água", watermark, "production_watermark", expanded=False,
        )
        self.production_page_layout.addWidget(self.production_watermark_section)
        self.production_page_layout.addStretch()

        for control in (
            self.format_combo, self.quality_spin, self.compression_spin, self.webp_lossless_check,
            self.png_optimize_check, self.watermark_enabled_group, self.watermark_kind_combo,
            self.watermark_text_edit, self.watermark_text_color_edit, self.watermark_font_edit, self.watermark_text_size_spin,
            self.watermark_outline_check, self.watermark_outline_color_edit, self.watermark_outline_width_spin,
            self.watermark_image_edit, self.watermark_scale_spin, self.watermark_trim_check, self.watermark_opacity_spin,
            self.watermark_rotation_spin, self.watermark_mode_combo, self.watermark_position_combo,
            self.watermark_region_combo, self.watermark_allow_outside_region_check, self.watermark_snap_check,
            self.watermark_snap_tolerance_spin, self.watermark_margin_spin,
            self.watermark_x_spin, self.watermark_y_spin, self.watermark_repeat_check,
            self.watermark_spacing_spin, self.watermark_apply_combo, self.watermark_range_start_spin, self.watermark_range_end_spin, self.watermark_range_interval_spin, self.watermark_intelligent_margin_spin,
            self.watermark_consistent_check, self.watermark_show_analysis_check,
        ):
            signal = getattr(control, "valueChanged", None) or getattr(control, "textChanged", None) or getattr(control, "currentTextChanged", None) or getattr(control, "toggled", None)
            if signal is not None:
                signal.connect(self._refresh_production_preview)
        self.watermark_output_list.itemSelectionChanged.connect(self._refresh_production_preview)
        self.watermark_mode_combo.currentTextChanged.connect(self._update_watermark_mode_controls)
        self.watermark_apply_combo.currentTextChanged.connect(self._update_watermark_target_controls)
        self.watermark_kind_combo.currentTextChanged.connect(self._update_watermark_visibility)
        self.format_combo.currentTextChanged.connect(self._update_format_controls)
        self.watermark_outline_check.toggled.connect(self._update_watermark_visibility)
        self.watermark_repeat_check.toggled.connect(self._update_watermark_visibility)
        self.watermark_position_combo.currentTextChanged.connect(self._replace_legacy_fixed_position)
        self.watermark_region_combo.currentTextChanged.connect(self._replace_legacy_intelligent_region)
        self._update_watermark_mode_controls()
        self._update_watermark_target_controls()
        self._update_watermark_visibility()
        self._update_format_controls()
        self._update_processing_controls()

        apply_button = QPushButton("Aplicar configurações")
        apply_button.setObjectName("primaryAction")
        apply_button.clicked.connect(self._save_configuration)
        layout.addWidget(apply_button)
        layout.addStretch()
        scroll.setWidget(content)
        return scroll

    def _items(self) -> list[ImageItem]:
        return [self.image_list.item(index).data(Qt.ItemDataRole.UserRole) for index in range(self.image_list.count())]

    def _chapter_by_id(self, chapter_id: str) -> ChapterDocument | None:
        return next((chapter for chapter in self._chapters if chapter.chapter_id == chapter_id), None)

    def _active_document(self) -> ChapterDocument | None:
        return self._chapter_by_id(self._active_chapter_id)

    def _capture_active_chapter(self) -> None:
        if self._suspend_chapter_sync:
            return
        document = self._active_document()
        if document is None or document.state is ChapterState.ANALYZING:
            return
        document.items = self._items()
        document.plan = self._chapter
        document.placements = dict(self._watermark_placements)
        document.analyzed_fingerprints = dict(self._analyzed_source_fingerprints)
        if document.plan is not None and not document.stale_reasons and document.state is not ChapterState.ANALYZING:
            document.state = (
                ChapterState.NEEDS_REVIEW if summarize_review(document.plan.cuts).pending else ChapterState.READY
            )
        if self._chapter is None and document.state in {
            ChapterState.ANALYZED, ChapterState.NEEDS_REVIEW, ChapterState.READY,
        }:
            document.state = ChapterState.IMPORTED
        self._refresh_chapter_list()

    def _refresh_chapter_list(self) -> None:
        if not hasattr(self, "chapter_list"):
            return
        selected_ids = {
            str(item.data(Qt.ItemDataRole.UserRole)) for item in self.chapter_list.selectedItems()
        }
        self.chapter_list.blockSignals(True)
        self.chapter_list.clear()
        active_row = -1
        for index, chapter in enumerate(self._chapters):
            item = QListWidgetItem(
                f"{chapter.display_name}\n{chapter.page_count} páginas · {chapter.state.label}"
            )
            item.setData(Qt.ItemDataRole.UserRole, chapter.chapter_id)
            details = [f"Origem: {chapter.origin.value}"]
            if chapter.work_title:
                details.append(f"Obra: {chapter.work_title}")
            if chapter.error:
                details.append(chapter.error)
            item.setToolTip("\n".join(details))
            self.chapter_list.addItem(item)
            if chapter.chapter_id == self._active_chapter_id:
                active_row = index
        if active_row >= 0:
            self.chapter_list.setCurrentRow(active_row)
        for index in range(self.chapter_list.count()):
            item = self.chapter_list.item(index)
            if str(item.data(Qt.ItemDataRole.UserRole)) in selected_ids:
                item.setSelected(True)
        self.chapter_list.blockSignals(False)
        self._update_chapter_action_menus()

    def _activate_selected_chapter(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        self._activate_chapter(str(current.data(Qt.ItemDataRole.UserRole)))

    def _activate_chapter(self, chapter_id: str, *, load_preview: bool = True) -> bool:
        document = self._chapter_by_id(chapter_id)
        if document is None or document.state is ChapterState.ANALYZING:
            return False
        if chapter_id == self._active_chapter_id and self._items() == document.items:
            return True
        self._capture_active_chapter()
        self._suspend_chapter_sync = True
        try:
            self._active_chapter_id = chapter_id
            self.image_list.blockSignals(True)
            self.image_list.clear()
            self._add_items(document.items)
            self.image_list.blockSignals(False)
            self._chapter = document.plan
            self._watermark_placements = dict(document.placements)
            self._watermark_diagnostics = {
                index: PlacementDiagnostics(value) for index, value in document.placements.items()
            }
            self._analyzed_source_fingerprints = dict(document.analyzed_fingerprints)
            self._history = CutEditHistory(document.plan) if document.plan else None
            self._invalidation.clear()
            for reason in document.stale_reasons:
                self._invalidation.mark("maximum_height", reason)
            if document.plan:
                self.original_view.set_chapter(document.plan)
                self.comparison_original.set_chapter(document.plan)
            else:
                self.original_view.set_chapter(None)
                self.comparison_original.set_chapter(None)
                self.output_preview.clear_preview()
                self.comparison_output.clear_preview()
            self._refresh_outputs(
                preferred_segment=0 if document.plan else None,
                load_preview=load_preview,
            )
            self._set_workflow_stage(
                WorkflowStage.REVIEW if document.state is ChapterState.NEEDS_REVIEW else WorkflowStage.PREPARE
            )
            self._update_workspace_state()
            self._update_edit_buttons()
        finally:
            self.image_list.blockSignals(False)
            self._suspend_chapter_sync = False
        self._refresh_chapter_list()
        self.statusBar().showMessage(f"Capítulo ativo: {document.display_name}.")
        return True

    def _append_chapters(self, chapters: list[ChapterDocument], *, activate_last: bool = True) -> None:
        for incoming in chapters:
            existing = self._chapter_by_id(incoming.chapter_id)
            if existing is None:
                self._chapters.append(incoming)
            else:
                existing.items = incoming.items
                existing.name = incoming.name
                existing.number = incoming.number
                existing.work_title = incoming.work_title
                existing.source_order = incoming.source_order
                existing.scanlator = incoming.scanlator
                existing.plan = None
                existing.state = ChapterState.IMPORTED
                existing.error = ""
        self._refresh_chapter_list()
        if chapters and activate_last:
            if self._thread is None:
                self._activate_chapter(chapters[-1].chapter_id)
            else:
                self._pending_chapter_activation = chapters[-1].chapter_id
        self._set_project_dirty("A lista de capítulos mudou.", "sources")

    def _choose_multiple_directories(self, title: str) -> list[Path]:
        dialog = QFileDialog(self, title, str(self._settings_store.value("paths/last_source_directory", "")))
        dialog.setFileMode(QFileDialog.FileMode.Directory)
        dialog.setOption(QFileDialog.Option.ShowDirsOnly, True)
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        for view_type in (QListView, QTreeView):
            for view in dialog.findChildren(view_type):
                view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        if dialog.exec() != QFileDialog.DialogCode.Accepted:
            return []
        return [Path(value).resolve() for value in dialog.selectedFiles()]

    def _import_chapter_directories(self) -> None:
        directories = self._choose_multiple_directories("Selecionar pastas de capítulos")
        if directories:
            self._settings_store.setValue("paths/last_source_directory", str(directories[0].parent))
            self._run_in_worker(
                lambda report, cancellation: self._load_local_chapter_batch(directories, report, cancellation),
                self._finish_local_chapter_batch,
            )

    def _import_chapter_directory(self) -> None:
        initial = str(self._settings_store.value("paths/last_source_directory", ""))
        selected = QFileDialog.getExistingDirectory(self, "Selecionar pasta do capítulo", initial)
        if not selected:
            return
        directory = Path(selected).resolve()
        self._settings_store.setValue("paths/last_source_directory", str(directory.parent))
        self._run_in_worker(
            lambda report, cancellation: self._load_local_chapter_batch([directory], report, cancellation),
            self._finish_local_chapter_batch,
        )

    def _import_work_directory(self) -> None:
        initial = str(self._settings_store.value("paths/last_source_directory", ""))
        selected = QFileDialog.getExistingDirectory(self, "Selecionar pasta da obra", initial)
        if not selected:
            return
        root = Path(selected).resolve()
        directories = discover_chapter_directories(root)
        if not directories:
            QMessageBox.information(self, "Nenhum capítulo", "A pasta não contém imagens nem subpastas de capítulo reconhecíveis.")
            return
        if directories != [root] and image_paths_in(root):
            QMessageBox.information(
                self,
                "Imagens soltas não importadas",
                "A pasta-raiz também contém imagens. Como há subpastas de capítulos válidas, "
                "somente as subpastas serão importadas para não misturar páginas entre capítulos.",
            )
        self._settings_store.setValue("paths/last_source_directory", str(root))
        self._run_in_worker(
            lambda report, cancellation: self._load_local_chapter_batch(directories, report, cancellation, root.name),
            self._finish_local_chapter_batch,
        )

    @staticmethod
    def _load_local_chapter_batch(
        directories: list[Path], report: ProgressCallback, cancellation: CancellationToken,
        work_title: str = "",
    ) -> tuple[list[ChapterDocument], list[str]]:
        chapters: list[ChapterDocument] = []
        errors: list[str] = []
        for index, directory in enumerate(directories, start=1):
            cancellation.raise_if_cancelled()
            loaded, current_errors = load_local_chapter_directories([directory])
            for chapter in loaded:
                chapter.work_title = work_title
            chapters.extend(loaded)
            errors.extend(current_errors)
            report(round(index * 100 / max(1, len(directories))), f"Importando capítulo {index} de {len(directories)}…")
        return chapters, errors

    def _finish_local_chapter_batch(self, result: object) -> None:
        chapters, errors = result  # type: ignore[misc]
        self._append_chapters(chapters)
        if errors:
            QMessageBox.warning(self, "Algumas pastas foram ignoradas", "\n".join(errors))
        self.statusBar().showMessage(f"{len(chapters)} capítulo(s) local(is) importado(s), sem misturar páginas.")

    def _selected_chapter_ids(self) -> list[str]:
        if not hasattr(self, "chapter_list"):
            return []
        return [str(item.data(Qt.ItemDataRole.UserRole)) for item in self.chapter_list.selectedItems()]

    def _analyze_selected_chapters(self) -> None:
        chapter_ids = self._selected_chapter_ids()
        if not chapter_ids and self._active_chapter_id:
            chapter_ids = [self._active_chapter_id]
        self._start_analysis_queue(chapter_ids)

    def _analyze_pending_chapters(self) -> None:
        pending_states = {
            ChapterState.IMPORTED, ChapterState.QUEUED, ChapterState.INTERRUPTED,
            ChapterState.CANCELLED, ChapterState.FAILED,
        }
        self._start_analysis_queue([chapter.chapter_id for chapter in self._chapters if chapter.state in pending_states])

    def _start_analysis_queue(self, chapter_ids: list[str]) -> None:
        if self._thread is not None:
            self.statusBar().showMessage("Aguarde ou cancele a operação atual antes de iniciar a fila.")
            return
        valid = [chapter_id for chapter_id in chapter_ids if (chapter := self._chapter_by_id(chapter_id)) and chapter.items]
        if not valid:
            QMessageBox.information(self, "Fila vazia", "Não há capítulos com páginas para analisar.")
            return
        self._capture_active_chapter()
        self._analysis_queue.start(valid)
        for position, chapter_id in enumerate(valid, start=1):
            chapter = self._chapter_by_id(chapter_id)
            if chapter:
                chapter.state = ChapterState.QUEUED
                chapter.queue_position = position
                chapter.error = ""
        self._refresh_chapter_list()
        self._set_project_dirty("A fila de análise foi preparada.", "view")
        try:
            target = recovery_path(self._project_path, self._project_session_id)
            self._analysis_queue_recovery_payload = self._project_snapshot(self._project_path or target)
            self._analysis_queue_recovery_payload["recovery"] = {
                "project_path": str(self._project_path) if self._project_path else None
            }
            save_payload(target, self._analysis_queue_recovery_payload)
        except (OSError, ProjectError) as error:
            self._analysis_queue_recovery_payload = None
            logger.warning("Não foi possível criar checkpoint inicial da fila: %s", error)
        self._start_next_analysis_queue_item()

    def _start_next_analysis_queue_item(self) -> None:
        chapter_id = self._analysis_queue.take_next()
        if chapter_id is None:
            self.chapter_queue_label.setText(
                "Fila pausada" if self._analysis_queue.stop_after_current and self._analysis_queue.pending else "Fila concluída"
            )
            self._refresh_chapter_list()
            return
        document = self._chapter_by_id(chapter_id)
        if document is None:
            self._analysis_queue.cancel_current()
            QTimer.singleShot(0, self._start_next_analysis_queue_item)
            return
        document.state = ChapterState.ANALYZING
        document.queue_position = self._analysis_queue.current_ordinal
        self.chapter_queue_label.setText(
            f"Capítulo {self._analysis_queue.current_ordinal} de {self._analysis_queue.total}: {document.display_name}"
        )
        self._refresh_chapter_list()
        self._checkpoint_analysis_queue_document(document)
        self._analyze(document.chapter_id)
        if self._thread is None:
            document.state = ChapterState.INTERRUPTED
            document.error = "A análise não foi iniciada."
            self._analysis_queue.cancel_current()
            QTimer.singleShot(0, self._start_next_analysis_queue_item)

    def _stop_analysis_queue_after_current(self) -> None:
        if self._analysis_queue.current is None:
            return
        self._analysis_queue.stop_after_current = True
        self.chapter_queue_label.setText("A fila será pausada após o capítulo atual.")
        self._update_chapter_action_menus()

    def _cancel_analysis_queue(self) -> None:
        for chapter_id in self._analysis_queue.cancel_all():
            chapter = self._chapter_by_id(chapter_id)
            if chapter:
                chapter.state = ChapterState.CANCELLED
                chapter.queue_position = None
                self._checkpoint_analysis_queue_document(chapter)
        if self._worker and self._analysis_queue.current:
            self._worker.cancellation.cancel()
            self.statusBar().showMessage("Cancelando o capítulo atual e o restante da fila…")
        self._refresh_chapter_list()

    def _selected_or_active_chapter_ids(self) -> list[str]:
        selected = self._selected_chapter_ids()
        return selected or ([self._active_chapter_id] if self._active_chapter_id else [])

    @staticmethod
    def _state_after_queue_removal(chapter: ChapterDocument) -> ChapterState:
        if chapter.plan is not None and not chapter.stale_reasons:
            return ChapterState.NEEDS_REVIEW if summarize_review(chapter.plan.cuts).pending else ChapterState.READY
        return ChapterState.IMPORTED

    def _remove_selected_from_analysis_queue(self) -> None:
        selected = self._selected_or_active_chapter_ids()
        if not selected:
            QMessageBox.information(self, "Nenhum capítulo selecionado", "Selecione um capítulo da fila para removê-lo.")
            return
        current = self._analysis_queue.current
        removable = [chapter_id for chapter_id in selected if chapter_id != current]
        removed = self._analysis_queue.remove_pending(removable)
        for chapter_id in removed:
            chapter = self._chapter_by_id(chapter_id)
            if chapter is not None:
                chapter.state = self._state_after_queue_removal(chapter)
                chapter.queue_position = None
                chapter.error = ""
        if current in selected:
            QMessageBox.information(
                self,
                "Capítulo em análise",
                "O capítulo que está sendo analisado não pode ser removido da fila. Cancele a análise primeiro e remova-o depois que ela terminar.",
            )
        if not removed:
            return
        for position, chapter_id in enumerate(self._analysis_queue.pending, start=len(self._analysis_queue.completed) + (1 if current else 0) + 1):
            chapter = self._chapter_by_id(chapter_id)
            if chapter is not None:
                chapter.queue_position = position
        self._refresh_chapter_list()
        self._set_project_dirty("Capítulos removidos da fila de análise.", "view")
        self.statusBar().showMessage(f"{len(removed)} capítulo(s) removido(s) da fila; permanecem no projeto.")

    def _clear_active_chapter_workspace(self) -> None:
        self._active_chapter_id = ""
        self._suspend_chapter_sync = True
        try:
            self.image_list.clear()
            self._chapter = None
            self._history = None
            self._watermark_placements.clear()
            self._watermark_diagnostics.clear()
            self.original_view.set_chapter(None)
            self.comparison_original.set_chapter(None)
            self.output_preview.clear_preview()
            self.comparison_output.clear_preview()
            self._refresh_outputs(load_preview=False)
        finally:
            self._suspend_chapter_sync = False
        self._update_workspace_state()
        self._update_edit_buttons()

    def _remove_selected_chapters(self) -> None:
        selected = self._selected_or_active_chapter_ids()
        if not selected:
            QMessageBox.information(self, "Nenhum capítulo selecionado", "Selecione um capítulo para removê-lo do projeto.")
            return
        current = self._analysis_queue.current
        if current in selected:
            QMessageBox.information(
                self,
                "Capítulo em análise",
                "O capítulo que está sendo analisado não pode ser removido. Cancele a análise e aguarde o término seguro antes de removê-lo.",
            )
            return
        documents = [chapter for chapter in self._chapters if chapter.chapter_id in selected]
        if not documents:
            return
        needs_confirmation = any(
            chapter.plan is not None or chapter.placements or chapter.state not in {ChapterState.IMPORTED, ChapterState.QUEUED}
            for chapter in documents
        )
        if needs_confirmation and QMessageBox.question(
            self,
            "Remover capítulo",
            f"Remover {len(documents)} capítulo(s) do projeto? Análises e ajustes desses capítulos serão descartados.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        self._capture_active_chapter()
        removing = {chapter.chapter_id for chapter in documents}
        was_active = self._active_chapter_id in removing
        self._chapters = [chapter for chapter in self._chapters if chapter.chapter_id not in removing]
        self._analysis_queue.remove_pending(removing)
        self._analysis_queue.completed = [chapter_id for chapter_id in self._analysis_queue.completed if chapter_id not in removing]
        self._export_chapter_queue = [chapter_id for chapter_id in self._export_chapter_queue if chapter_id not in removing]
        if was_active:
            replacement = next((chapter for chapter in self._chapters if chapter.state is not ChapterState.ANALYZING), None)
            if replacement is None:
                self._clear_active_chapter_workspace()
            else:
                self._active_chapter_id = ""
                self._activate_chapter(replacement.chapter_id)
        self._refresh_chapter_list()
        self._set_project_dirty("Capítulos removidos do projeto.", "sources")
        self.statusBar().showMessage(f"{len(documents)} capítulo(s) removido(s) do projeto.")

    def _checkpoint_analysis_queue_document(self, document: ChapterDocument) -> None:
        payload = self._analysis_queue_recovery_payload
        if payload is None:
            return
        for record in payload.get("chapters", []):
            if str(record.get("id", "")) != document.chapter_id:
                continue
            record["state"] = document.state.value
            record["queue_position"] = document.queue_position
            record["error"] = document.error
            record["has_analysis"] = document.plan is not None
            record["cuts"] = [cut_record(cut) for cut in document.plan.cuts] if document.plan else []
            record["watermark_placements"] = [placement_record(value) for value in document.placements.values()]
            break
        payload["active_chapter_id"] = self._active_chapter_id
        payload["analysis_queue"] = list(self._analysis_queue.pending)
        try:
            save_payload(recovery_path(self._project_path, self._project_session_id), payload)
        except (OSError, ProjectError) as error:
            logger.warning("Não foi possível atualizar checkpoint da fila: %s", error)

    def _export_selected_chapters(self) -> None:
        self._start_chapter_export_queue(self._selected_chapter_ids())

    def _export_ready_chapters(self) -> None:
        self._start_chapter_export_queue([
            chapter.chapter_id for chapter in self._chapters if chapter.state is ChapterState.READY
        ])

    def _start_chapter_export_queue(self, chapter_ids: list[str]) -> None:
        if self._thread is not None:
            self.statusBar().showMessage("Aguarde ou cancele a operação atual antes de exportar capítulos.")
            return
        ready = [
            chapter_id for chapter_id in dict.fromkeys(chapter_ids)
            if (chapter := self._chapter_by_id(chapter_id)) is not None
            and chapter.plan is not None and chapter.state is ChapterState.READY
        ]
        if not ready:
            QMessageBox.information(self, "Nenhum capítulo pronto", "Selecione capítulos analisados e sem revisão pendente.")
            return
        root_text = self.output_directory.text().strip()
        if not root_text:
            selected = QFileDialog.getExistingDirectory(self, "Pasta raiz para os capítulos exportados")
            if not selected:
                return
            root_text = selected
        self._capture_active_chapter()
        self._export_chapter_queue = ready
        self._export_chapter_total = len(ready)
        self._export_chapter_completed = 0
        self._export_chapter_root = Path(root_text).resolve()
        self._export_chapter_used_paths.clear()
        self._start_next_chapter_export()

    def _start_next_chapter_export(self) -> None:
        if not self._export_chapter_queue:
            if self._export_chapter_total:
                self.statusBar().showMessage(
                    f"Exportação em lote concluída: {self._export_chapter_completed}/{self._export_chapter_total} capítulo(s)."
                )
            if self._export_chapter_root is not None:
                self.output_directory.setText(str(self._export_chapter_root))
            self._export_chapter_total = 0
            self._export_chapter_root = None
            return
        chapter_id = self._export_chapter_queue.pop(0)
        document = self._chapter_by_id(chapter_id)
        if document is None or document.plan is None or self._export_chapter_root is None:
            QTimer.singleShot(0, self._start_next_chapter_export)
            return
        if not self._activate_chapter(chapter_id, load_preview=False):
            self._export_chapter_queue.insert(0, chapter_id)
            return
        destination = chapter_output_path(self._export_chapter_root, document, self._export_chapter_used_paths)
        try:
            destination.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self._export_chapter_queue.clear()
            self._export_chapter_total = 0
            self.chapter_queue_label.setText("Exportação em lote interrompida")
            QMessageBox.critical(
                self, "Não foi possível preparar a pasta do capítulo",
                f"{document.display_name}\n\n{error}",
            )
            return
        self.output_directory.setText(str(destination))
        ordinal = self._export_chapter_completed + 1
        self.chapter_queue_label.setText(f"Exportando capítulo {ordinal} de {self._export_chapter_total}")
        if not self._export(close_after_export=False):
            self._export_chapter_queue.clear()
            self._export_chapter_total = 0
            self.chapter_queue_label.setText("Exportação em lote interrompida")

    def _add_items(self, items: list[ImageItem]) -> None:
        existing = {item.path for item in self._items()}
        for image_item in items:
            if image_item.path in existing:
                continue
            item = QListWidgetItem(f"{image_item.name}\n{image_item.width} × {image_item.height} · {image_item.image_format}")
            item.setData(Qt.ItemDataRole.UserRole, image_item)
            item.setToolTip(str(image_item.path))
            self.image_list.addItem(item)
        self._update_workspace_state()

    def _import_images(self) -> None:
        initial = str(self._settings_store.value("paths/last_source_directory", ""))
        paths, _ = QFileDialog.getOpenFileNames(self, "Importar imagens", initial, "Imagens (*.png *.jpg *.jpeg *.webp)")
        if paths:
            self._settings_store.setValue("paths/last_source_directory", str(Path(paths[0]).parent))
            self._run_in_worker(lambda _report, _cancel: load_image_items(paths), self._finish_import)

    def _open_online_import(self) -> None:
        """Open the opt-in surface; creating the app never starts its local component."""
        if self._thread is not None:
            self.statusBar().showMessage("Aguarde a operação atual terminar antes de importar online.")
            return
        dialog = OnlineImportDialog(
            self, backend=self._online_backend_for_ui(),
            import_pages=lambda _downloaded, completion: completion(False) or False,
        )
        dialog.import_pages = lambda downloaded, completion: self._import_online_pages(
            downloaded, completion, prompt_parent=dialog,
        )
        dialog.exec()
        self._refresh_online_status()

    def _online_backend_for_ui(self) -> OnlineBackend:
        if self._online_backend is None:
            self._online_backend = OnlineBackend()
        return self._online_backend

    def _refresh_online_status(self) -> None:
        if not hasattr(self, "online_status_label"):
            return
        engine = self._online_backend_for_ui().engine
        present = engine.jar.is_file() and engine.java.is_file()
        size = engine.install_size / 1024 / 1024
        self.online_status_label.setText(
            f"{'Pronto para abrir' if present else 'Não preparado'} · componente local aproximado: {size:.0f} MB · obras fixadas permanecem no LobiStitch."
        )

    def _remove_online_component(self) -> None:
        backend = self._online_backend_for_ui()
        if QMessageBox.question(
            self, "Remover componente online",
            "Remover o componente local e dados temporários de importação? Obras fixadas e páginas já usadas por projetos serão preservadas.",
            QMessageBox.StandardButton.Remove | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Remove:
            return
        self._run_in_worker(lambda _report, _cancellation: backend.remove_component(), lambda _result: self._online_component_removed())

    def _online_component_removed(self) -> None:
        self._refresh_online_status()
        self.statusBar().showMessage("Componente online removido; obras fixadas foram preservadas.")

    def _import_online_pages(
        self,
        downloaded: DownloadedChapter,
        completion: Callable[[bool], None] | None = None,
        *,
        prompt_parent: QWidget | None = None,
    ) -> bool:
        """Schedule staged pages through the same off-main-thread local importer."""
        # Downloads initiated by the 0.11 Online dialog carry title identity
        # and become independent chapters. Older embedders without that
        # metadata retain the validated Add/Replace/Cancel contract.
        mode = "chapter" if downloaded.separate_chapter and downloaded.title is not None else "add"
        if mode != "chapter" and self.image_list.count():
            dialog = QMessageBox(prompt_parent or self)
            dialog.setWindowTitle("Importar capítulo baixado")
            dialog.setIcon(QMessageBox.Icon.Question)
            dialog.setText("Já existem imagens de origem neste projeto.")
            dialog.setInformativeText("Escolha como incorporar o capítulo baixado. Cancelar é a opção segura padrão.")
            replace_button = dialog.addButton("Substituir imagens", QMessageBox.ButtonRole.DestructiveRole)
            add_button = dialog.addButton("Adicionar ao projeto", QMessageBox.ButtonRole.AcceptRole)
            dialog.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
            dialog.exec()
            if dialog.clickedButton() is replace_button:
                mode = "replace"
            elif dialog.clickedButton() is not add_button:
                if completion:
                    completion(False)
                return False
        if self._thread is not None:
            if completion:
                completion(False)
            return False
        self._online_import_completion = completion
        self.statusBar().showMessage("Incorporando páginas baixadas sem bloquear a janela…")
        self._run_in_worker(
            lambda report, cancellation: self._load_online_page_items(downloaded, mode, report, cancellation),
            self._finish_online_page_import,
        )
        return True

    @staticmethod
    def _load_online_page_items(
        downloaded: DownloadedChapter,
        mode: str,
        report: ProgressCallback,
        cancellation: CancellationToken,
    ) -> tuple[DownloadedChapter, str, list[ImageItem], list[str]]:
        items: list[ImageItem] = []
        errors: list[str] = []
        pages = downloaded.ordered_pages
        total = len(pages)
        for index, page in enumerate(pages, start=1):
            cancellation.raise_if_cancelled()
            loaded, page_errors = load_image_items([page])
            items.extend(loaded)
            errors.extend(page_errors)
            report(round(index * 100 / max(1, total)), f"Incorporando página {index} de {total}…")
        cancellation.raise_if_cancelled()
        return downloaded, mode, items, errors

    def _finish_online_page_import(self, result: object) -> None:
        downloaded, mode, items, errors = result  # type: ignore[misc]
        if errors or not items:
            QMessageBox.warning(self, "Capítulo não importado", "As páginas preparadas não puderam ser abertas pelo importador atual.\n" + "\n".join(errors))
            self._pending_online_import_result = False
            return
        if mode == "chapter":
            title = downloaded.title
            assert title is not None
            remote = downloaded.chapter
            document = ChapterDocument(
                chapter_id=stable_online_chapter_id(title.source_id, title.title_id, remote.chapter_id),
                name=remote.name or remote.number or "Capítulo online",
                number=remote.number,
                work_title=title.title,
                origin=ChapterOrigin.ONLINE,
                source_id=title.source_id,
                package_name=downloaded.package_name,
                manga_id=title.title_id,
                remote_chapter_id=remote.chapter_id,
                source_order=remote.source_order,
                scanlator=remote.scanlator,
                items=list(items),
                output_subdirectory=remote.name or (f"Capítulo {remote.number}" if remote.number else "Capítulo"),
            )
            self._append_chapters([document], activate_last=False)
            self._pending_chapter_activation = document.chapter_id
        elif mode == "replace":
            self.image_list.clear()
        if mode != "chapter":
            self._add_items(items)
            self._invalidate_plan()
            document = self._active_document()
            if document is None:
                title = downloaded.title
                remote = downloaded.chapter
                document = ChapterDocument(
                    chapter_id=(
                        stable_online_chapter_id(title.source_id, title.title_id, remote.chapter_id)
                        if title is not None else stable_local_chapter_id(downloaded.source_directory, self._items())
                    ),
                    name=remote.name or remote.number or "Capítulo online",
                    number=remote.number,
                    work_title=title.title if title else "",
                    origin=ChapterOrigin.ONLINE if title else ChapterOrigin.LOCAL,
                    source_id=title.source_id if title else "",
                    package_name=downloaded.package_name,
                    manga_id=title.title_id if title else "",
                    remote_chapter_id=remote.chapter_id,
                    source_order=remote.source_order,
                    scanlator=remote.scanlator,
                    items=self._items(),
                    output_subdirectory=remote.name or (f"Capítulo {remote.number}" if remote.number else "Capítulo"),
                )
                self._chapters.append(document)
                self._active_chapter_id = document.chapter_id
            else:
                document.items = self._items()
                document.plan = None
                document.state = ChapterState.IMPORTED
                if mode == "replace" and downloaded.title is not None:
                    document.name = downloaded.chapter.name or downloaded.chapter.number or document.name
                    document.number = downloaded.chapter.number
                    document.work_title = downloaded.title.title
                    document.origin = ChapterOrigin.ONLINE
                    document.source_id = downloaded.title.source_id
                    document.package_name = downloaded.package_name
                    document.manga_id = downloaded.title.title_id
                    document.remote_chapter_id = downloaded.chapter.chapter_id
                    document.source_order = downloaded.chapter.source_order
                    document.scanlator = downloaded.chapter.scanlator
            self._refresh_chapter_list()
        self._set_workflow_stage(WorkflowStage.PREPARE)
        self.statusBar().showMessage(f"{len(items)} página(s) importada(s) de {downloaded.chapter.name or 'capítulo online'}.")
        self._pending_online_import_result = True
        logger.info("Importação online incorporada; estado terminal pendente: %s", self._background_operation_state())

    def _finish_online_import(self, imported: bool) -> None:
        completion = self._online_import_completion
        self._online_import_completion = None
        if completion:
            completion(imported)

    def _finish_import(self, result: object) -> None:
        items, errors = result  # type: ignore[misc]
        self._add_items(items)
        self._invalidate_plan()
        source_directory = items[0].path.parent if items else None
        if items:
            document = self._active_document()
            if document is None:
                document = ChapterDocument(
                    chapter_id=stable_local_chapter_id(source_directory or items[0].path.parent, self._items()),
                    name=(source_directory or items[0].path.parent).name,
                    origin=ChapterOrigin.LOCAL,
                    items=self._items(),
                    output_subdirectory=(source_directory or items[0].path.parent).name,
                )
                self._chapters.append(document)
                self._active_chapter_id = document.chapter_id
            else:
                document.items = self._items()
                document.plan = None
                document.state = ChapterState.IMPORTED
            self._refresh_chapter_list()
        if source_directory is not None:
            self.output_directory.setText(str(source_directory))
        if errors:
            QMessageBox.warning(self, "Alguns arquivos foram ignorados", "\n".join(errors))
        self._set_workflow_stage(WorkflowStage.PREPARE)
        suffix = f" · saída: {source_directory}" if source_directory is not None else ""
        self.statusBar().showMessage(f"{len(items)} imagem(ns) importada(s){suffix}.")

    def _remove_selected(self) -> None:
        row = self.image_list.currentRow()
        if row >= 0:
            self.image_list.takeItem(row)
            self._invalidate_plan()
            self._update_workspace_state()

    def _clear_images(self) -> None:
        self.image_list.clear()
        self._invalidate_plan()
        self._update_workspace_state()

    def _invalidate_plan(self, *_args: object) -> None:
        self._chapter = None
        self._history = None
        self._has_unexported_results = False
        self._watermark_placements.clear()
        self._watermark_diagnostics.clear()
        self._watermark_suggestion_cache.clear()
        self._watermark_placement_signature = None
        self._watermark_history.clear()
        self._watermark_history_index = 0
        self.segment_list.clear()
        self.cut_combo.clear()
        self.output_preview.clear_preview()
        self.comparison_output.clear_preview()
        self.original_view.set_chapter(None)
        self.comparison_original.set_chapter(None)
        self._review_mode = False
        self.review_summary_label.setText("Analise o capítulo para ver o resumo de revisão.")
        self._set_review_badges()
        self._refresh_outputs()
        self._update_edit_buttons()
        if self.image_list.count():
            self.statusBar().showMessage("A origem mudou; analise o capítulo novamente.")
        self._update_workspace_state()
        self._set_project_dirty("As fontes ou sua ordem mudaram.", "sources")
        self._capture_active_chapter()

    def _analyze(self, target_chapter_id: str | None = None) -> None:
        document = self._chapter_by_id(target_chapter_id or self._active_chapter_id)
        items = list(document.items) if document is not None else []
        if document is None or not items:
            QMessageBox.information(self, "Sem imagens", "Importe imagens antes de analisar.")
            return
        old_chapter = document.plan
        preserved_watermarks = {index: placement for index, placement in document.placements.items() if placement.manual}
        preserve_human_decisions = old_chapter is not None and (
            self._invalidation.level < InvalidationLevel.GEOMETRY
            if document.chapter_id == self._active_chapter_id else not document.stale_reasons
        )
        self._analysis_context = {
            "chapter_id": document.chapter_id,
            "preserved_cuts": list(old_chapter.cuts) if old_chapter else [],
            "preserved_watermarks": preserved_watermarks,
            "preserve_human_decisions": preserve_human_decisions,
        }
        self._save_configuration(show_message=False)
        target_width = self._target_width()
        assessment = assess_resize([item.width for item in items], target_width or 0)
        if assessment is not None and assessment.extreme and not self._confirm_extreme_resize(assessment.reason):
            self._analysis_context = None
            return
        maximum_height = self.maximum_height_spin.value()
        window_percent = self.window_spin.value()
        strict = self.strict_limit_check.isChecked()
        upscale = self.upscale_check.isChecked()
        resize_filter_name = resize_quality_filter(self.resize_quality_combo.currentText())
        analyzer = self._semantic_analyzer
        scope = "all" if self.settings.effective_scope() is SemanticScope.ALL else "cuts"
        prefetch = self.settings.effective_prefetch()

        def build(report: ProgressCallback, cancellation: CancellationToken) -> ChapterPlan:
            analyzer.metrics.reset()
            metrics = PipelineMetrics(self.settings.profile.value, len(items))
            sampler = WorkingSetSampler(analyzer.process_ids)
            sampler.start()
            try:
                with metrics.stage("layout_and_edges"):
                    layout_timings: dict[str, float] = {}
                    chapter = build_chapter_plan(
                        items, target_width, upscale, lambda p, m: report(round(p * .875), m), cancellation,
                        resize_filter_name=resize_filter_name,
                        timings=layout_timings,
                    )
                    metrics.stage_seconds.update(layout_timings)
                with metrics.stage("provisional_cuts"):
                    plan_chapter_cuts(chapter, maximum_height, window_percent, strict, progress=lambda p, m: report(35 + round(p * .15), m), cancellation=cancellation)
                indices = semantic_layout_indices(chapter, maximum_height, window_percent, scope, prefetch)
                metrics.selected_sources = len(indices)
                if indices:
                    with metrics.stage("semantic_total"):
                        analyze_chapter_semantics(chapter, analyzer, indices, lambda p, m: report(50 + round(p * .35), m), cancellation)
                with metrics.stage("protection_map"):
                    chapter.protection_regions = ProtectionMap(chapter.width, semantic_regions=chapter.semantic_regions, inherited_risks=chapter.inherited_risks).hard_regions()
                with metrics.stage("final_cuts"):
                    plan_chapter_cuts(chapter, maximum_height, window_percent, strict, progress=lambda p, m: report(85 + round(p * .15), m), cancellation=cancellation)
                with metrics.stage("finalization"):
                    metrics.finish(chapter.cuts, analyzer.metrics, sampler)
                chapter.performance_metrics = metrics.as_dict()
                return chapter
            finally:
                sampler.close()

        self._run_in_worker(build, self._finish_analysis)

    def _confirm_extreme_resize(self, details: str) -> bool:
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Redimensionamento extremo")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setText(details)
        dialog.setInformativeText("Essa configuração reduzirá drasticamente texto, linhas e detalhes. Continue apenas se essa transformação for intencional.")
        continue_button = dialog.addButton("Continuar mesmo assim", QMessageBox.ButtonRole.DestructiveRole)
        correct_button = dialog.addButton("Corrigir largura", QMessageBox.ButtonRole.ActionRole)
        dialog.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        dialog.exec()
        if dialog.clickedButton() is correct_button:
            self.width_spin.setFocus(); self.width_spin.selectAll()
        return dialog.clickedButton() is continue_button

    def _finish_analysis(self, result: object) -> None:
        new_chapter = result  # type: ignore[assignment]
        context = self._analysis_context or {}
        self._analysis_context = None
        chapter_id = str(context.get("chapter_id", self._active_chapter_id))
        document = self._chapter_by_id(chapter_id)
        if document is None:
            return
        preserved_cuts = context.get("preserved_cuts", [])
        preserved_watermarks = context.get("preserved_watermarks", {})
        preserve_human_decisions = bool(context.get("preserve_human_decisions", False))
        new_chapter.cuts, _preserved = preserve_human_cuts(
            preserved_cuts, new_chapter.cuts, new_chapter.total_height,
            preserve_human_decisions,
        )
        restored_watermarks: dict[int, WatermarkPlacement] = {}
        for index, placement in preserved_watermarks.items():
            if index < new_chapter.segment_count:
                segment = new_chapter.segments()[index]
                restored_watermarks[index] = replace(
                    placement,
                    x=max(0, min(max(0, new_chapter.width - placement.width), placement.x)),
                    y=max(0, min(max(0, segment.height - placement.height), placement.y)),
                )
        document.plan = new_chapter
        document.placements = restored_watermarks
        document.analyzed_fingerprints = {item.path: quick_fingerprint(item.path) for item in document.items if item.path.is_file()}
        review = summarize_review(new_chapter.cuts).pending
        document.error = ""
        document.stale_reasons.clear()
        document.state = ChapterState.NEEDS_REVIEW if review else ChapterState.READY
        document.queue_position = None
        self._set_project_dirty("A análise do capítulo foi atualizada.", "watermark_style")
        self._has_unexported_results = True
        performance = new_chapter.performance_metrics
        analyzed = int(performance.get("selected_sources", len(new_chapter.semantic_analyzed_layouts))) if performance else len(new_chapter.semantic_analyzed_layouts)
        semantic_runs = int(performance.get("semantic", {}).get("analyzed_sources", analyzed)) if performance else analyzed  # type: ignore[union-attr]
        total = float(performance.get("stage_seconds", {}).get("total", 0.0)) if performance else 0.0  # type: ignore[union-attr]
        cache_hits = int(performance.get("semantic", {}).get("cache_hits", 0)) if performance else 0  # type: ignore[union-attr]
        cache_misses = int(performance.get("semantic", {}).get("cache_misses", 0)) if performance else 0  # type: ignore[union-attr]
        ctd_runs = int(performance.get("semantic", {}).get("ctd_inferences", 0)) if performance else 0  # type: ignore[union-attr]
        balloon_runs = int(performance.get("semantic", {}).get("balloon_inferences", 0)) if performance else 0  # type: ignore[union-attr]
        statuses = performance.get("cut_statuses", {}) if performance else {}
        safe_cuts = int(statuses.get("SAFE", 0)) + int(statuses.get("SAFE_SHIFTED", 0))
        uncertain_cuts = int(statuses.get("UNCERTAIN", 0))
        high_cuts = int(statuses.get("HIGH_RISK", 0))
        self.statusBar().showMessage(
            f"Análise pronta: {document.display_name} em {total:.1f}s · {new_chapter.segment_count} saídas · "
            f"{semantic_runs} análise(s) semântica(s) em {analyzed}/{len(new_chapter.layouts)} fontes · "
            f"cache {cache_hits} hit(s)/{cache_misses} miss(es), CTD {ctd_runs}, balões {balloon_runs} · "
            f"{safe_cuts} seguros, {uncertain_cuts} incertos, {high_cuts} altos ({review} para revisar)."
            + (
                f" Largura solicitada {new_chapter.requested_target_width}px limitada a "
                f"{new_chapter.effective_target_width}px porque upscale está desativado."
                if new_chapter.requested_target_width and new_chapter.effective_target_width != new_chapter.requested_target_width
                else ""
            )
        )
        logger.info(
            "Resumo de análise: total=%.3fs fontes=%d/%d cache_hits=%d cache_misses=%d ctd=%d baloes=%d seguros=%d incertos=%d altos=%d",
            total, analyzed, len(new_chapter.layouts), cache_hits, cache_misses, ctd_runs, balloon_runs,
            safe_cuts, uncertain_cuts, high_cuts,
        )
        if chapter_id == self._active_chapter_id:
            self._chapter = new_chapter
            self._watermark_placements = dict(restored_watermarks)
            self._watermark_diagnostics = {index: PlacementDiagnostics(value) for index, value in restored_watermarks.items()}
            self._analyzed_source_fingerprints = dict(document.analyzed_fingerprints)
            self._invalidation.clear()
            self._history = CutEditHistory(new_chapter)
            self.original_view.set_chapter(new_chapter)
            self.comparison_original.set_chapter(new_chapter)
            self.original_view.set_zoom_percent(self.settings.default_zoom)
            self.comparison_original.set_zoom_percent(self.settings.default_zoom)
            self._apply_layer_visibility()
            self._refresh_outputs(preferred_segment=0)
            if review:
                self._set_workflow_stage(WorkflowStage.REVIEW)
        self._refresh_chapter_list()
        if self._analysis_queue.current == chapter_id:
            self._checkpoint_analysis_queue_document(document)
            self._analysis_queue.finish_current()
            self._analysis_queue_advance_pending = True

    def _refresh_outputs(
        self, *_args: object, preferred_segment: int | None = None,
        load_preview: bool = True,
    ) -> None:
        selected_item = self.segment_list.currentItem()
        selected = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item else None
        self.segment_list.blockSignals(True)
        self.segment_list.clear()
        self.cut_combo.blockSignals(True)
        self.cut_combo.clear()
        selected_watermark_outputs = {
            item.data(Qt.ItemDataRole.UserRole) for item in self.watermark_output_list.selectedItems()
        }
        if selected_watermark_outputs:
            self._watermark_selected_outputs = {int(index) for index in selected_watermark_outputs}
        self.watermark_output_list.blockSignals(True)
        self.watermark_output_list.clear()
        if self._chapter:
            maximum_output = max(1, self._chapter.segment_count)
            for control in (self.watermark_range_start_spin, self.watermark_range_end_spin):
                control.setMaximum(maximum_output)
                control.setValue(min(control.value(), maximum_output))
            labels = {
                CutStatus.SAFE: "● Seguro", CutStatus.SAFE_SHIFTED: "● Seguro (deslocado)",
                CutStatus.UNCERTAIN: "◆ Revisar", CutStatus.REVIEWED_ACCEPTED: "✓ Aceito",
                CutStatus.HIGH_RISK: "▲ Risco alto", CutStatus.MANUAL: "✎ Manual", CutStatus.ERROR: "! Erro",
                CutStatus.NEEDS_REVIEW_NO_SAFE_LINE: "◆ Revisar — sem linha segura",
                CutStatus.NEEDS_REVIEW_LOW_CONFIDENCE: "◆ Revisar — baixa confiança",
            }
            selected_filter = ReviewFilter(self.review_filter_combo.currentText())
            summary = summarize_review(self._chapter.cuts)
            self.workflow_panel.set_review_pending(summary.pending)
            accepted_high = (
                f" · {summary.reviewed_accepted_high} aceito(s) com risco confirmado"
                if summary.reviewed_accepted_high else ""
            )
            self._set_review_badges(
                safe=summary.safe,
                review=summary.uncertain,
                accepted=summary.reviewed_accepted,
                manual=summary.manual,
                risk=summary.high_risk,
            )
            self.review_summary_label.setText(
                f"{len(self._chapter.cuts)} corte(s) planejado(s){accepted_high}. "
                "Selecione uma saída para ver a recomendação."
            )
            for segment in self._chapter.segments():
                cut = segment.ending_cut
                if cut is None and selected_filter is not ReviewFilter.ALL:
                    continue
                if cut is not None and not matches_filter(cut, selected_filter):
                    continue
                state = (
                    "Final" if cut is None else
                    "✓ Aceito com risco alto" if cut.status is CutStatus.REVIEWED_ACCEPTED and cut.review_level == "high"
                    else labels[cut.status]
                )
                cut_text = "sem corte" if cut is None else f"corte y={cut.suggested_y:,}"
                alerts = []
                if segment.has_inherited_risk:
                    alerts.append("borda/emenda")
                if cut and cut.manual_max_override:
                    alerts.append("override de altura")
                alert_text = " · ⚠ " + ", ".join(alerts) if alerts else ""
                item = QListWidgetItem(f"Saída {segment.index + 1:03d}  |  {segment.height:,} px\n{state} · {cut_text}{alert_text}")
                item.setData(Qt.ItemDataRole.UserRole, segment.index)
                item.setToolTip(self._segment_tooltip(segment))
                self.segment_list.addItem(item)
            for index, cut in enumerate(self._chapter.cuts):
                state = "✓ Aceito com risco alto" if cut.status is CutStatus.REVIEWED_ACCEPTED and cut.review_level == "high" else labels[cut.status]
                self.cut_combo.addItem(f"Corte {index + 1:03d} · y={cut.suggested_y:,} · {state}", index)
            for segment in self._chapter.segments():
                item = QListWidgetItem(f"Saída {segment.index + 1:03d}")
                item.setData(Qt.ItemDataRole.UserRole, segment.index)
                self.watermark_output_list.addItem(item)
                if segment.index in self._watermark_selected_outputs:
                    item.setSelected(True)
        else:
            self.workflow_panel.set_review_pending(0)
            self.review_summary_label.setText("Analise o capítulo para ver o resumo de revisão.")
            self._set_review_badges()
        self.watermark_output_list.blockSignals(False)
        self.cut_combo.blockSignals(False)
        self.segment_list.blockSignals(False)
        target = preferred_segment if preferred_segment is not None else (int(selected) if selected is not None else None)
        target_row = next(
            (
                row for row in range(self.segment_list.count())
                if int(self.segment_list.item(row).data(Qt.ItemDataRole.UserRole)) == target
            ),
            None,
        ) if target is not None else None
        if target_row is not None:
            self._select_segment_index(int(target), load_preview=load_preview)
        elif self.segment_list.count() and preferred_segment is not None:
            # A selected output may have disappeared under a different
            # filter after a deliberate analysis/open refresh. Select the
            # visible first item rather than leaving a stale editor/preview.
            # Ordinary list refreshes keep no selection lazy, avoiding an
            # unnecessary preview-render worker just for a data refresh.
            if load_preview:
                self.segment_list.setCurrentRow(0)
            else:
                self.segment_list.blockSignals(True)
                self.segment_list.setCurrentRow(0)
                self.segment_list.blockSignals(False)
        else:
            self.cut_combo.setCurrentIndex(-1)
            self.cut_safety_label.setText("Selecione uma saída com corte.")
            self.cut_diagnostic_label.setText("Selecione um corte.")
        self._update_edit_buttons()

    def _set_review_badges(
        self, *, safe: int = 0, review: int = 0, accepted: int = 0,
        manual: int = 0, risk: int = 0,
    ) -> None:
        if not hasattr(self, "review_badges"):
            return
        values = {
            "safe": ("✓", safe, "Seguro"),
            "review": ("?", review, "Revisar"),
            "accepted": ("✓", accepted, "Aceito"),
            "manual": ("✎", manual, "Manual"),
            "risk": ("!", risk, "Risco alto"),
        }
        for key, (symbol, count, title) in values.items():
            self.review_badges[key].setText(f"{symbol} {count} {title}")

    @staticmethod
    def _segment_tooltip(segment: OutputSegment) -> str:
        text = f"Intervalo global: [{segment.start_y:,}, {segment.end_y:,})\nAltura: {segment.height:,} px"
        if segment.ending_cut:
            text += f"\n{segment.ending_cut.reason}"
        if segment.has_inherited_risk:
            text += f"\n{segment.inherited_risk_summary}"
        return text

    def _select_segment(self, row: int) -> None:
        if not self._chapter or row < 0:
            return
        item = self.segment_list.item(row)
        segment_index = int(item.data(Qt.ItemDataRole.UserRole))
        if segment_index < len(self._chapter.cuts):
            self.review_cut_section.set_expanded(True)
            self.cut_combo.blockSignals(True)
            self.cut_combo.setCurrentIndex(segment_index)
            self.cut_combo.blockSignals(False)
            self._show_cut(segment_index)
        else:
            self.cut_combo.setCurrentIndex(-1)
            self.cut_safety_label.setText("A última saída termina no fim do capítulo; não há corte associado.")
            self.cut_diagnostic_label.setText("A última saída termina no fim do capítulo.")
        self._update_edit_buttons()
        self._load_segment_preview(segment_index)

    def _select_cut_from_combo(self, combo_index: int) -> None:
        if not self._chapter or combo_index < 0:
            return
        cut_index = int(self.cut_combo.itemData(combo_index))
        self._select_segment_index(cut_index)
        self._show_cut(cut_index)

    def _select_segment_index(self, segment_index: int, load_preview: bool = True) -> bool:
        for row in range(self.segment_list.count()):
            item = self.segment_list.item(row)
            if int(item.data(Qt.ItemDataRole.UserRole)) == segment_index:
                if load_preview:
                    self.segment_list.setCurrentRow(row)
                else:
                    self.segment_list.blockSignals(True)
                    self.segment_list.setCurrentRow(row)
                    self.segment_list.blockSignals(False)
                return True
        return False

    def _show_cut(self, index: int) -> None:
        assert self._chapter is not None
        cut = self._chapter.cuts[index]
        self.manual_y_spin.setValue(cut.suggested_y)
        self.cut_diagnostic_label.setText(self._diagnostic_text(cut))
        self.original_view.center_global_y(cut.suggested_y)
        self.comparison_original.center_global_y(cut.suggested_y)
        state = {
            CutStatus.SAFE: "● Seguro", CutStatus.SAFE_SHIFTED: "● Seguro deslocado",
            CutStatus.UNCERTAIN: "◆ Precisa de revisão", CutStatus.REVIEWED_ACCEPTED: "✓ Aceito",
            CutStatus.MANUAL: "✎ Ajuste manual", CutStatus.HIGH_RISK: "▲ Risco alto",
            CutStatus.NEEDS_REVIEW_NO_SAFE_LINE: "◆ Sem corte seguro",
            CutStatus.NEEDS_REVIEW_LOW_CONFIDENCE: "◆ Baixa confiança",
            CutStatus.ERROR: "! Erro",
        }.get(cut.status, "◆ Revisar")
        text_count = sum(region.kind == "text" for region in cut.semantic_regions)
        balloon_count = sum(region.kind == "balloon" for region in cut.semantic_regions)
        evidence = []
        if text_count:
            evidence.append(f"{text_count} texto(s) próximo(s)")
        if balloon_count:
            evidence.append(f"{balloon_count} balão(ões) próximo(s)")
        if not evidence:
            evidence.append("sem texto ou balão confirmado junto à linha")
        recommendation = (
            "Ação recomendada: ajuste ou confirme conscientemente."
            if cut.status in {CutStatus.UNCERTAIN, CutStatus.HIGH_RISK, CutStatus.NEEDS_REVIEW_NO_SAFE_LINE, CutStatus.NEEDS_REVIEW_LOW_CONFIDENCE}
            else "Ação recomendada: continue a revisão ou arraste a linha se desejar corrigir."
        )
        self.cut_safety_label.setText(
            f"<b>{state}</b> · y={cut.suggested_y:,} · deslocamento {cut.displacement:+,} px<br>"
            f"{', '.join(evidence)}.<br>{recommendation}"
        )
        self._update_edit_buttons()

    def _load_segment_preview(self, index: int) -> None:
        if not self._chapter:
            return
        if self._thread is not None:
            self._pending_preview_segment = index
            self.output_preview.clear_preview()
            self.comparison_output.clear_preview()
            return
        chapter = self._chapter
        segments = chapter.segments()
        if not 0 <= index < len(segments):
            return
        segment = segments[index]
        context = min(1200, max(256, self.maximum_height_spin.value() // 4))
        render_start = segment.start_y
        render_end = min(chapter.total_height, segment.end_y + (context if segment.ending_cut else 0))
        watermark = self._watermark_settings()
        if not self._resolve_missing_watermark(watermark):
            return
        watermark = self._watermark_settings()
        if watermark_applies(watermark, index):
            resolved = resolved_watermark_placement((chapter.width, segment.height), watermark, index)
            if resolved is None:
                if watermark.position == "intelligent":
                    self.watermark_diagnostic_label.setText("Sem posição inteligente segura para esta saída; a prévia não desenhará a marca nem a exportação a aceitará.")
                else:
                    self.watermark_diagnostic_label.setText("A marca d'água visível não cabe nesta saída; reduza a escala ou escolha uma saída maior.")
                    self.statusBar().showMessage("Marca d'água não aplicada: conteúdo visível maior que a saída.")
                    return

        def render(report: ProgressCallback, cancellation: CancellationToken):
            report(0, f"Carregando saída {index + 1}")
            image = chapter.render_region(render_start, render_end, cancellation, report)
            # The output part uses exactly the same renderer as export. Context
            # after the cut remains unmarked because it is not in this file.
            output = image.crop((0, 0, image.width, segment.height))
            marked = apply_watermark(output, watermark, index)
            image.paste(marked, (0, 0))
            output.close()
            marked.close()
            # Resolve again from the shared geometry so legacy placements with
            # no visible insets cannot give preview a raster-sized hitbox.
            placement = resolved_watermark_placement((chapter.width, segment.height), watermark, index)
            return index, segment, render_start, render_end, image, placement, watermark

        self._run_in_worker(render, self._finish_segment_preview)

    def _finish_segment_preview(self, result: object) -> None:
        index, segment, render_start, render_end, image, current_watermark, watermark = result  # type: ignore[misc]
        assert self._chapter is not None
        cut = segment.ending_cut
        cuts = [cut] if cut else []
        cut_indices = [index] if cut else []
        semantic = [region for region in self._chapter.semantic_regions if region.y1 < render_end and region.y2 > render_start]
        inherited = [risk for risk in self._chapter.inherited_risks if risk.y1 < render_end and risk.y2 > render_start]
        protected = [region for region in self._chapter.protection_regions if region.y1 < render_end and region.y2 > render_start]
        previous = 0 if index == 0 else self._chapter.cuts[index - 1].suggested_y
        following = self._chapter.total_height if index >= len(self._chapter.cuts) - 1 else self._chapter.cuts[index + 1].suggested_y
        args = dict(
            cuts=cuts, segment_start_y=render_start, semantic_regions=semantic,
            inherited_risks=inherited, protection_regions=protected, cut_indices=cut_indices,
            editable_cut_index=index if cut else None, edit_min_y=previous + 32,
            edit_max_y=following - 32, maximum_height_y=previous + self.maximum_height_spin.value() if cut and self.strict_limit_check.isChecked() else None,
            unanalyzed_ranges=[
                (layout.start_y, layout.end_y)
                for layout_index, layout in enumerate(self._chapter.layouts)
                if layout_index not in self._chapter.semantic_analyzed_layouts
            ],
            watermark_placement=current_watermark,
            show_watermark_analysis=self.watermark_show_analysis_check.isChecked(),
            editable_watermark_index=index if watermark_applies(watermark, index) else None,
            watermark_output_height=segment.height,
            watermark_snap_enabled=watermark.snap_enabled,
            watermark_snap_tolerance=watermark.snap_tolerance,
        )
        self.output_preview.set_composition(image, **args)
        self.comparison_output.set_composition(image, **args)
        self.output_preview.set_zoom_percent(self.settings.default_zoom)
        self.comparison_output.set_zoom_percent(self.settings.default_zoom)
        self._apply_layer_visibility()
        if isinstance(current_watermark, WatermarkPlacement) and current_watermark.manual:
            self._watermark_placements[index] = current_watermark
            self._watermark_diagnostics[index] = PlacementDiagnostics(current_watermark)
        if self._preview_navigation_anchor == "bottom":
            self.output_preview.scroll_to_bottom()
            self.comparison_output.scroll_to_bottom()
        elif cut and self._preview_navigation_anchor != "top":
            self.output_preview.center_global_y(cut.suggested_y)
            self.comparison_output.center_global_y(cut.suggested_y)
        self._preview_navigation_anchor = "cut"
        self.statusBar().showMessage(f"Saída {index + 1} carregada; o trecho após o corte é contexto e não será exportado nesta saída.")

    def _navigate_output(self, delta: int) -> None:
        if not self._chapter or not self.segment_list.count():
            return
        current = max(0, self.segment_list.currentRow())
        target = max(0, min(self.segment_list.count() - 1, current + delta))
        if target != current:
            self._preview_navigation_anchor = "top" if delta > 0 else "bottom"
            self.segment_list.setCurrentRow(target)

    def _start_review_mode(self) -> None:
        self._set_workflow_stage(WorkflowStage.REVIEW)
        if not self._chapter:
            return
        self._review_mode = True
        self.review_filter_combo.setCurrentText(ReviewFilter.NEEDS_ATTENTION.value)
        indices = [index for index, cut in enumerate(self._chapter.cuts) if matches_filter(cut, ReviewFilter.NEEDS_ATTENTION)]
        if not indices:
            self.statusBar().showMessage("Não há cortes pendentes de revisão.")
            return
        self._go_to_review_index(indices[0])

    def _navigate_review(self, direction: int) -> None:
        if not self._review_mode or not self._chapter:
            return
        current = self._selected_cut_index()
        target = adjacent_review_index(self._chapter.cuts, -1 if current is None else current, direction)
        if target is None:
            self.statusBar().showMessage("Fim da fila de revisão." if direction > 0 else "Início da fila de revisão.")
            return
        self._go_to_review_index(target)

    def _approve_current_and_next(self) -> None:
        if not self._review_mode or not self._chapter:
            return
        current = self._selected_cut_index()
        if current is None:
            return
        if self._chapter.cuts[current].status in {CutStatus.UNCERTAIN, CutStatus.HIGH_RISK}:
            self._accept_selected_cut(force_advance=True)
            return
        self._navigate_review(1)

    def _go_to_high_risk(self) -> None:
        if not self._chapter:
            return
        self._review_mode = True
        self.review_filter_combo.setCurrentText(ReviewFilter.HIGH_RISK.value)
        current = self._selected_cut_index()
        target = adjacent_review_index(self._chapter.cuts, -1 if current is None else current, 1, high_risk_only=True)
        if target is None:
            self.statusBar().showMessage("Não há cortes de risco alto.")
            return
        self._go_to_review_index(target)

    def _go_to_review_index(self, index: int) -> None:
        if not self._select_segment_index(index):
            self.review_filter_combo.setCurrentText(ReviewFilter.NEEDS_ATTENTION.value)
            self._refresh_outputs()
            self._select_segment_index(index)
        self.view_tabs.setCurrentIndex(2)
        self.statusBar().showMessage(
            f"Revisando corte {index + 1}. Enter aceita · Alt+←/→ navega · Esc encerra."
        )

    def _accept_current_review(self) -> None:
        if not self._review_mode:
            return
        self._accept_selected_cut()

    def _accept_selected_cut(self, _checked: bool = False, force_advance: bool = False) -> bool:
        if not self._chapter or not self._history:
            return False
        index = self._selected_cut_index()
        if index is None or self._chapter.cuts[index].status not in {CutStatus.UNCERTAIN, CutStatus.HIGH_RISK}:
            self.statusBar().showMessage("O corte atual não possui uma sugestão automática pendente para aceitar.")
            return False
        high_risk = self._chapter.cuts[index].status is CutStatus.HIGH_RISK
        if high_risk and not self._confirm_high_risk_acceptance(index):
            return False
        next_index = adjacent_review_index(self._chapter.cuts, index, 1)
        try:
            self._history.accept(index, accept_high_risk=high_risk)
        except ValueError as error:
            QMessageBox.warning(self, "Não foi possível aceitar", str(error))
            return False
        self._after_cut_edit(index)
        if self._review_mode and (force_advance or self.settings.auto_advance_review) and next_index is not None:
            self._go_to_review_index(next_index)
        else:
            suffix = " com risco alto confirmado" if high_risk else ""
            self.statusBar().showMessage(f"Corte {index + 1} aceito sem alterar a posição automática{suffix}.")
        return True

    def _confirm_high_risk_acceptance(self, index: int) -> bool:
        answer = QMessageBox.question(
            self,
            "Confirmar risco alto",
            f"O corte {index + 1} atravessa proteção rígida ou uma emenda perigosa detectada.\n\n"
            "Aceitar mantém a posição automática, registra sua decisão no diagnóstico e exigirá "
            "nova confirmação na exportação. Deseja continuar?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _edit_current_review(self) -> None:
        if self._selected_cut_index() is None:
            return
        self._review_mode = True
        self.view_tabs.setCurrentIndex(1)
        self.manual_y_spin.setFocus()
        self.manual_y_spin.selectAll()

    def _exit_review_mode(self) -> None:
        if not self._review_mode:
            return
        self._review_mode = False
        self.review_filter_combo.setCurrentText(ReviewFilter.ALL.value)
        self.statusBar().showMessage("Modo de revisão encerrado.")

    def _navigate_to_source(self, row: int) -> None:
        if self._chapter and row >= 0:
            self.view_tabs.setCurrentIndex(0)
            self.original_view.scroll_to_layout(row)

    def _sync_source_selection(self, row: int) -> None:
        if 0 <= row < self.image_list.count() and self.image_list.currentRow() != row:
            self.image_list.blockSignals(True)
            self.image_list.setCurrentRow(row)
            self.image_list.blockSignals(False)

    def _request_manual_cut(self, index: int, y: int) -> None:
        self._ensure_semantics_then_commit(index, y)

    def _apply_manual_spin(self) -> None:
        index = self._selected_cut_index()
        if index is not None:
            self._ensure_semantics_then_commit(index, self.manual_y_spin.value())

    def _ensure_semantics_then_commit(self, index: int, y: int) -> None:
        if not self._chapter:
            return
        layout_index = self._chapter.layout_at(y)
        if layout_index in self._chapter.semantic_analyzed_layouts:
            self._commit_manual_cut(index, y, allow_override=False)
            return
        chapter = self._chapter
        analyzer = self._semantic_analyzer

        def analyze(report: ProgressCallback, cancellation: CancellationToken):
            analyze_chapter_semantics(chapter, analyzer, [layout_index], report, cancellation)
            return index, y

        self.statusBar().showMessage("Analisando sob demanda a fonte alcançada pelo corte manual…")
        self._run_in_worker(analyze, self._finish_on_demand_cut_analysis)

    def _finish_on_demand_cut_analysis(self, result: object) -> None:
        index, y = result  # type: ignore[misc]
        assert self._chapter is not None
        self.original_view.set_chapter(self._chapter)
        self.comparison_original.set_chapter(self._chapter)
        self._apply_layer_visibility()
        self._commit_manual_cut(index, y, allow_override=False)

    def _commit_manual_cut(self, index: int, y: int, allow_override: bool) -> bool:
        if not self._chapter or not self._history:
            return False
        try:
            self._history.move(index, y, maximum_height=self.maximum_height_spin.value() if self.strict_limit_check.isChecked() else None, allow_height_override=allow_override)
        except MaximumHeightOverrideRequired as error:
            if self.settings.manual_override_policy == "Bloquear":
                QMessageBox.warning(self, "Altura máxima", f"{error}\nA política atual bloqueia overrides.")
                return False
            answer = QMessageBox.question(self, "Confirmar override de altura", f"{error}\n\nAplicar esta decisão manual explicitamente?")
            if answer != QMessageBox.StandardButton.Yes:
                return False
            return self._commit_manual_cut(index, y, allow_override=True)
        except ValueError as error:
            QMessageBox.warning(self, "Posição inválida", str(error))
            return False
        self._after_cut_edit(index)
        return True

    def _after_cut_edit(self, index: int) -> None:
        assert self._chapter is not None
        self._has_unexported_results = True
        self._set_project_dirty(f"O corte {index + 1} foi revisado ou editado.", "watermark_style")
        self._refresh_outputs()
        self._select_segment_index(index, load_preview=False)
        self._show_cut(index)
        self.original_view.set_chapter(self._chapter)
        self.comparison_original.set_chapter(self._chapter)
        self._apply_layer_visibility()
        self._load_segment_preview(index)
        self.statusBar().showMessage(f"Corte {index + 1} atualizado; apenas as saídas {index + 1} e {index + 2} mudaram.")

    def _undo_cut(self) -> None:
        if self._history and (index := self._history.undo()) is not None:
            self._after_cut_edit(index)

    def _redo_cut(self) -> None:
        if self._history and (index := self._history.redo()) is not None:
            self._after_cut_edit(index)

    def _restore_cut(self) -> None:
        index = self._selected_cut_index()
        if self._history and index is not None:
            self._history.restore(index)
            self._after_cut_edit(index)

    def _selected_cut_index(self) -> int | None:
        if not self._chapter:
            return None
        item = self.segment_list.currentItem()
        if item is None:
            return None
        index = int(item.data(Qt.ItemDataRole.UserRole))
        return index if 0 <= index < len(self._chapter.cuts) else None

    def _preview_cut_safety(self, _index: int, y: int, safety: str) -> None:
        labels = {"safe": "Posição livre", "risk": "Atenção: evidência de risco", "hard_protection": "Proteção rígida atravessada", "not_analyzed": "A fonte será analisada antes de aplicar"}
        colors = {"safe": "#38d27a", "risk": "#e6b422", "hard_protection": "#ff4d5a", "not_analyzed": "#58a6ff"}
        self.cut_safety_label.setText(f"<span style='color:{colors[safety]}'><b>{labels[safety]}</b></span> · y global={y:,}")
        self.manual_y_spin.setValue(y)

    def _update_edit_buttons(self) -> None:
        has_cut = self._selected_cut_index() is not None if hasattr(self, "segment_list") else False
        has_sources = bool(hasattr(self, "image_list") and self.image_list.count())
        has_chapter = self._chapter is not None
        active_document = self._active_document()
        active_is_analyzing = bool(active_document is not None and active_document.state is ChapterState.ANALYZING)
        can_review_active = has_chapter and not active_is_analyzing
        if hasattr(self, "analyze_button"):
            self.analyze_button.setEnabled(has_sources and self._thread is None and not active_is_analyzing)
        if hasattr(self, "flow_actions"):
            self.flow_actions["Analisar"].setEnabled(has_sources and self._thread is None and not active_is_analyzing)
            self.flow_actions["Revisar"].setEnabled(can_review_active)
            self.flow_actions["Exportar"].setEnabled(can_review_active and self._thread is None)
        for name in ("estimate_button", "export_button", "diagnostics_button"):
            if hasattr(self, name):
                getattr(self, name).setEnabled(can_review_active and self._thread is None)
        if hasattr(self, "apply_manual_button"):
            self.cut_editor_controls.setVisible(has_cut)
            self.apply_manual_button.setEnabled(has_cut and can_review_active)
            self.restore_button.setEnabled(has_cut and can_review_active)
            self.undo_button.setEnabled(bool(can_review_active and self._history and self._history.can_undo))
            self.redo_button.setEnabled(bool(can_review_active and self._history and self._history.can_redo))
        if hasattr(self, "accept_review_button"):
            index = self._selected_cut_index()
            pending = summarize_review(self._chapter.cuts).pending if self._chapter else 0
            self.review_filter_combo.setEnabled(can_review_active)
            self.cut_combo.setEnabled(can_review_active and bool(self._chapter.cuts))
            self.start_review_button.setEnabled(bool(pending and can_review_active))
            self.high_risk_button.setEnabled(bool(can_review_active and self._chapter and any(cut.status is CutStatus.HIGH_RISK for cut in self._chapter.cuts)))
            can_accept = bool(
                can_review_active and self._chapter and index is not None
                and self._chapter.cuts[index].status in {CutStatus.UNCERTAIN, CutStatus.HIGH_RISK}
            )
            self.accept_review_button.setEnabled(can_accept)
            if can_accept:
                status = self._chapter.cuts[index].status  # type: ignore[index]
                if status is CutStatus.HIGH_RISK:
                    self.accept_review_button.setText("Confirmar risco alto")
                    self.accept_review_button.setToolTip(
                        "Exige confirmação explícita. A decisão fica registrada e a exportação pedirá nova confirmação."
                    )
                else:
                    self.accept_review_button.setText("Aceitar sugestão")
                    self.accept_review_button.setToolTip(
                        "Aceita esta sugestão automática sem alterar a posição do corte."
                    )
            elif not self._chapter or index is None:
                self.accept_review_button.setText("Aceitar sugestão")
                self.accept_review_button.setToolTip("Selecione um corte incerto para aceitar a sugestão.")
            else:
                status = self._chapter.cuts[index].status
                self.accept_review_button.setText("Aceitar sugestão")
                messages = {
                    CutStatus.MANUAL: (
                        "Este corte já foi movido manualmente. Use “Restaurar automático” "
                        "se quiser voltar à sugestão original."
                    ),
                    CutStatus.REVIEWED_ACCEPTED: "Esta sugestão automática já foi aceita.",
                    CutStatus.SAFE: "Este corte já foi considerado seguro automaticamente.",
                    CutStatus.SAFE_SHIFTED: "Este corte já foi considerado seguro automaticamente.",
                }
                self.accept_review_button.setToolTip(messages.get(status, "Este corte não pode ser aceito como sugestão."))

        if hasattr(self, "previous_review_button"):
            current = self._selected_cut_index()
            has_navigation = bool(self._review_mode and self._chapter)
            previous = (
                adjacent_review_index(self._chapter.cuts, current, -1)
                if has_navigation and current is not None else None
            )
            following = (
                adjacent_review_index(self._chapter.cuts, current, 1)
                if has_navigation and current is not None else None
            )
            self.previous_review_button.setEnabled(previous is not None)
            self.next_review_button.setEnabled(following is not None)
            self.previous_review_button.setToolTip(
                "Vai para a pendência de revisão anterior."
                if previous is not None else "Não há pendência anterior na fila de revisão."
            )
            self.next_review_button.setToolTip(
                (
                    "Marca a pendência atual como aceita e avança. Risco alto ainda exige confirmação."
                    if current is not None and self._chapter.cuts[current].status in {CutStatus.UNCERTAIN, CutStatus.HIGH_RISK}
                    else "Vai para a próxima pendência de revisão."
                )
                if following is not None else "Não há próxima pendência na fila de revisão."
            )
        self._update_chapter_action_menus()

    def _diagnostic_text(self, cut: CutCandidate) -> str:
        score = "—" if cut.score is None else f"{cut.score:.4f}"
        risk = "—" if cut.risk is None else f"{cut.risk:.4f}"
        automatic = cut.automatic_y if cut.automatic_y is not None else cut.ideal_y
        state = {
            CutStatus.SAFE: "Seguro", CutStatus.SAFE_SHIFTED: "Seguro",
            CutStatus.UNCERTAIN: "Revisar", CutStatus.REVIEWED_ACCEPTED: "Aceito",
            CutStatus.MANUAL: "Manual", CutStatus.HIGH_RISK: "Risco alto",
            CutStatus.ERROR: "Erro",
        }.get(cut.status, "Revisar")
        if cut.status is CutStatus.REVIEWED_ACCEPTED and cut.review_level == "high":
            state = "Aceito com risco alto"
        review_reasons = "; ".join(cut.review_reasons) or "—"
        return (
            f"Ideal: y={cut.ideal_y:,} · Automático: y={automatic:,} · Atual: y={cut.suggested_y:,}\n"
            f"Deslocamento atual: {cut.displacement:+,} px · Estado: {state} · Score: {score} · Risco: {risk}\n"
            f"Nível de revisão: {cut.review_level} · Evidências: {review_reasons}\n"
            f"Semântica: {cut.semantic_status} · Texto: {sum(r.kind == 'text' for r in cut.semantic_regions)} · Balões: {sum(r.kind == 'balloon' for r in cut.semantic_regions)}\n"
            f"Override de altura: {'sim' if cut.manual_max_override else 'não'}\n"
            f"Diagnóstico automático original: {cut.automatic_reason}\nDiagnóstico atual: {cut.reason}"
        )

    def _active_views(self):
        index = self.view_tabs.currentIndex()
        if index == 0:
            return [self.original_view]
        if index == 1:
            return [self.output_preview]
        return [self.comparison_original, self.comparison_output]

    def _zoom_in(self) -> None:
        for view in self._active_views():
            view.zoom_in()

    def _zoom_out(self) -> None:
        for view in self._active_views():
            view.zoom_out()

    def _reset_zoom(self) -> None:
        for view in self._active_views():
            view.reset_zoom()
        self.zoom_label.setText("100%")

    def _set_layer_visible(self, layer: str, visible: bool) -> None:
        for view in (self.original_view, self.output_preview, self.comparison_original, self.comparison_output):
            view.set_layer_visible(layer, visible)

    def _apply_layer_visibility(self) -> None:
        for layer, checkbox in self.layer_checks.items():
            self._set_layer_visible(layer, checkbox.isChecked())

    def _update_processing_controls(self, *_args: object) -> None:
        profile = ProcessingProfile(self.profile_combo.currentText())
        descriptions = {
            ProcessingProfile.ECONOMY: (
                "Menos uso de CPU e análise mais localizada."
            ),
            ProcessingProfile.BALANCED: (
                "Recomendado para a maioria dos capítulos."
            ),
            ProcessingProfile.PRECISE: (
                "Análise mais ampla, com maior custo de CPU e memória."
            ),
        }
        self.profile_help.setText(descriptions[profile])
        if hasattr(self, "config_profile_help"):
            self.config_profile_help.setText(
                descriptions[profile] + " Este modo também será usado em Preparar e analisar."
            )
        if hasattr(self, "resolution_combo"):
            manual = self.resolution_combo.currentText() == ResolutionMode.MANUAL.value
            self.ctd_size_spin.setEnabled(manual)
            self.balloon_size_spin.setEnabled(manual)

    def _update_width_controls(self, *_args: object) -> None:
        """Keep resize geometry explicit without changing its persisted model."""
        custom = self.define_width_radio.isChecked()
        self.width_value_widget.setVisible(custom)
        self.width_spin.setEnabled(custom)
        self.upscale_check.setEnabled(custom)
        self.upscale_check.setVisible(custom)

    def _target_width(self) -> int | None:
        return self.width_spin.value() if self.define_width_radio.isChecked() else None

    def _set_target_width(self, value: int | None) -> None:
        if value is None or value <= 0:
            self.keep_original_width_radio.setChecked(True)
        else:
            self.width_spin.setValue(max(self.width_spin.minimum(), min(self.width_spin.maximum(), value)))
            self.define_width_radio.setChecked(True)
        self._update_width_controls()

    def _detector_device(self) -> str:
        """Return the supported runtime device, never a legacy free-text value."""
        return str(self.device_combo.currentData() or "cpu")

    def _set_detector_device(self, _value: str) -> None:
        # CPU-only until a runtime with verified GPU support is deliberately
        # shipped. Legacy `cuda:0` settings/projects safely fall back here.
        self.device_combo.setCurrentIndex(0)

    def _update_cut_window_help(self, *_args: object) -> None:
        distance = round(self.maximum_height_spin.value() * self.window_spin.value() / 100)
        self.window_help_label.setText(
            f"Busca aproximada: ±{distance:,} px ao redor do ponto ideal."
        )

    def _selected_watermark_output_indexes(self) -> tuple[int, ...]:
        values = tuple(sorted(int(item.data(Qt.ItemDataRole.UserRole)) for item in self.watermark_output_list.selectedItems()))
        if values:
            self._watermark_selected_outputs = set(values)
        return values or tuple(sorted(self._watermark_selected_outputs))

    def _update_watermark_mode_controls(self, *_args: object) -> None:
        """Keep the production panel compact and make mode/region unambiguous."""
        intelligent = self.watermark_mode_combo.currentText() == "Inteligente"
        custom = self.watermark_mode_combo.currentText() == "Personalizado"
        self.watermark_position_combo.setEnabled(not intelligent and not custom)
        self.watermark_region_combo.setEnabled(intelligent)
        self.watermark_allow_outside_region_check.setEnabled(intelligent)
        self.watermark_consistent_check.setEnabled(intelligent)
        self.recalculate_watermark_button.setEnabled(intelligent)
        self.watermark_x_spin.setEnabled(custom)
        self.watermark_y_spin.setEnabled(custom)
        if hasattr(self, "watermark_form"):
            self._update_watermark_visibility()

    def _update_watermark_target_controls(self, *_args: object) -> None:
        """Expose scheduling without making it alter selected-output semantics."""
        mode = self.watermark_apply_combo.currentIndex()
        self.watermark_output_list.setEnabled(mode == 1)
        for control in (self.watermark_range_start_spin, self.watermark_range_end_spin, self.watermark_range_interval_spin):
            control.setEnabled(mode == 2)
        if hasattr(self, "watermark_form"):
            self._update_watermark_visibility()

    def _set_watermark_field_visible(self, field: object, visible: bool) -> None:
        label = self.watermark_form.labelForField(field)  # type: ignore[arg-type]
        if label is not None:
            label.setVisible(visible)
        if isinstance(field, QWidget):
            field.setVisible(visible)
            return
        for index in range(field.count()):  # type: ignore[union-attr]
            item = field.itemAt(index)  # type: ignore[union-attr]
            if item.widget() is not None:
                item.widget().setVisible(visible)

    def _set_format_field_visible(self, field: QWidget, visible: bool) -> None:
        label = self.format_form.labelForField(field)
        if label is not None:
            label.setVisible(visible)
        field.setVisible(visible)

    def _update_format_controls(self, *_args: object) -> None:
        """Keep codec-specific controls out of the form until they are relevant."""
        export_format = self.format_combo.currentText()
        lossy = export_format in {"JPG", "WEBP"}
        for field in (self.quality_preset_combo, self.quality_spin):
            self._set_format_field_visible(field, lossy)
        self._set_format_field_visible(self.webp_lossless_check, export_format == "WEBP")
        for field in (self.compression_spin, self.png_optimize_check):
            self._set_format_field_visible(field, export_format == "PNG")

    def _update_watermark_visibility(self, *_args: object) -> None:
        """Show only the controls relevant to the selected watermark workflow."""
        text_mode = self.watermark_kind_combo.currentText() == "Texto"
        outline = text_mode and self.watermark_outline_check.isChecked()
        for field in (
            self.watermark_text_edit, self.watermark_text_color_row,
            self.watermark_font_row, self.watermark_text_size_spin, self.watermark_outline_check,
        ):
            self._set_watermark_field_visible(field, text_mode)
        for field in (self.watermark_outline_color_row, self.watermark_outline_width_spin):
            self._set_watermark_field_visible(field, outline)
        for field in (self.watermark_image_row, self.watermark_scale_spin, self.watermark_trim_check):
            self._set_watermark_field_visible(field, not text_mode)

        mode = self.watermark_mode_combo.currentText()
        fixed, custom, intelligent = mode == "Fixo", mode == "Personalizado", mode == "Inteligente"
        self._set_watermark_field_visible(self.watermark_position_combo, fixed)
        self._set_watermark_field_visible(self.watermark_custom_row, custom)
        for field in (
            self.watermark_region_combo, self.watermark_allow_outside_region_check,
            self.watermark_intelligent_margin_spin, self.watermark_consistent_check,
            self.watermark_show_analysis_check, self.recalculate_watermark_button,
        ):
            self._set_watermark_field_visible(field, intelligent)

        target = self.watermark_apply_combo.currentIndex()
        self._set_watermark_field_visible(self.watermark_output_list, target == 1)
        self._set_watermark_field_visible(self.watermark_schedule_row, target == 2)
        self._set_watermark_field_visible(self.watermark_spacing_spin, self.watermark_repeat_check.isChecked())

    def _replace_legacy_fixed_position(self, *_args: object) -> None:
        if not self._loading_project:
            self._legacy_fixed_position = None

    def _replace_legacy_intelligent_region(self, *_args: object) -> None:
        if not self._loading_project:
            self._legacy_intelligent_region = None
            self.watermark_region_combo.setToolTip("")

    def _watermark_settings(self) -> WatermarkSettings:
        positions = {
            "Superior esquerda": "top_left", "Superior direita": "top_right",
            "Inferior esquerda": "bottom_left", "Inferior direita": "bottom_right",
        }
        mode = self.watermark_mode_combo.currentText()
        position = "intelligent" if mode == "Inteligente" else "custom" if mode == "Personalizado" else (self._legacy_fixed_position or positions[self.watermark_position_combo.currentText()])
        regions = {
            "Superior esquerda": "top_left", "Superior direita": "top_right",
            "Inferior esquerda": "bottom_left", "Inferior direita": "bottom_right",
            "Livre": "free",
        }
        return WatermarkSettings(
            enabled=self.watermark_enabled_group.isChecked(),
            kind="image" if self.watermark_kind_combo.currentText() == "Imagem" else "text",
            text=self.watermark_text_edit.text(), font_path=self.watermark_font_edit.text().strip(),
            text_size=self.watermark_text_size_spin.value(), text_color=self.watermark_text_color_edit.text().strip() or "#FFFFFF",
            outline_enabled=self.watermark_outline_check.isChecked(), outline_color=self.watermark_outline_color_edit.text().strip() or "#000000",
            outline_width=self.watermark_outline_width_spin.value(), image_path=self.watermark_image_edit.text().strip(),
            image_scale_percent=self.watermark_scale_spin.value(), trim_transparent=self.watermark_trim_check.isChecked(), opacity=self.watermark_opacity_spin.value(),
            rotation=self.watermark_rotation_spin.value(),
            position=position, margin=self.watermark_margin_spin.value(),
            custom_x_percent=self.watermark_x_spin.value(), custom_y_percent=self.watermark_y_spin.value(),
            repeat=self.watermark_repeat_check.isChecked(), repeat_spacing=self.watermark_spacing_spin.value(),
            apply_to=("all", "selected", "range")[self.watermark_apply_combo.currentIndex()],
            selected_outputs=self._selected_watermark_output_indexes(),
            range_start=self.watermark_range_start_spin.value(),
            range_end=self.watermark_range_end_spin.value(),
            range_interval=self.watermark_range_interval_spin.value(),
            intelligent_safety_margin=self.watermark_intelligent_margin_spin.value(),
            intelligent_consistent=self.watermark_consistent_check.isChecked(),
            intelligent_region=self._legacy_intelligent_region or regions[self.watermark_region_combo.currentText()],
            intelligent_allow_outside_region=self.watermark_allow_outside_region_check.isChecked(),
            snap_enabled=self.watermark_snap_check.isChecked(), snap_tolerance=self.watermark_snap_tolerance_spin.value(),
            placements=tuple(self._watermark_placements.values()),
        )

    def _export_settings(self) -> ExportSettings:
        return ExportSettings(
            self.format_combo.currentText(), self.quality_spin.value(), self.compression_spin.value(),
            self.name_pattern_edit.text().strip() or "lobistitch_{index:03d}",
            "error" if self.existing_combo.currentText() == "Falhar" else "increment",
            self.webp_lossless_check.isChecked(), self.png_optimize_check.isChecked(), self._watermark_settings(),
        )

    def _apply_production_preset(self, preset: str) -> None:
        if not hasattr(self, "format_combo") or preset == "Personalizado":
            return
        values = PRODUCTION_PRESETS.get(preset)
        if values is None:
            return
        self._applying_preset = True
        try:
            self.format_combo.setCurrentText(str(values["format"]))
            self.quality_spin.setValue(int(values["quality"]))
            self.webp_lossless_check.setChecked(bool(values["webp_lossless"]))
            self.compression_spin.setValue(int(values["compression"]))
            self.config_resize_quality_combo.setCurrentText(str(values["resize_quality"]))
            self.resize_quality_combo.setCurrentText(str(values["resize_quality"]))
            self.config_resize_filter_combo.setCurrentText(str(values["resize_filter"]))
        finally:
            self._applying_preset = False

    def _apply_quality_preset(self, preset: str) -> None:
        quality = {"Baixa (70)": 70, "Média (82)": 82, "Alta (92)": 92, "Máxima (98)": 98}.get(preset)
        if quality is not None:
            self.quality_spin.setValue(quality)

    def _select_watermark_font(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Selecionar fonte", self.watermark_font_edit.text(), "Fontes (*.ttf *.otf)")
        if path:
            self.watermark_font_edit.setText(path)

    def _select_watermark_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Selecionar imagem de marca d'água", self.watermark_image_edit.text(), "Imagens (*.png *.jpg *.jpeg *.webp)")
        if path:
            self.watermark_image_edit.setText(path)

    def _choose_watermark_color(self, edit: QLineEdit, title: str) -> None:
        color = QColor(edit.text().strip() or "#FFFFFF")
        chosen = QColorDialog.getColor(color, self, title)
        if chosen.isValid():
            edit.setText(chosen.name(QColor.NameFormat.HexRgb).upper())

    def _watermark_target_indexes(self, settings: WatermarkSettings) -> list[int]:
        if not self._chapter:
            return []
        return [index for index in range(self._chapter.segment_count) if watermark_applies(settings, index)]

    def _resolve_missing_watermark(self, settings: WatermarkSettings) -> bool:
        """Recover a moved logo before preview/export, without losing its style."""
        try:
            validate_watermark_settings(settings)
            return True
        except (WatermarkImageUnavailableError, WatermarkImageContentError) as error:
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Imagem da marca d'água indisponível")
            dialog.setIcon(QMessageBox.Icon.Warning)
            dialog.setText("A imagem configurada para a marca d'água não está disponível ou não possui conteúdo visível.")
            dialog.setInformativeText(f"{error}\n\nVocê pode localizar outra imagem, desativar temporariamente a marca d'água ou cancelar esta operação.")
            locate = dialog.addButton("Localizar imagem", QMessageBox.ButtonRole.ActionRole)
            disable = dialog.addButton("Desativar watermark", QMessageBox.ButtonRole.DestructiveRole)
            cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
            dialog.exec()
            if dialog.clickedButton() is locate:
                path, _ = QFileDialog.getOpenFileName(self, "Localizar imagem da marca d'água", self.watermark_image_edit.text(), "Imagens (*.png *.jpg *.jpeg *.webp)")
                if path:
                    self.watermark_image_edit.setText(path)
                    return True
                return False
            if dialog.clickedButton() is disable:
                # The path/style stay intact so the user may enable it again.
                self.watermark_enabled_group.setChecked(False)
                self.statusBar().showMessage("Marca d'água desativada para esta operação; a configuração foi preservada.")
                return True
            return False

    def _watermark_cache_key(self, chapter: ChapterPlan, index: int, settings: WatermarkSettings) -> tuple[object, ...]:
        segment = chapter.segments()[index]
        relevant = tuple(
            (region.x1, region.y1, region.x2, region.y2, region.kind, round(region.confidence or 0, 3))
            for region in chapter.protection_regions if region.y1 < segment.end_y and region.y2 > segment.start_y
        )
        return (
            index, segment.start_y, segment.end_y, chapter.width, settings.kind, settings.text,
            settings.text_size, settings.text_color, settings.outline_enabled, settings.outline_color,
            settings.outline_width, settings.image_path, settings.image_scale_percent, settings.rotation,
            settings.trim_transparent, settings.margin, settings.repeat, settings.repeat_spacing, settings.intelligent_safety_margin,
            settings.intelligent_region, settings.intelligent_allow_outside_region, settings.intelligent_consistent,
            tuple(sorted(chapter.semantic_analyzed_layouts)), relevant,
        )

    def _apply_manual_watermark_position(self) -> None:
        if not self._chapter or self.segment_list.currentRow() < 0:
            QMessageBox.information(self, "Saída", "Selecione uma saída antes de fixar a posição da marca d'água.")
            return
        index = self.segment_list.currentRow()
        settings = self._watermark_settings()
        segment = self._chapter.segments()[index]
        geometry = watermark_geometry(settings)
        try:
            width, height = geometry.raster_size
            visible_width, visible_height = geometry.visible_size
            x = round((self._chapter.width - visible_width) * self.watermark_x_spin.value() / 100) - geometry.visible_bounds[0]
            y = round((segment.height - visible_height) * self.watermark_y_spin.value() / 100) - geometry.visible_bounds[1]
        finally:
            geometry.close()
        self._set_manual_watermark_placement(index, x, y, width, height)

    def _set_manual_watermark_placement(self, index: int, x: int, y: int, width: int, height: int) -> None:
        if self._chapter and 0 <= index < self._chapter.segment_count:
            clamped = clamp_watermark_origin((self._chapter.width, self._chapter.segments()[index].height), self._watermark_settings(), x, y)
            if clamped is None:
                self.watermark_diagnostic_label.setText("A marca d'água visível não cabe nesta saída; reduza a escala ou escolha outra saída.")
                return
            x, y = clamped
        previous = None
        if self._chapter:
            previous = resolved_watermark_placement((self._chapter.width, self._chapter.segments()[index].height), self._watermark_settings(), index)
        if previous is None:
            previous = self._watermark_placements.get(index)
        if previous is None:
            previous = WatermarkPlacement(index, x, y, width, height)
        placement = replace(
            previous, x=x, y=y, width=width, height=height, status="Manual",
            reason="Posição confirmada manualmente pelo usuário; não será reposicionada automaticamente.", manual=True,
            automatic_x=previous.automatic_x if previous.automatic_x is not None else previous.x,
            automatic_y=previous.automatic_y if previous.automatic_y is not None else previous.y,
            automatic_status=previous.automatic_status or previous.status,
            automatic_reason=previous.automatic_reason or previous.reason,
        )
        self._record_watermark_edit(index, previous if index in self._watermark_placements else None, placement)
        self._watermark_placements[index] = placement
        self._watermark_diagnostics[index] = PlacementDiagnostics(placement)
        self.watermark_mode_combo.setCurrentText("Inteligente")
        self.watermark_diagnostic_label.setText(f"Saída {index + 1:03d}: Manual — posição preservada até nova alteração explícita.")
        self._load_segment_preview(index)

    def _move_watermark_from_preview(self, index: int, x: int, y: int) -> None:
        if not self._chapter:
            return
        settings = self._watermark_settings()
        geometry = watermark_geometry(settings)
        try:
            width, height = geometry.raster_size
        finally:
            geometry.close()
        self._set_manual_watermark_placement(index, x, y, width, height)

    def _preview_watermark_safety(self, index: int, _x: int, _y: int, safety: str) -> None:
        labels = {"safe": "verde: área livre", "risk": "amarelo: área de risco", "hard_protection": "vermelho: proteção rígida", "not_analyzed": "azul: ainda não analisada"}
        self.watermark_diagnostic_label.setText(f"Saída {index + 1:03d}: ajuste manual — {labels[safety]}. A decisão manual permanece sob seu controle.")

    def _record_watermark_edit(self, index: int, before: WatermarkPlacement | None, after: WatermarkPlacement | None) -> None:
        self._watermark_history = self._watermark_history[:self._watermark_history_index]
        self._watermark_history.append((index, before, after))
        self._watermark_history_index = len(self._watermark_history)
        self._set_project_dirty(f"A posição manual da marca na saída {index + 1} mudou.", "watermark_position")

    def _apply_watermark_history_entry(self, entry: tuple[int, WatermarkPlacement | None, WatermarkPlacement | None], forward: bool) -> None:
        index, before, after = entry
        placement = after if forward else before
        if placement is None:
            self._watermark_placements.pop(index, None)
            self._watermark_diagnostics.pop(index, None)
        else:
            self._watermark_placements[index] = placement
            self._watermark_diagnostics[index] = PlacementDiagnostics(placement)
        if self.segment_list.currentRow() == index:
            self._load_segment_preview(index)

    def _undo_watermark_edit(self) -> None:
        if not self._watermark_history_index:
            return
        self._watermark_history_index -= 1
        self._apply_watermark_history_entry(self._watermark_history[self._watermark_history_index], False)

    def _redo_watermark_edit(self) -> None:
        if self._watermark_history_index >= len(self._watermark_history):
            return
        self._apply_watermark_history_entry(self._watermark_history[self._watermark_history_index], True)
        self._watermark_history_index += 1

    def _restore_intelligent_watermark(self) -> None:
        if not self._chapter or self.segment_list.currentRow() < 0:
            return
        index = self.segment_list.currentRow()
        previous = self._watermark_placements.get(index)
        if previous is None or previous.automatic_x is None or previous.automatic_y is None:
            self._recalculate_intelligent_watermark()
            return
        restored = replace(previous, x=previous.automatic_x, y=previous.automatic_y, status=previous.automatic_status or "Revisar", reason=previous.automatic_reason or "Sugestão inteligente restaurada.", manual=False)
        self._record_watermark_edit(index, previous, restored)
        self._watermark_placements[index] = restored
        self._watermark_diagnostics[index] = PlacementDiagnostics(restored)
        self.watermark_diagnostic_label.setText(f"Saída {index + 1:03d}: sugestão inteligente restaurada sem nova inferência.")
        self._load_segment_preview(index)

    def _recalculate_fallback_for_export(
        self, chapter: ChapterPlan, directory: str, settings: ExportSettings, indexes: list[int], close_after_export: bool,
    ) -> None:
        """Try fallback only for this export request, never changing global UI state."""
        watermark = settings.watermark
        assert watermark is not None
        fallback = replace(watermark, intelligent_allow_outside_region=True)

        def calculate(report: ProgressCallback, cancellation: CancellationToken) -> dict[int, PlacementDiagnostics]:
            diagnostics: dict[int, PlacementDiagnostics] = {}
            total = max(1, len(indexes))
            for position, index in enumerate(indexes, start=1):
                cancellation.raise_if_cancelled()
                segment = chapter.segments()[index]
                image = chapter.render_segment(index, cancellation)
                try:
                    diagnostics[index] = suggest_placement(
                        image, fallback, index, segment.start_y, chapter.layouts,
                        chapter.semantic_analyzed_layouts, chapter.protection_regions,
                    )
                finally:
                    image.close()
                report(round(position * 100 / total), f"Recalculando fallback da marca d'água {position} de {total}")
            return diagnostics

        def finished(result: object) -> None:
            diagnostics = result  # type: ignore[assignment]
            placements = {placement.output_index: placement for placement in watermark.placements}
            placements.update({index: diagnostic.placement for index, diagnostic in diagnostics.items()})
            resolved_watermark = replace(fallback, placements=tuple(placements.values()))
            unresolved = self._unrenderable_intelligent_watermark_outputs(chapter, resolved_watermark)
            if unresolved:
                QMessageBox.warning(
                    self, "Fallback sem posição segura",
                    self._watermark_export_issue_text(unresolved, resolved_watermark)
                    + "\n\nMesmo com fallback, nenhuma posição segura foi encontrada. A exportação foi cancelada.",
                )
                return
            self.statusBar().showMessage("Fallback temporário calculado somente para esta exportação; proteção semântica preservada.")
            self._start_export(chapter, directory, replace(settings, watermark=resolved_watermark), close_after_export)

        self.watermark_diagnostic_label.setText("Recalculando fallback seguro somente para esta exportação…")
        self._run_in_worker(calculate, finished)

    def _recalculate_intelligent_watermark(self) -> None:
        if not self._chapter:
            QMessageBox.information(self, "Sem análise", "Analise o capítulo antes de calcular a marca d'água inteligente.")
            return
        if self._thread is not None:
            self.statusBar().showMessage("Aguarde a operação atual antes de recalcular a marca d'água.")
            return
        self.watermark_mode_combo.setCurrentText("Inteligente")
        chapter = self._chapter
        settings = self._watermark_settings()
        targets = self._watermark_target_indexes(settings)
        if not targets:
            QMessageBox.information(self, "Saídas", "Selecione ao menos uma saída para a marca d'água.")
            return

        def calculate(report: ProgressCallback, cancellation: CancellationToken):
            diagnostics: dict[int, PlacementDiagnostics] = {}
            requested_layouts: set[int] = set()
            total = max(1, len(targets))
            for position, index in enumerate(targets, start=1):
                cancellation.raise_if_cancelled()
                existing = self._watermark_placements.get(index)
                if existing is not None and existing.manual:
                    diagnostics[index] = PlacementDiagnostics(existing)
                    report(round(position * 35 / total), f"Marca d'água {position} de {total} (manual)")
                    continue
                key = self._watermark_cache_key(chapter, index, settings)
                cached = self._watermark_suggestion_cache.get(key)
                if cached is not None:
                    diagnostics[index] = cached
                    report(round(position * 35 / total), f"Marca d'água {position} de {total} (cache)")
                    continue
                segment = chapter.segments()[index]
                image = chapter.render_segment(index, cancellation)
                try:
                    diagnostic = suggest_placement(
                        image, settings, index, segment.start_y, chapter.layouts,
                        chapter.semantic_analyzed_layouts, chapter.protection_regions,
                    )
                finally:
                    image.close()
                diagnostics[index] = diagnostic
                requested_layouts.update(diagnostic.required_layouts)
                report(round(position * 35 / total), f"Avaliando área {position} de {total}")
            if requested_layouts:
                report(40, f"Análise semântica sob demanda: {len(requested_layouts)} fonte(s)")
                analyze_chapter_semantics(
                    chapter, self._semantic_analyzer, sorted(requested_layouts),
                    lambda value, message: report(40 + round(value * .45), message), cancellation,
                )
                diagnostics.clear()
                for position, index in enumerate(targets, start=1):
                    cancellation.raise_if_cancelled()
                    existing = self._watermark_placements.get(index)
                    if existing is not None and existing.manual:
                        diagnostics[index] = PlacementDiagnostics(existing)
                        continue
                    segment = chapter.segments()[index]
                    image = chapter.render_segment(index, cancellation)
                    try:
                        diagnostics[index] = suggest_placement(
                            image, settings, index, segment.start_y, chapter.layouts,
                            chapter.semantic_analyzed_layouts, chapter.protection_regions,
                        )
                    finally:
                        image.close()
                    report(85 + round(position * 15 / total), f"Reavaliando área {position} de {total}")
            if settings.intelligent_consistent:
                sizes = {index: (chapter.width, chapter.segments()[index].height) for index in targets}
                automatic = [item for item in diagnostics.values() if not item.placement.manual]
                resolved = consistent_placements(automatic, sizes)
                diagnostics.update({item.placement.output_index: item for item in resolved})
            for index, diagnostic in diagnostics.items():
                self._watermark_suggestion_cache[self._watermark_cache_key(chapter, index, settings)] = diagnostic
            return diagnostics

        self.watermark_diagnostic_label.setText("Calculando posição inteligente…")
        self._run_in_worker(calculate, self._finish_intelligent_watermark)

    def _finish_intelligent_watermark(self, result: object) -> None:
        diagnostics = result  # type: ignore[assignment]
        self._watermark_diagnostics.update(diagnostics)
        self._watermark_placements.update({index: diagnostic.placement for index, diagnostic in diagnostics.items()})
        self._set_project_dirty("As posições inteligentes da marca d'água foram atualizadas.", "watermark_position")
        settings = self._watermark_settings()
        self._watermark_placement_signature = (
            settings.kind, settings.text, settings.font_path, settings.text_size, settings.text_color,
            settings.outline_enabled, settings.outline_color, settings.outline_width, settings.image_path,
            settings.image_scale_percent, settings.trim_transparent, settings.rotation, settings.margin, settings.repeat,
            settings.repeat_spacing, settings.intelligent_safety_margin, settings.intelligent_consistent,
            settings.intelligent_region, settings.intelligent_allow_outside_region,
        )
        messages = [
            f"Saída {index + 1:03d}: {diagnostic.placement.status} — {diagnostic.placement.reason}"
            for index, diagnostic in sorted(diagnostics.items())
        ]
        self.watermark_diagnostic_label.setText("\n".join(messages))
        self._apply_layer_visibility()
        if self.segment_list.currentRow() >= 0:
            self._load_segment_preview(self.segment_list.currentRow())
        self.statusBar().showMessage("Posicionamento inteligente concluído usando ProtectionMap e cobertura semântica disponível.")

    def _refresh_production_preview(self, *_args: object) -> None:
        """Refresh only the selected rendered output; never touches semantic workers."""
        if hasattr(self, "watermark_mode_combo") and self.watermark_mode_combo.currentText() == "Inteligente":
            settings = self._watermark_settings()
            signature = (
                settings.kind, settings.text, settings.font_path, settings.text_size, settings.text_color,
                settings.outline_enabled, settings.outline_color, settings.outline_width, settings.image_path,
                settings.image_scale_percent, settings.trim_transparent, settings.rotation, settings.margin, settings.repeat,
                settings.repeat_spacing, settings.intelligent_safety_margin, settings.intelligent_consistent,
                settings.intelligent_region, settings.intelligent_allow_outside_region,
            )
            if self._watermark_placement_signature is not None and signature != self._watermark_placement_signature:
                retained: dict[int, WatermarkPlacement] = {}
                if self._chapter:
                    geometry = watermark_geometry(settings)
                    width, height = geometry.raster_size
                    for index, placement in self._watermark_placements.items():
                        if not placement.manual or not 0 <= index < self._chapter.segment_count:
                            continue
                        segment_height = self._chapter.segments()[index].height
                        origin = clamp_watermark_origin((self._chapter.width, segment_height), settings, placement.x, placement.y)
                        # Never silently discard a manual project decision.
                        # A later preview/export reports that an oversized mark
                        # cannot fit; the original coordinates remain editable.
                        if origin is None:
                            origin = (placement.x, placement.y)
                        retained[index] = replace(
                            placement, width=width, height=height, x=origin[0], y=origin[1],
                            visible_left=geometry.visible_bounds[0], visible_top=geometry.visible_bounds[1],
                            visible_right=geometry.visible_bounds[2], visible_bottom=geometry.visible_bounds[3],
                        )
                    geometry.close()
                self._watermark_placements = retained
                self._watermark_diagnostics = {index: PlacementDiagnostics(placement) for index, placement in retained.items()}
                self.watermark_diagnostic_label.setText("A aparência ou a margem mudou; recalcule sugestões automáticas. Ajustes manuais foram preservados.")
            self._watermark_placement_signature = signature
        if self._chapter and self._thread is None and self.segment_list.currentRow() >= 0:
            self._load_segment_preview(self.segment_list.currentRow())

    def _save_configuration(self, _checked: bool = False, show_message: bool = True) -> None:
        if show_message and self._thread is not None:
            self.statusBar().showMessage("Aguarde ou cancele a operação atual antes de trocar o runtime.")
            return
        previous_analyzer_configuration = self._current_analyzer_configuration()
        self.settings.profile = ProcessingProfile(self.profile_combo.currentText())
        self.settings.use_cache = self.cache_check.isChecked()
        self.settings.max_threads = self.threads_spin.value()
        self.settings.semantic_scope = SemanticScope(self.scope_combo.currentText())
        self.settings.prefetch_layouts = self.prefetch_spin.value()
        self.settings.resolution_mode = ResolutionMode(self.resolution_combo.currentText())
        self.settings.ctd_input_size = self.ctd_size_spin.value()
        self.settings.balloon_input_size = self.balloon_size_spin.value()
        self.settings.detector_device = self._detector_device()
        self.settings.default_height = self.config_height_spin.value()
        self.settings.search_window_percent = self.config_window_spin.value()
        self.settings.strict_height = self.config_strict_check.isChecked()
        self.settings.safety_margin = self.margin_spin.value()
        self.settings.manual_override_policy = self.override_combo.currentText()
        self.settings.default_zoom = self.default_zoom_spin.value()
        self.settings.initial_view = self.initial_view_combo.currentText()
        self.settings.show_text = self.config_overlay_checks["text"].isChecked()
        self.settings.show_balloons = self.config_overlay_checks["balloon"].isChecked()
        self.settings.show_inherited = self.config_overlay_checks["inherited"].isChecked()
        self.settings.show_protection = self.config_overlay_checks["protected"].isChecked()
        self.settings.export_format = self.format_combo.currentText()
        self.settings.export_quality = self.quality_spin.value()
        self.settings.png_compression = self.compression_spin.value()
        self.settings.webp_lossless = self.webp_lossless_check.isChecked()
        self.settings.png_optimize = self.png_optimize_check.isChecked()
        self.settings.production_preset = self.production_preset_combo.currentText()
        self.settings.default_output_width = self._target_width() or 0
        self.settings.allow_upscale = self.config_upscale_check.isChecked()
        self.settings.resize_quality = self.config_resize_quality_combo.currentText()
        self.settings.resize_filter = self.config_resize_filter_combo.currentText()
        watermark = self._watermark_settings()
        self.settings.watermark_enabled = watermark.enabled
        self.settings.watermark_kind = watermark.kind
        self.settings.watermark_text = watermark.text
        self.settings.watermark_font_path = watermark.font_path
        self.settings.watermark_text_size = watermark.text_size
        self.settings.watermark_text_color = watermark.text_color
        self.settings.watermark_outline_enabled = watermark.outline_enabled
        self.settings.watermark_outline_color = watermark.outline_color
        self.settings.watermark_outline_width = watermark.outline_width
        self.settings.watermark_image_path = watermark.image_path
        self.settings.watermark_image_scale = watermark.image_scale_percent
        self.settings.watermark_trim_transparent = watermark.trim_transparent
        self.settings.watermark_opacity = watermark.opacity
        self.settings.watermark_rotation = watermark.rotation
        self.settings.watermark_position = watermark.position
        self.settings.watermark_margin = watermark.margin
        self.settings.watermark_custom_x = watermark.custom_x_percent
        self.settings.watermark_custom_y = watermark.custom_y_percent
        self.settings.watermark_repeat = watermark.repeat
        self.settings.watermark_repeat_spacing = watermark.repeat_spacing
        self.settings.watermark_apply_to = watermark.apply_to
        self.settings.watermark_range_start = watermark.range_start
        self.settings.watermark_range_end = watermark.range_end
        self.settings.watermark_range_interval = watermark.range_interval
        self.settings.watermark_intelligent_margin = watermark.intelligent_safety_margin
        self.settings.watermark_intelligent_consistent = watermark.intelligent_consistent
        self.settings.watermark_intelligent_region = watermark.intelligent_region
        self.settings.watermark_intelligent_allow_outside_region = watermark.intelligent_allow_outside_region
        self.settings.watermark_snap_enabled = watermark.snap_enabled
        self.settings.watermark_snap_tolerance = watermark.snap_tolerance
        self.settings.watermark_show_analysis = self.watermark_show_analysis_check.isChecked()
        self.settings.output_directory = self.config_output_directory.text().strip()
        self.settings.name_pattern = self.name_pattern_edit.text().strip() or "lobistitch_{index:03d}"
        self.settings.existing_policy = self.existing_combo.currentText()
        self.settings.review_export_policy = self.review_policy_combo.currentText()
        self.settings.auto_advance_review = self.auto_advance_review_check.isChecked()
        save_settings(self._settings_store, self.settings)
        self._apply_settings_to_runtime()
        if self._chapter and self._current_analyzer_configuration() != previous_analyzer_configuration:
            self._set_project_dirty("O perfil ou a configuração dos detectores mudou.", "detector")
        for layer, value in {
            "text": self.settings.show_text, "balloon": self.settings.show_balloons,
            "inherited": self.settings.show_inherited, "protected": self.settings.show_protection,
        }.items():
            self.layer_checks[layer].setChecked(value)
        if show_message:
            self.output_directory.setText(self.settings.output_directory)
            self.maximum_height_spin.setValue(self.settings.default_height)
            self.window_spin.setValue(self.settings.search_window_percent)
            self.strict_limit_check.setChecked(self.settings.strict_height)
            self._set_target_width(self.settings.default_output_width or None)
            self.upscale_check.setChecked(self.settings.allow_upscale)
            self.resize_quality_combo.setCurrentText(self.settings.resize_quality)
            self.statusBar().showMessage("Configurações aplicadas. Uma nova análise usará o perfil atualizado.")

    def _apply_settings_to_runtime(self, rebuild_analyzer: bool = True) -> None:
        self.settings.apply_runtime_environment()
        for view in (self.original_view, self.comparison_original):
            view.set_max_threads(self.settings.max_threads)
        configuration = self._current_analyzer_configuration()
        if rebuild_analyzer and configuration != self._analyzer_configuration:
            self._semantic_analyzer.close()
            self._semantic_analyzer = default_semantic_analyzer(self.settings.use_cache)
            self._analyzer_configuration = configuration

    def _current_analyzer_configuration(self) -> tuple[object, ...]:
        return (
            self.settings.use_cache, self.settings.effective_detector_sizes(),
            self.settings.adaptive_balloon_resolution(), self.settings.detector_device,
            self.settings.effective_threads(), self.settings.safety_margin,
        )

    def _clear_cache(self) -> None:
        if self._thread is not None:
            return
        count = clear_semantic_cache()
        self._semantic_analyzer.close()
        self._semantic_analyzer = default_semantic_analyzer(self.settings.use_cache)
        self._analyzer_configuration = self._current_analyzer_configuration()
        self.cache_size_label.setText("Cache atual: 0 arquivo(s), 0,0 MB")
        self.statusBar().showMessage(f"Cache limpo: {count} arquivo(s) removido(s).")

    def _select_output_directory(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "Selecionar pasta de saída", self.output_directory.text())
        if directory:
            self.output_directory.setText(directory)
            self.config_output_directory.setText(directory)

    def _select_config_output_directory(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "Selecionar pasta padrão", self.config_output_directory.text())
        if directory:
            self.config_output_directory.setText(directory)

    def _unrenderable_intelligent_watermark_outputs(self, chapter: ChapterPlan, watermark: WatermarkSettings | None) -> list[int]:
        """Return only scheduled outputs that the shared renderer would reject."""
        if not watermark or not watermark.enabled or watermark.position != "intelligent":
            return []
        invalid: list[int] = []
        for index in range(chapter.segment_count):
            if not watermark_applies(watermark, index):
                continue
            segment = chapter.segments()[index]
            if resolved_watermark_placement((chapter.width, segment.height), watermark, index) is None:
                invalid.append(index)
        return invalid

    @staticmethod
    def _watermark_export_issue_text(indexes: list[int], watermark: WatermarkSettings) -> str:
        numbers = [str(index + 1) for index in indexes]
        count = len(numbers)
        prefix = f"{count} saída não possui posição segura para a marca d'água:" if count == 1 else f"{count} saídas não possuem posição segura para a marca d'água:"
        text = prefix + f"\nSaída {numbers[0]}." if count == 1 else prefix + "\n" + ", ".join(numbers[:-1]) + " e " + numbers[-1] + "."
        if not watermark.intelligent_allow_outside_region and watermark.intelligent_region != "free":
            text += "\n\nNão há posição segura na região preferida. Recalcular sem permitir fallback repetirá essa restrição."
        return text

    def _watermark_export_issue_choice(self, indexes: list[int], watermark: WatermarkSettings) -> str:
        """Ask for an explicit export decision; never silently suppress a mark."""
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Posição segura da marca d'água")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setText(self._watermark_export_issue_text(indexes, watermark))
        dialog.setInformativeText("Revise a primeira saída, exporte explicitamente sem marca apenas nas saídas listadas, ou tente fallback preservando a proteção semântica.")
        review = dialog.addButton("Revisar primeira saída", QMessageBox.ButtonRole.ActionRole)
        without = dialog.addButton("Exportar sem marca nessas saídas", QMessageBox.ButtonRole.AcceptRole)
        fallback = None
        if not watermark.intelligent_allow_outside_region and watermark.intelligent_region != "free":
            fallback = dialog.addButton("Permitir fallback e recalcular", QMessageBox.ButtonRole.ActionRole)
        cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.exec()
        if dialog.clickedButton() is review:
            return "review"
        if dialog.clickedButton() is without:
            return "without"
        if fallback is not None and dialog.clickedButton() is fallback:
            return "fallback"
        assert dialog.clickedButton() is cancel or dialog.clickedButton() is None
        return "cancel"

    @staticmethod
    def _export_settings_without_watermark_outputs(settings: ExportSettings, indexes: list[int], chapter: ChapterPlan) -> ExportSettings:
        """Create an export-only schedule; do not mutate the user's settings."""
        watermark = settings.watermark
        if watermark is None:
            return settings
        allowed = tuple(
            index for index in range(chapter.segment_count)
            if watermark_applies(watermark, index) and index not in set(indexes)
        )
        return replace(settings, watermark=replace(watermark, apply_to="selected", selected_outputs=allowed))

    def _review_unrenderable_watermark_output(self, index: int) -> None:
        self._set_workflow_stage(WorkflowStage.PRODUCTION)
        self.production_watermark_section.set_expanded(True)
        self._select_segment_index(index)
        self.watermark_diagnostic_label.setText(
            f"Saída {index + 1:03d}: sem posição inteligente segura. Arraste para definir uma posição manual ou altere a região e recalcule."
        )
        self.statusBar().showMessage(f"Revise a saída {index + 1:03d} da marca d'água.")

    def _export(self, close_after_export: bool = False) -> bool:
        if not self._chapter:
            QMessageBox.information(self, "Sem análise", "Analise o capítulo antes de exportar.")
            return False
        changed = []
        for item in self._items():
            expected = self._analyzed_source_fingerprints.get(item.path)
            try:
                current = quick_fingerprint(item.path)
            except OSError:
                changed.append(item.name)
                continue
            if expected is not None and fingerprint_changed(expected, current):
                changed.append(item.name)
        if changed:
            self._invalidation.mark("sources", "Fontes foram modificadas após a análise: " + ", ".join(changed[:5]))
        if self._invalidation.analysis_stale:
            QMessageBox.warning(self, "Análise desatualizada", "Os resultados atuais não são confiáveis para exportação.\n\n" + "\n".join(self._invalidation.reasons) + "\n\nReanalise o capítulo antes de exportar.")
            return False
        directory = self.output_directory.text().strip()
        if not directory:
            QMessageBox.warning(self, "Pasta de saída", "Selecione uma pasta de saída.")
            return False
        decision = evaluate_export_review(
            self._chapter.cuts,
            self.settings.profile,
            ReviewExportPolicy(self.settings.review_export_policy),
        )
        if not decision.allowed or decision.confirmation_required:
            choice = self._review_export_choice(decision)
            if choice == "review":
                if decision.summary.high_risk:
                    self._go_to_high_risk()
                else:
                    self._start_review_mode()
                return False
            if choice == "export_high_risk":
                if not self._confirm_high_risk_export(decision):
                    return False
            elif choice != "export" or not decision.allowed:
                return False
        settings = self._export_settings()
        if not self._resolve_missing_watermark(settings.watermark or WatermarkSettings()):
            return False
        settings = self._export_settings()
        invalid_watermarks = self._unrenderable_intelligent_watermark_outputs(self._chapter, settings.watermark)
        if invalid_watermarks:
            assert settings.watermark is not None
            choice = self._watermark_export_issue_choice(invalid_watermarks, settings.watermark)
            if choice == "review":
                self._review_unrenderable_watermark_output(invalid_watermarks[0])
                return False
            if choice == "without":
                settings = self._export_settings_without_watermark_outputs(settings, invalid_watermarks, self._chapter)
            elif choice == "fallback":
                if self._thread is not None:
                    self.statusBar().showMessage("Aguarde ou cancele a operação atual antes de recalcular o fallback da marca d'água.")
                    return False
                self._recalculate_fallback_for_export(self._chapter, directory, settings, invalid_watermarks, close_after_export)
                return True
            else:
                return False
        request = (self._chapter, directory, settings, close_after_export)
        if self._thread is not None:
            self._pending_export_request = request
            self.statusBar().showMessage("Exportação confirmada; aguardando a operação atual terminar…")
            return True
        return self._start_export(*request)

    def _start_export(
        self,
        chapter: ChapterPlan,
        directory: str,
        settings: ExportSettings,
        close_after_export: bool,
    ) -> bool:
        self._close_after_export = close_after_export
        self._run_in_worker(
            lambda report, cancellation: export_composition(chapter, directory, settings, report, cancellation),
            self._finish_export,
        )
        if self._thread is None:
            self._close_after_export = False
            return False
        return True

    def _review_export_choice(self, decision) -> str:
        summary = decision.summary
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Revisão antes da exportação")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setText(
            f"Ainda há {summary.uncertain} corte(s) incerto(s): "
            f"{summary.uncertain_low} de nível baixo e {summary.uncertain_elevated} de atenção maior.\n"
            f"Risco alto pendente: {summary.high_risk}.\n"
            f"Risco alto já confirmado: {summary.reviewed_accepted_high}."
        )
        can_override_high_risk = summary.high_risk > 0 and summary.errors == 0
        override_note = (
            "\n\nVocê também pode exportar os riscos altos após uma confirmação final explícita."
            if can_override_high_risk else
            "\n\n“Exportar mesmo assim” só fica disponível quando a política atual permite."
        )
        dialog.setInformativeText(decision.explanation + override_note)
        review_button = dialog.addButton("Revisar agora", QMessageBox.ButtonRole.ActionRole)
        export_button = None
        high_risk_override_button = None
        if decision.allowed:
            export_button = dialog.addButton("Exportar mesmo assim", QMessageBox.ButtonRole.AcceptRole)
        elif can_override_high_risk:
            high_risk_override_button = dialog.addButton(
                "Exportar mesmo assim", QMessageBox.ButtonRole.DestructiveRole
            )
        dialog.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        dialog.exec()
        if dialog.clickedButton() is review_button:
            return "review"
        if export_button is not None and dialog.clickedButton() is export_button:
            return "export"
        if high_risk_override_button is not None and dialog.clickedButton() is high_risk_override_button:
            return "export_high_risk"
        return "cancel"

    def _confirm_high_risk_export(self, decision) -> bool:
        answer = QMessageBox.question(
            self,
            "Exportar riscos altos mesmo assim",
            f"Há {decision.summary.high_risk} corte(s) de risco alto ainda pendente(s).\n\n"
            "Você informou que revisou visualmente o capítulo. A exportação será feita sem alterar os "
            "diagnósticos nem declarar esses cortes como seguros. Deseja exportar mesmo assim?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _export_diagnostics(self) -> None:
        if not self._chapter:
            return
        initial = Path(self.output_directory.text() or ".") / "lobistitch_diagnostico.csv"
        path, _ = QFileDialog.getSaveFileName(self, "Exportar diagnóstico", str(initial), "CSV (*.csv)")
        if path:
            chapter = self._chapter
            self._run_in_worker(lambda report, _cancel: self._write_diagnostics(chapter, path, report), self._finish_diagnostic_export)

    @staticmethod
    def _write_diagnostics(chapter: ChapterPlan, path: str, report: ProgressCallback) -> Path:
        report(10, "Exportando diagnóstico")
        result = export_cut_diagnostics(chapter, path)
        report(100, "Diagnóstico exportado")
        return result

    def _finish_export(self, result: object) -> None:
        report = result if isinstance(result, ExportReport) else ExportReport(list(result), 0, 0.0)  # type: ignore[arg-type]
        paths = report.paths
        self._has_unexported_results = False
        total_mb = report.total_bytes / (1024 * 1024)
        self.statusBar().showMessage(f"Exportação concluída: {len(paths)} arquivo(s) · {total_mb:.1f} MB · {report.duration_seconds:.1f}s.")
        batch_export = self._export_chapter_total > 0
        if batch_export:
            self._export_chapter_completed += 1
            self._export_chapter_advance_pending = True
            self.chapter_queue_label.setText(
                f"Exportados {self._export_chapter_completed} de {self._export_chapter_total} capítulo(s)"
            )
        if not self._close_after_export and not batch_export:
            QMessageBox.information(
                self, "Exportação concluída",
                f"Arquivos: {len(paths)}\nFormato: {self.format_combo.currentText()}\n"
                f"Tamanho total: {total_mb:.1f} MB\nPasta: {paths[0].parent if paths else '—'}\n"
                f"Tempo: {report.duration_seconds:.1f} s\n\n" + "\n".join(str(path) for path in paths),
            )

    def _estimate_export_size(self) -> None:
        if not self._chapter:
            QMessageBox.information(self, "Sem análise", "Analise o capítulo antes de estimar a exportação.")
            return
        chapter = self._chapter
        settings = self._export_settings()
        if not self._resolve_missing_watermark(settings.watermark or WatermarkSettings()):
            return
        settings = self._export_settings()
        self.size_estimate_label.setText("Tamanho estimado: calculando…")

        def estimate(_report: ProgressCallback, cancellation: CancellationToken):
            return estimate_export_size(chapter, settings, cancellation)

        self._run_in_worker(estimate, self._finish_size_estimate)

    def _finish_size_estimate(self, result: object) -> None:
        estimate = result  # type: ignore[assignment]
        lower = estimate.lower_bytes / (1024 * 1024)
        upper = estimate.upper_bytes / (1024 * 1024)
        self.size_estimate_label.setText(f"Tamanho estimado: ≈ {lower:.1f}–{upper:.1f} MB")
        self.statusBar().showMessage("Estimativa calculada por amostragem; o tamanho real pode variar.")

    def _finish_diagnostic_export(self, result: object) -> None:
        self.statusBar().showMessage(f"Diagnóstico exportado em {result}.")

    # ---- Persistent projects -------------------------------------------------

    def _update_window_title(self) -> None:
        name = self._project_path.stem if self._project_path else "Sem projeto"
        marker = " *" if self._project_dirty else ""
        self.setWindowTitle(f"{PRODUCT_NAME} — {name}{marker} — {DISPLAY_VERSION}")

    def _set_project_dirty(self, reason: str = "Alteração no projeto", change: str = "watermark_style") -> None:
        if self._loading_project:
            return
        self._project_dirty = True
        level = self._invalidation.mark(change, reason)
        if level >= InvalidationLevel.CUTS:
            affected = [self._active_document()] if change in {"sources", "source_order"} else list(self._chapters)
            for document in affected:
                if document is not None and document.plan is not None and reason not in document.stale_reasons:
                    document.stale_reasons.append(reason)
                    if document.state is not ChapterState.ANALYZING:
                        document.state = ChapterState.IMPORTED
            self._refresh_chapter_list()
        if level >= InvalidationLevel.CUTS and self._chapter:
            self.statusBar().showMessage(f"Análise desatualizada: {reason} Reanalise antes de exportar.")
        self._update_window_title()
        self._autosave_timer.start()

    def _bind_project_changes(self) -> None:
        bindings = (
            (self.width_spin, "target_width", "A largura de produção mudou."),
            (self.upscale_check, "resize", "A política de upscale mudou."),
            (self.resize_quality_combo, "resize", "O filtro de redimensionamento mudou."),
            (self.maximum_height_spin, "maximum_height", "A altura máxima mudou."),
            (self.window_spin, "search_window", "A janela de corte mudou."),
            (self.strict_limit_check, "strict_height", "A política de altura máxima mudou."),
            (self.format_combo, "format", "O formato de exportação mudou."),
            (self.quality_spin, "quality", "A qualidade de exportação mudou."),
            (self.compression_spin, "compression", "A compressão de exportação mudou."),
            (self.output_directory, "output_directory", "A pasta de saída mudou."),
            (self.name_pattern_edit, "name_pattern", "O padrão de nomes mudou."),
        )
        for control, change, reason in bindings:
            signal = getattr(control, "valueChanged", None) or getattr(control, "textChanged", None) or getattr(control, "currentTextChanged", None) or getattr(control, "toggled", None)
            if signal is not None:
                signal.connect(lambda *_args, c=change, r=reason: self._set_project_dirty(r, c))
        for control in (self.keep_original_width_radio, self.define_width_radio):
            control.toggled.connect(
                lambda _checked: self._set_project_dirty("A largura de produção mudou.", "target_width")
            )
        for control in (self.format_combo, self.quality_spin, self.compression_spin, self.webp_lossless_check, self.resize_quality_combo, self.config_resize_filter_combo):
            signal = getattr(control, "valueChanged", None) or getattr(control, "currentTextChanged", None) or getattr(control, "toggled", None)
            if signal is not None:
                signal.connect(self._mark_production_preset_custom)
        watermark_controls = (
            self.watermark_enabled_group, self.watermark_kind_combo, self.watermark_text_edit,
            self.watermark_text_color_edit, self.watermark_font_edit, self.watermark_text_size_spin,
            self.watermark_outline_check, self.watermark_outline_color_edit, self.watermark_outline_width_spin,
            self.watermark_image_edit, self.watermark_scale_spin, self.watermark_trim_check,
            self.watermark_opacity_spin, self.watermark_rotation_spin, self.watermark_mode_combo,
            self.watermark_position_combo, self.watermark_region_combo, self.watermark_allow_outside_region_check,
            self.watermark_margin_spin, self.watermark_x_spin, self.watermark_y_spin,
            self.watermark_repeat_check, self.watermark_spacing_spin, self.watermark_apply_combo,
            self.watermark_range_start_spin, self.watermark_range_end_spin, self.watermark_range_interval_spin,
            self.watermark_intelligent_margin_spin, self.watermark_consistent_check,
            self.watermark_snap_check, self.watermark_snap_tolerance_spin,
        )
        for control in watermark_controls:
            signal = getattr(control, "valueChanged", None) or getattr(control, "textChanged", None) or getattr(control, "currentTextChanged", None) or getattr(control, "toggled", None)
            if signal is not None:
                signal.connect(lambda *_args: self._set_project_dirty("A configuração da marca d'água mudou.", "watermark_style"))
        self.watermark_output_list.itemSelectionChanged.connect(lambda: self._set_project_dirty("A seleção de saídas da marca d'água mudou.", "watermark_position"))

    def _mark_production_preset_custom(self, *_args: object) -> None:
        if not self._applying_preset and not self._loading_project and self.production_preset_combo.currentText() != "Personalizado":
            self.production_preset_combo.blockSignals(True)
            self.production_preset_combo.setCurrentText("Personalizado")
            self.production_preset_combo.blockSignals(False)

    def _project_snapshot(self, destination: Path) -> dict[str, Any]:
        self._capture_active_chapter()
        watermark = self._watermark_settings()
        watermark_data = asdict(watermark)
        watermark_data.pop("placements", None)
        watermark_data["show_analysis"] = self.watermark_show_analysis_check.isChecked()
        source_change_reasons: list[str] = []
        for item in self._items():
            expected = self._analyzed_source_fingerprints.get(item.path)
            if expected is None:
                continue
            try:
                current = quick_fingerprint(item.path)
            except OSError:
                source_change_reasons.append(f"Fonte ausente: {item.name}.")
                continue
            if fingerprint_changed(expected, current):
                source_change_reasons.append(f"Fonte alterada após a análise: {item.name}.")
        stale_reasons = list(self._invalidation.reasons)
        for reason in source_change_reasons:
            if reason not in stale_reasons:
                stale_reasons.append(reason)
        planning = {
            "target_width": self._target_width() or 0, "allow_upscale": self.upscale_check.isChecked(),
            "resize_quality": self.resize_quality_combo.currentText(), "maximum_height": self.maximum_height_spin.value(),
            "search_window_percent": self.window_spin.value(), "strict_height": self.strict_limit_check.isChecked(),
            "profile": self.profile_combo.currentText(), "semantic_scope": self.scope_combo.currentText(),
            "prefetch_layouts": self.prefetch_spin.value(), "resolution_mode": self.resolution_combo.currentText(),
            "ctd_input_size": self.ctd_size_spin.value(), "balloon_input_size": self.balloon_size_spin.value(),
            "detector_device": self._detector_device(),
            "analysis_stale": self._invalidation.analysis_stale or bool(source_change_reasons),
            "stale_reasons": stale_reasons,
        }
        production = {
            "preset": self.production_preset_combo.currentText(), "format": self.format_combo.currentText(),
            "quality": self.quality_spin.value(), "compression": self.compression_spin.value(),
            "webp_lossless": self.webp_lossless_check.isChecked(), "png_optimize": self.png_optimize_check.isChecked(),
            "output_directory": self.output_directory.text(), "name_pattern": self.name_pattern_edit.text(),
            "existing_policy": self.existing_combo.currentText(),
        }
        current_segment = self.segment_list.currentItem()
        selected_output = int(current_segment.data(Qt.ItemDataRole.UserRole)) if current_segment else -1
        interface = {
            "view": self.view_tabs.currentIndex(), "selected_output": selected_output,
            "main_tab": self.main_tabs.currentIndex(), "review_filter": self.review_filter_combo.currentText(),
            "workflow_stage": self.workflow_panel.current_stage.value,
        }
        chapter_records: list[dict[str, Any]] = []
        for chapter in self._chapters:
            saved_state = ChapterState.INTERRUPTED if chapter.state is ChapterState.ANALYZING else chapter.state
            chapter_records.append({
                "id": chapter.chapter_id, "name": chapter.name, "number": chapter.number,
                "work_title": chapter.work_title, "origin": chapter.origin.value,
                "source_id": chapter.source_id, "package_name": chapter.package_name,
                "manga_id": chapter.manga_id, "remote_chapter_id": chapter.remote_chapter_id,
                "source_order": chapter.source_order, "scanlator": chapter.scanlator,
                "state": saved_state.value, "queue_position": chapter.queue_position,
                "has_analysis": chapter.plan is not None,
                "error": (
                    "A análise foi interrompida antes de produzir um resultado válido."
                    if chapter.state is ChapterState.ANALYZING else chapter.error
                ),
                "stale_reasons": list(chapter.stale_reasons),
                "output_subdirectory": chapter.output_subdirectory,
                "items": list(chapter.items), "cuts": list(chapter.plan.cuts) if chapter.plan else [],
                "placements": list(chapter.placements.values()),
            })
        return build_payload(
            project_path=destination, sources=self._items(), planning=planning,
            cuts=list(self._chapter.cuts) if self._chapter else [], production=production,
            watermark=watermark_data, placements=list(self._watermark_placements.values()), interface=interface,
            chapters=chapter_records, active_chapter_id=self._active_chapter_id,
            analysis_queue=list(self._analysis_queue.pending),
        )

    def _save_project(self) -> bool:
        if self._project_path is None:
            return self._save_project_as()
        if not any(chapter.items for chapter in self._chapters) and not self._items():
            QMessageBox.information(self, "Projeto vazio", "Importe ao menos uma imagem antes de salvar o projeto.")
            return False
        try:
            save_payload(self._project_path, self._project_snapshot(self._project_path))
        except (OSError, ProjectError) as error:
            QMessageBox.critical(self, "Não foi possível salvar o projeto", f"O trabalho continua aberto e não foi alterado.\n\n{error}")
            return False
        self._project_dirty = False
        self._update_window_title()
        recovery_path(self._project_path, self._project_session_id).unlink(missing_ok=True)
        self.statusBar().showMessage(f"Projeto salvo com segurança em {self._project_path}.")
        return True

    def _save_project_as(self) -> bool:
        initial = str(self._project_path or (self._items()[0].path.parent / f"capitulo{PROJECT_SUFFIX}" if self._items() else Path(f"capitulo{PROJECT_SUFFIX}")))
        path, _ = QFileDialog.getSaveFileName(self, "Salvar projeto", initial, f"Projeto LobiStitch (*{PROJECT_SUFFIX});;Projeto legado (*{LEGACY_PROJECT_SUFFIX})")
        if not path:
            return False
        selected = Path(path)
        if selected.suffix.casefold() not in {PROJECT_SUFFIX, LEGACY_PROJECT_SUFFIX}:
            selected = selected.with_suffix(PROJECT_SUFFIX)
        self._project_path = selected.resolve()
        self._settings_store.setValue("paths/last_project_directory", str(self._project_path.parent))
        return self._save_project()

    def _perform_autosave(self) -> None:
        if os.environ.get("PYTEST_CURRENT_TEST") and self._project_path is None:
            return
        if not self._project_dirty or (not self._items() and not any(chapter.items for chapter in self._chapters)) or self._thread is not None:
            return
        target = recovery_path(self._project_path, self._project_session_id)
        try:
            payload = self._project_snapshot(self._project_path or target)
            payload["recovery"] = {"project_path": str(self._project_path) if self._project_path else None}
            save_payload(target, payload)
            logger.info("Recuperação automática atualizada: %s", target)
        except (OSError, ProjectError) as error:
            logger.warning("Falha ao atualizar recuperação automática: %s", error)
            self.statusBar().showMessage(f"Não foi possível atualizar a recuperação automática: {error}")

    def _offer_recovery(self) -> None:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return
        recoveries = newer_recoveries()
        if not recoveries or self._items():
            return
        newest = recoveries[0]
        answer = QMessageBox.question(
            self, "Recuperação disponível",
            f"Foi encontrada uma recuperação automática de {datetime.fromtimestamp(newest.stat().st_mtime).strftime('%d/%m/%Y %H:%M')}.\n"
            "Ela pode conter alterações não salvas. Deseja recuperar agora?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._open_project_path(newest, recovery=True)
        else:
            newest.unlink(missing_ok=True)

    def _confirm_project_transition(self) -> bool:
        if not self._project_dirty:
            return True
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return True
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Alterações não salvas")
        dialog.setText("O projeto possui alterações que ainda não foram salvas.")
        dialog.setInformativeText("Salve para continuar depois, descarte para perder essas alterações ou cancele.")
        save_button = dialog.addButton("Salvar", QMessageBox.ButtonRole.AcceptRole)
        discard_button = dialog.addButton("Descartar", QMessageBox.ButtonRole.DestructiveRole)
        dialog.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        dialog.exec()
        if dialog.clickedButton() is save_button:
            return self._save_project()
        if dialog.clickedButton() is discard_button:
            recovery_path(self._project_path, self._project_session_id).unlink(missing_ok=True)
            return True
        return False

    def _new_project(self) -> None:
        if self._thread is not None or not self._confirm_project_transition():
            return
        self._reset_project_state()
        self.statusBar().showMessage("Novo projeto criado. Importe imagens para começar.")

    def _close_project(self) -> None:
        if self._thread is not None or not self._confirm_project_transition():
            return
        self._reset_project_state()
        self.statusBar().showMessage("Projeto fechado.")

    def _reset_project_state(self) -> None:
        recovery_path(self._project_path, self._project_session_id).unlink(missing_ok=True)
        self._loading_project = True
        try:
            self.image_list.clear()
            self.chapter_list.clear()
            self._chapters.clear()
            self._active_chapter_id = ""
            self._analysis_queue = SequentialChapterQueue()
            self._analysis_queue_recovery_payload = None
            self.chapter_queue_label.setText("Fila inativa")
            self._invalidate_plan()
            self._project_path = None
            self._project_dirty = False
            self._invalidation.clear()
        finally:
            self._loading_project = False
        self._update_window_title()

    def _open_project(self) -> None:
        if self._thread is not None or not self._confirm_project_transition():
            return
        initial = str(self._settings_store.value("paths/last_project_directory", ""))
        path, _ = QFileDialog.getOpenFileName(self, "Abrir projeto", initial, f"Projetos LobiStitch (*{PROJECT_SUFFIX} *{LEGACY_PROJECT_SUFFIX})")
        if path:
            self._settings_store.setValue("paths/last_project_directory", str(Path(path).parent))
            self._open_project_path(Path(path))

    def _open_project_path(self, path: Path, recovery: bool = False) -> None:
        def read(_report: ProgressCallback, cancellation: CancellationToken):
            cancellation.raise_if_cancelled()
            return load_project(path), recovery
        self._run_in_worker(read, self._finish_project_read)

    def _finish_project_read(self, result: object) -> None:
        loaded, recovery = result  # type: ignore[misc]
        if loaded.missing_sources:
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Fontes do projeto não encontradas")
            dialog.setText(f"{len(loaded.missing_sources)} arquivo(s) de origem não foram encontrados. O projeto não foi descartado.")
            dialog.setDetailedText("\n".join(loaded.missing_sources))
            locate = dialog.addButton("Localizar pasta…", QMessageBox.ButtonRole.ActionRole)
            dialog.addButton("Abrir parcialmente", QMessageBox.ButtonRole.AcceptRole)
            dialog.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
            dialog.exec()
            if dialog.clickedButton() is locate:
                directory = QFileDialog.getExistingDirectory(self, "Localizar fontes movidas", str(loaded.path.parent))
                if directory:
                    payload, unresolved = relink_missing_sources(loaded.payload, loaded.path, directory)
                    if not unresolved:
                        save_payload(loaded.path, payload)
                        self._pending_project_reopen = (loaded.path, recovery)
                        return
            if dialog.clickedButton() is not locate and dialog.buttonRole(dialog.clickedButton()) == QMessageBox.ButtonRole.RejectRole:
                return
        self._apply_project_controls(loaded)
        planning = loaded.payload.get("planning", {})
        items = list(loaded.items)
        cuts = [cut_from_record(record) for record in loaded.payload.get("cuts", [])]
        placements = [placement_from_record(record) for record in loaded.payload.get("watermark", {}).get("placements", [])]

        self._pending_project_materialization = (loaded, recovery)
        self.statusBar().showMessage("Validando geometria e decisões do projeto…")

    def _start_project_materialization(self) -> None:
        pending = self._pending_project_materialization
        self._pending_project_materialization = None
        if pending is None:
            return
        loaded, recovery = pending
        planning = loaded.payload.get("planning", {})

        def build(_report: ProgressCallback, cancellation: CancellationToken):
            documents: list[ChapterDocument] = []
            for loaded_chapter in loaded.chapters:
                cancellation.raise_if_cancelled()
                record = loaded_chapter.record
                try:
                    origin = ChapterOrigin(str(record.get("origin", "local")))
                except ValueError:
                    origin = ChapterOrigin.LOCAL
                try:
                    state = ChapterState(str(record.get("state", "imported")))
                except ValueError:
                    state = ChapterState.IMPORTED
                cuts = [cut_from_record(value) for value in record.get("cuts", [])]
                placements = [placement_from_record(value) for value in record.get("watermark_placements", [])]
                plan = None
                items = list(loaded_chapter.items)
                if items and (cuts or bool(record.get("has_analysis", False))):
                    plan = build_chapter_plan(
                        items, int(planning.get("target_width", 0)) or None, bool(planning.get("allow_upscale", False)),
                        cancellation=cancellation,
                        resize_filter_name=resize_quality_filter(str(planning.get("resize_quality", "Alta"))),
                    )
                    positions = [cut.suggested_y for cut in cuts]
                    if positions == sorted(set(positions)) and all(0 < value < plan.total_height for value in positions):
                        plan.cuts = cuts
                        plan.semantic_status = "project_restored"
                documents.append(ChapterDocument(
                    chapter_id=str(record.get("id", "")), name=str(record.get("name", "Capítulo")),
                    number=str(record.get("number", "")), work_title=str(record.get("work_title", "")),
                    origin=origin, source_id=str(record.get("source_id", "")),
                    package_name=str(record.get("package_name", "")), manga_id=str(record.get("manga_id", "")),
                    remote_chapter_id=str(record.get("remote_chapter_id", "")),
                    source_order=str(record.get("source_order", "")), scanlator=str(record.get("scanlator", "")),
                    items=items, state=state, queue_position=record.get("queue_position"),
                    error=str(record.get("error", "")), output_subdirectory=str(record.get("output_subdirectory", "")),
                    stale_reasons=[str(value) for value in record.get("stale_reasons", [])],
                    plan=plan, placements={value.output_index: value for value in placements},
                    analyzed_fingerprints={item.path: quick_fingerprint(item.path) for item in items if plan and item.path.is_file()},
                ))
            return loaded, documents, recovery

        self._run_in_worker(build, self._finish_project_open)

    def _apply_project_controls(self, loaded: ProjectLoadResult) -> None:
        payload = loaded.payload
        planning, production, watermark = payload.get("planning", {}), payload.get("production", {}), payload.get("watermark", {})
        self._loading_project = True
        try:
            self.image_list.clear(); self._add_items(list(loaded.items))
            self._set_target_width(int(planning.get("target_width", 0)) or None)
            self.upscale_check.setChecked(bool(planning.get("allow_upscale", False)))
            self.resize_quality_combo.setCurrentText(str(planning.get("resize_quality", "Alta")))
            self.maximum_height_spin.setValue(int(planning.get("maximum_height", 8000)))
            self.window_spin.setValue(int(planning.get("search_window_percent", 15)))
            self.strict_limit_check.setChecked(bool(planning.get("strict_height", True)))
            self.profile_combo.setCurrentText(str(planning.get("profile", self.settings.profile.value)))
            self.scope_combo.setCurrentText(str(planning.get("semantic_scope", self.settings.semantic_scope.value)))
            self.prefetch_spin.setValue(int(planning.get("prefetch_layouts", self.settings.prefetch_layouts)))
            self.resolution_combo.setCurrentText(str(planning.get("resolution_mode", self.settings.resolution_mode.value)))
            self.ctd_size_spin.setValue(int(planning.get("ctd_input_size", self.settings.ctd_input_size)))
            self.balloon_size_spin.setValue(int(planning.get("balloon_input_size", self.settings.balloon_input_size)))
            self._set_detector_device(str(planning.get("detector_device", self.settings.detector_device)))
            self.production_preset_combo.setCurrentText(str(production.get("preset", "Personalizado")))
            self.format_combo.setCurrentText(str(production.get("format", "PNG")))
            self.quality_spin.setValue(int(production.get("quality", 90)))
            self.compression_spin.setValue(int(production.get("compression", 6)))
            self.webp_lossless_check.setChecked(bool(production.get("webp_lossless", False)))
            self.png_optimize_check.setChecked(bool(production.get("png_optimize", True)))
            self.output_directory.setText(str(production.get("output_directory", "")))
            self.name_pattern_edit.setText(str(production.get("name_pattern", "lobistitch_{index:03d}")))
            self.existing_combo.setCurrentText(str(production.get("existing_policy", "Incrementar")))
            self.watermark_enabled_group.setChecked(bool(watermark.get("enabled", False)))
            self.watermark_kind_combo.setCurrentText("Imagem" if watermark.get("kind") == "image" else "Texto")
            self.watermark_text_edit.setText(str(watermark.get("text", "LobiStitch")))
            self.watermark_font_edit.setText(str(watermark.get("font_path", "")))
            self.watermark_text_size_spin.setValue(int(watermark.get("text_size", 32)))
            self.watermark_text_color_edit.setText(str(watermark.get("text_color", "#FFFFFF")))
            self.watermark_outline_check.setChecked(bool(watermark.get("outline_enabled", False)))
            self.watermark_outline_color_edit.setText(str(watermark.get("outline_color", "#000000")))
            self.watermark_outline_width_spin.setValue(int(watermark.get("outline_width", 2)))
            image_ref = watermark.get("image_path_ref")
            self.watermark_image_edit.setText(str(resolve_source_path(image_ref, payload_reference_path(payload, loaded.path))) if isinstance(image_ref, dict) else "")
            self.watermark_scale_spin.setValue(int(watermark.get("image_scale_percent", 100)))
            self.watermark_trim_check.setChecked(bool(watermark.get("trim_transparent", True)))
            self.watermark_opacity_spin.setValue(int(watermark.get("opacity", 55)))
            self.watermark_rotation_spin.setValue(int(watermark.get("rotation", 0)))
            self.watermark_margin_spin.setValue(int(watermark.get("margin", 24)))
            self.watermark_x_spin.setValue(int(watermark.get("custom_x_percent", 50)))
            self.watermark_y_spin.setValue(int(watermark.get("custom_y_percent", 50)))
            self.watermark_repeat_check.setChecked(bool(watermark.get("repeat", False)))
            self.watermark_spacing_spin.setValue(int(watermark.get("repeat_spacing", 180)))
            self.watermark_apply_combo.setCurrentIndex({"all": 0, "selected": 1, "range": 2}.get(str(watermark.get("apply_to", "all")), 0))
            self._watermark_selected_outputs = {int(value) for value in watermark.get("selected_outputs", [])}
            self.watermark_range_start_spin.setValue(int(watermark.get("range_start", 1)))
            self.watermark_range_end_spin.setValue(int(watermark.get("range_end", 1)))
            self.watermark_range_interval_spin.setValue(int(watermark.get("range_interval", 1)))
            self.watermark_intelligent_margin_spin.setValue(int(watermark.get("intelligent_safety_margin", 20)))
            self.watermark_consistent_check.setChecked(bool(watermark.get("intelligent_consistent", False)))
            self.watermark_allow_outside_region_check.setChecked(bool(watermark.get("intelligent_allow_outside_region", False)))
            self.watermark_show_analysis_check.setChecked(bool(watermark.get("show_analysis", False)))
            loaded_region = str(watermark.get("intelligent_region", "bottom_right"))
            self._legacy_intelligent_region = loaded_region if loaded_region in {"left", "right"} else None
            self.watermark_region_combo.setCurrentText({"top_left":"Superior esquerda","top_right":"Superior direita","bottom_left":"Inferior esquerda","bottom_right":"Inferior direita","free":"Livre"}.get(loaded_region, "Livre" if self._legacy_intelligent_region else "Inferior direita"))
            self.watermark_region_combo.setToolTip(
                f"Projeto legado preserva a região '{loaded_region}'. Escolha outra região para substituí-la."
                if self._legacy_intelligent_region else ""
            )
            position = str(watermark.get("position", "bottom_right"))
            self._legacy_fixed_position = position if position == "center" else None
            self.watermark_mode_combo.setCurrentText("Inteligente" if position == "intelligent" else "Personalizado" if position == "custom" else "Fixo")
            self.watermark_position_combo.setCurrentText({"top_left":"Superior esquerda","top_right":"Superior direita","bottom_left":"Inferior esquerda","bottom_right":"Inferior direita"}.get(position, "Inferior direita"))
            self.watermark_snap_check.setChecked(bool(watermark.get("snap_enabled", True)))
            self.watermark_snap_tolerance_spin.setValue(int(watermark.get("snap_tolerance", 8)))
        finally:
            self._loading_project = False

    def _finish_project_open(self, result: object) -> None:
        loaded, documents, recovery = result  # type: ignore[misc]
        self._chapters = documents
        self._active_chapter_id = loaded.active_chapter_id
        restored_queue = [
            str(chapter_id) for chapter_id in loaded.payload.get("analysis_queue", [])
            if self._chapter_by_id(str(chapter_id)) is not None
        ]
        self._analysis_queue = SequentialChapterQueue()
        self._analysis_queue.pending = restored_queue
        self.chapter_queue_label.setText(
            f"{len(restored_queue)} capítulo(s) pendente(s) para retomar"
            if restored_queue else "Fila inativa"
        )
        active_document = self._active_document() or (documents[0] if documents else None)
        if active_document is not None:
            self._active_chapter_id = active_document.chapter_id
        chapter = active_document.plan if active_document else None
        self._chapter = chapter
        self._analyzed_source_fingerprints = {item.path: quick_fingerprint(item.path) for item in self._items() if item.path.is_file()}
        self._history = CutEditHistory(chapter) if chapter else None
        self._watermark_placements = dict(active_document.placements) if active_document else {}
        self._watermark_diagnostics = {index: PlacementDiagnostics(placement) for index, placement in self._watermark_placements.items()}
        self._project_path = None if recovery and loaded.payload.get("recovery", {}).get("project_path") is None else Path(loaded.payload.get("recovery", {}).get("project_path") or loaded.path).resolve()
        self._project_dirty = bool(recovery)
        self._invalidation.clear()
        stale_reasons = []
        if loaded.missing_sources: stale_reasons.append("Há fontes ausentes.")
        if loaded.changed_sources: stale_reasons.append("Há fontes alteradas no disco.")
        if loaded.payload.get("planning", {}).get("analysis_stale"): stale_reasons.extend(loaded.payload.get("planning", {}).get("stale_reasons", []))
        for reason in stale_reasons:
            self._invalidation.mark("sources", reason)
        if chapter:
            self.original_view.set_chapter(chapter); self.comparison_original.set_chapter(chapter)
        self._refresh_chapter_list()
        interface = loaded.payload.get("interface", {})
        self.view_tabs.setCurrentIndex(max(0, min(self.view_tabs.count() - 1, int(interface.get("view", 0)))))
        self.main_tabs.setCurrentIndex(max(0, min(self.main_tabs.count() - 1, int(interface.get("main_tab", 0)))))
        workflow_stage = str(interface.get("workflow_stage", WorkflowStage.REVIEW.value if chapter else WorkflowStage.PREPARE.value))
        try:
            self.workflow_panel.set_stage(WorkflowStage(workflow_stage))
        except ValueError:
            self.workflow_panel.set_stage(WorkflowStage.PREPARE)
        review_filter = str(interface.get("review_filter", ReviewFilter.ALL.value))
        if self.review_filter_combo.findText(review_filter) >= 0:
            self.review_filter_combo.setCurrentText(review_filter)
        selected = int(interface.get("selected_output", -1))
        self._refresh_outputs(preferred_segment=selected if selected >= 0 else 0 if chapter else None)
        self._update_window_title()
        if stale_reasons:
            QMessageBox.warning(self, "Análise desatualizada", "\n".join(stale_reasons) + "\n\nAs decisões foram preservadas, mas reanalise antes de exportar.")
        else:
            self.statusBar().showMessage("Projeto aberto. Decisões humanas e posições da marca d'água foram restauradas.")

    def _restore_defaults(self) -> None:
        if self._thread is not None:
            self.statusBar().showMessage("Aguarde ou cancele a operação atual antes de restaurar configurações.")
            return
        answer = QMessageBox.question(self, "Restaurar configurações padrão", "Restaurar processamento, corte, produção, watermark e visualização? Projetos e cache não serão apagados.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        defaults = AppSettings()
        self._loading_project = True
        self._applying_preset = True
        try:
            self.profile_combo.setCurrentText(defaults.profile.value)
            self.cache_check.setChecked(defaults.use_cache)
            self.threads_spin.setValue(defaults.max_threads)
            self.scope_combo.setCurrentText(defaults.semantic_scope.value)
            self.prefetch_spin.setValue(defaults.prefetch_layouts)
            self.resolution_combo.setCurrentText(defaults.resolution_mode.value)
            self.ctd_size_spin.setValue(defaults.ctd_input_size)
            self.balloon_size_spin.setValue(defaults.balloon_input_size)
            self._set_detector_device(defaults.detector_device)
            self.config_height_spin.setValue(defaults.default_height)
            self.config_window_spin.setValue(defaults.search_window_percent)
            self.config_strict_check.setChecked(defaults.strict_height)
            self.margin_spin.setValue(defaults.safety_margin)
            self.override_combo.setCurrentText(defaults.manual_override_policy)
            self.review_policy_combo.setCurrentText(defaults.review_export_policy)
            self.auto_advance_review_check.setChecked(defaults.auto_advance_review)
            self.default_zoom_spin.setValue(defaults.default_zoom)
            self.initial_view_combo.setCurrentText(defaults.initial_view)
            for layer, value in {
                "text": defaults.show_text, "balloon": defaults.show_balloons,
                "inherited": defaults.show_inherited, "protected": defaults.show_protection,
            }.items():
                self.config_overlay_checks[layer].setChecked(value)
            self.production_preset_combo.setCurrentText(defaults.production_preset)
            self._set_target_width(defaults.default_output_width or None)
            self.config_upscale_check.setChecked(defaults.allow_upscale)
            self.config_resize_quality_combo.setCurrentText(defaults.resize_quality)
            self.config_resize_filter_combo.setCurrentText(defaults.resize_filter)
            self.format_combo.setCurrentText(defaults.export_format)
            self.quality_spin.setValue(defaults.export_quality)
            self.compression_spin.setValue(defaults.png_compression)
            self.webp_lossless_check.setChecked(defaults.webp_lossless)
            self.png_optimize_check.setChecked(defaults.png_optimize)
            self.name_pattern_edit.setText(defaults.name_pattern)
            self.existing_combo.setCurrentText(defaults.existing_policy)
            self.config_output_directory.setText(defaults.output_directory)
            self.watermark_enabled_group.setChecked(defaults.watermark_enabled)
            self.watermark_kind_combo.setCurrentText("Imagem" if defaults.watermark_kind == "image" else "Texto")
            self.watermark_text_edit.setText(defaults.watermark_text)
            self.watermark_font_edit.setText(defaults.watermark_font_path)
            self.watermark_text_size_spin.setValue(defaults.watermark_text_size)
            self.watermark_text_color_edit.setText(defaults.watermark_text_color)
            self.watermark_outline_check.setChecked(defaults.watermark_outline_enabled)
            self.watermark_outline_color_edit.setText(defaults.watermark_outline_color)
            self.watermark_outline_width_spin.setValue(defaults.watermark_outline_width)
            self.watermark_image_edit.setText(defaults.watermark_image_path)
            self.watermark_scale_spin.setValue(defaults.watermark_image_scale)
            self.watermark_trim_check.setChecked(defaults.watermark_trim_transparent)
            self.watermark_opacity_spin.setValue(defaults.watermark_opacity)
            self.watermark_rotation_spin.setValue(defaults.watermark_rotation)
            self.watermark_mode_combo.setCurrentText("Fixo")
            self._legacy_fixed_position = None
            self._legacy_intelligent_region = None
            self.watermark_position_combo.setCurrentText("Inferior direita")
            self.watermark_region_combo.setCurrentText("Inferior direita")
            self.watermark_allow_outside_region_check.setChecked(defaults.watermark_intelligent_allow_outside_region)
            self.watermark_snap_check.setChecked(defaults.watermark_snap_enabled)
            self.watermark_snap_tolerance_spin.setValue(defaults.watermark_snap_tolerance)
            self.watermark_margin_spin.setValue(defaults.watermark_margin)
            self.watermark_x_spin.setValue(defaults.watermark_custom_x)
            self.watermark_y_spin.setValue(defaults.watermark_custom_y)
            self.watermark_repeat_check.setChecked(defaults.watermark_repeat)
            self.watermark_spacing_spin.setValue(defaults.watermark_repeat_spacing)
            self.watermark_apply_combo.setCurrentIndex(0)
            self.watermark_range_start_spin.setValue(defaults.watermark_range_start)
            self.watermark_range_end_spin.setValue(defaults.watermark_range_end)
            self.watermark_range_interval_spin.setValue(defaults.watermark_range_interval)
            self.watermark_intelligent_margin_spin.setValue(defaults.watermark_intelligent_margin)
            self.watermark_consistent_check.setChecked(defaults.watermark_intelligent_consistent)
            self.watermark_show_analysis_check.setChecked(defaults.watermark_show_analysis)
        finally:
            self._applying_preset = False
            self._loading_project = False
        save_settings(self._settings_store, defaults)
        self.settings = defaults
        self._apply_settings_to_runtime()
        self._update_processing_controls()
        self._update_watermark_mode_controls()
        self._update_watermark_target_controls()
        if self._chapter:
            self._set_project_dirty("As configurações globais de processamento voltaram ao padrão.", "detector")
        self.statusBar().showMessage("Configurações padrão restauradas imediatamente; projetos e cache foram preservados.")

    def _restore_window_state(self) -> None:
        geometry = self._settings_store.value("window/geometry")
        if geometry is not None: self.restoreGeometry(geometry)
        main_state = self._settings_store.value("window/main_splitter")
        if main_state is not None: self.main_splitter.restoreState(main_state)
        comparison_state = self._settings_store.value("window/comparison_splitter")
        if comparison_state is not None: self.comparison_splitter.restoreState(comparison_state)
        last_view = self._settings_store.value("window/last_view")
        if last_view is not None:
            self.view_tabs.setCurrentIndex(max(0, min(self.view_tabs.count() - 1, int(last_view))))

    def _save_window_state(self) -> None:
        self._settings_store.setValue("window/geometry", self.saveGeometry())
        self._settings_store.setValue("window/main_splitter", self.main_splitter.saveState())
        self._settings_store.setValue("window/comparison_splitter", self.comparison_splitter.saveState())
        self._settings_store.setValue("window/last_view", self.view_tabs.currentIndex())

    def _run_in_worker(self, function: Callable[[ProgressCallback, CancellationToken], Any], on_success: Callable[[object], None]) -> None:
        if self._thread is not None:
            return
        self._worker = _WorkerThread(function, self)
        self._thread = self._worker
        self._worker.succeeded.connect(on_success)
        self._worker.failed.connect(self._show_worker_error)
        self._worker.cancelled.connect(self._on_worker_cancelled)
        self._worker.progress.connect(self._show_progress)
        self._thread.finished.connect(self._clear_worker)
        self._thread.finished.connect(self._thread.deleteLater)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.cancel_button.setEnabled(True)
        self._update_edit_buttons()
        self._thread.start()

    def _show_progress(self, percent: int, message: str) -> None:
        self.progress_bar.setValue(max(0, min(100, percent)))
        if self._analysis_queue.current:
            self.statusBar().showMessage(
                f"Capítulo {self._analysis_queue.current_ordinal} de {self._analysis_queue.total} · {message}"
            )
        else:
            self.statusBar().showMessage(message)

    def _cancel_active_operation(self) -> None:
        if self._worker:
            self._pending_export_request = None
            self._export_chapter_queue.clear()
            self._export_chapter_total = 0
            self._worker.cancellation.cancel()
            self.cancel_button.setEnabled(False)
            self.statusBar().showMessage("Cancelamento solicitado; finalizando com segurança…")

    def _show_worker_error(self, message: str) -> None:
        self._analysis_context = None
        self._pending_export_request = None
        self._close_after_export = False
        QMessageBox.critical(self, "Não foi possível concluir", message)
        self.statusBar().showMessage("Operação interrompida.")
        if self._online_import_completion is not None:
            self._pending_online_import_result = False
        if self._analysis_queue.current:
            chapter = self._chapter_by_id(self._analysis_queue.current)
            if chapter:
                chapter.state = ChapterState.FAILED
                chapter.error = message
                chapter.queue_position = None
                self._checkpoint_analysis_queue_document(chapter)
            self._analysis_queue.cancel_current()
            self._analysis_queue_advance_pending = True
            self._refresh_chapter_list()

    def _on_worker_cancelled(self) -> None:
        self._analysis_context = None
        self._pending_export_request = None
        self._close_after_export = False
        self.statusBar().showMessage("Operação cancelada com segurança.")
        if self._online_import_completion is not None:
            self._pending_online_import_result = False
        if self._analysis_queue.current:
            chapter = self._chapter_by_id(self._analysis_queue.current)
            if chapter:
                chapter.state = ChapterState.CANCELLED
                chapter.error = "Análise cancelada pelo usuário."
                chapter.queue_position = None
                self._checkpoint_analysis_queue_document(chapter)
            self._analysis_queue.cancel_current()
            self._analysis_queue_advance_pending = True
            self._refresh_chapter_list()

    def _background_operation_state(self) -> dict[str, object]:
        thread = self._thread
        worker = self._worker
        return {
            "thread_present": thread is not None,
            "thread_running": bool(thread is not None and thread.isRunning()),
            "worker_present": worker is not None,
            "cancellation_requested": bool(worker is not None and worker.cancellation._event.is_set()),
            "online_callback_pending": self._online_import_completion is not None,
            "online_result_pending": self._pending_online_import_result,
            "progress_visible": self.progress_bar.isVisible(),
            "progress_value": self.progress_bar.value(),
            "cancel_enabled": self.cancel_button.isEnabled(),
            "analyze_enabled": self.analyze_button.isEnabled(),
        }

    def _release_retired_background_objects(self, token: int) -> None:
        self._retired_background_objects.pop(token, None)

    def _clear_worker(self) -> None:
        logger.info("Operação de background terminou; estado antes da limpeza: %s", self._background_operation_state())
        completed_thread = self._thread
        completed_worker = self._worker
        if completed_thread is not None and completed_worker is not None:
            token = id(completed_thread)
            self._retired_background_objects[token] = completed_thread
            completed_thread.destroyed.connect(
                lambda _object=None, retired_token=token: self._release_retired_background_objects(retired_token)
            )
        self._thread = None
        self._worker = None
        self.progress_bar.hide()
        self.cancel_button.setEnabled(False)
        self._update_edit_buttons()
        online_result = self._pending_online_import_result
        self._pending_online_import_result = None
        if online_result is not None:
            self._finish_online_import(online_result)
        logger.info("Operação de background limpa; estado final: %s", self._background_operation_state())
        pending = self._pending_preview_segment
        self._pending_preview_segment = None
        pending_export = self._pending_export_request
        self._pending_export_request = None
        pending_reopen = self._pending_project_reopen
        self._pending_project_reopen = None
        pending_project = self._pending_project_materialization is not None
        pending_chapter_activation = self._pending_chapter_activation
        self._pending_chapter_activation = ""
        advance_analysis_queue = self._analysis_queue_advance_pending
        self._analysis_queue_advance_pending = False
        advance_export_queue = self._export_chapter_advance_pending
        self._export_chapter_advance_pending = False
        if self._close_when_idle:
            self._close_when_idle = False
            QTimer.singleShot(0, self.close)
        elif self._close_after_export:
            self._close_after_export = False
            QTimer.singleShot(0, self.close)
        elif pending_export is not None:
            QTimer.singleShot(0, lambda request=pending_export: self._start_export(*request))
        elif pending_reopen is not None:
            QTimer.singleShot(0, lambda request=pending_reopen: self._open_project_path(*request))
        elif pending_project:
            QTimer.singleShot(0, self._start_project_materialization)
        elif pending_chapter_activation:
            QTimer.singleShot(0, lambda chapter_id=pending_chapter_activation: self._activate_chapter(chapter_id))
        elif advance_analysis_queue:
            self._pending_preview_segment = pending
            QTimer.singleShot(0, self._start_next_analysis_queue_item)
        elif advance_export_queue:
            QTimer.singleShot(0, self._start_next_chapter_export)
        elif pending is not None and self._chapter:
            self._load_segment_preview(pending)

    def _close_unexported_results_choice(self) -> str:
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Resultados ainda não exportados")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setText("Há uma análise ou edição de cortes que ainda não foi exportada.")
        dialog.setInformativeText(
            "“Exportar e sair” cria as imagens finais na pasta configurada e fecha quando terminar. "
            f"Para continuar o trabalho depois, cancele e salve um projeto {PROJECT_SUFFIX}."
        )
        export_button = dialog.addButton("Exportar e sair", QMessageBox.ButtonRole.AcceptRole)
        discard_button = dialog.addButton("Fechar mesmo assim", QMessageBox.ButtonRole.DestructiveRole)
        dialog.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        dialog.exec()
        if dialog.clickedButton() is export_button:
            return "export"
        if dialog.clickedButton() is discard_button:
            return "discard"
        return "cancel"

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._worker:
            answer = QMessageBox.question(
                self, "Operação em andamento",
                "Há uma operação em andamento. Deseja solicitar o cancelamento seguro e fechar quando ela terminar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self._worker.cancellation.cancel()
            self._close_when_idle = True
            event.ignore()
            return
        if self._project_dirty and not self._confirm_project_transition():
            event.ignore()
            return
        if self._has_unexported_results:
            choice = self._close_unexported_results_choice()
            if choice == "export":
                if self._export(close_after_export=True):
                    event.ignore()
                    return
                event.ignore()
                return
            if choice != "discard":
                event.ignore()
                return
        self._save_window_state()
        recovery_path(self._project_path, self._project_session_id).unlink(missing_ok=True)
        self._semantic_analyzer.close()
        super().closeEvent(event)
