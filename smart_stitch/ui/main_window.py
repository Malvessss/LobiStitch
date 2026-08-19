from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import datetime
import logging
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QObject, QThread, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QColorDialog, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSpinBox, QSplitter,
    QStatusBar, QTabWidget, QVBoxLayout, QWidget,
)

from ..export import ExportReport, estimate_export_size, export_composition, export_cut_diagnostics
from ..image_io import load_image_items
from ..models import CutCandidate, CutStatus, ExportSettings, ImageItem, WatermarkPlacement, WatermarkSettings
from ..performance import PipelineMetrics, WorkingSetSampler
from ..project import (
    ProjectError, ProjectLoadResult, build_payload, cut_from_record, fingerprint_changed, load_project,
    newer_recoveries, payload_reference_path, placement_from_record, preserve_human_cuts, quick_fingerprint, recovery_path, relink_missing_sources, resolve_source_path, save_payload,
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
    create_settings_store, load_settings, save_settings,
)
from ..production import (
    PRODUCTION_PRESETS, WatermarkImageUnavailableError, apply_watermark, assess_resize,
    resize_quality_filter, validate_watermark_image, watermark_applies, watermark_bounds,
    resolved_watermark_placement,
)
from ..watermark_intelligence import PlacementDiagnostics, consistent_placements, suggest_placement
from ..version import DISPLAY_VERSION, GITHUB_ISSUES, GITHUB_REPOSITORY, PRODUCT_NAME
from ..stitcher import (
    CancellationToken, ChapterPlan, CutEditHistory, MaximumHeightOverrideRequired,
    OperationCancelled, OutputSegment, ProgressCallback, analyze_chapter_semantics,
    build_chapter_plan, plan_chapter_cuts, semantic_layout_indices,
)
from .chapter_view import VirtualChapterView
from .preview import PreviewWidget


logger = logging.getLogger(__name__)


class _Worker(QObject):
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    progress = Signal(int, str)
    finished = Signal()

    def __init__(self, function: Callable[[ProgressCallback, CancellationToken], Any]) -> None:
        super().__init__()
        self._function = function
        self.cancellation = CancellationToken()

    @Slot()
    def run(self) -> None:
        try:
            self.succeeded.emit(self._function(self.progress.emit, self.cancellation))
        except OperationCancelled:
            logger.info("Operação cancelada com segurança")
            self.cancelled.emit()
        except Exception as error:
            logger.exception("Falha em operação de background")
            self.failed.emit(str(error))
        finally:
            self.finished.emit()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{PRODUCT_NAME} — {DISPLAY_VERSION}")
        self.resize(1500, 900)
        self._chapter: ChapterPlan | None = None
        self._history: CutEditHistory | None = None
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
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
        self._pending_project_materialization: tuple[ProjectLoadResult, list[ImageItem], list[CutCandidate], list[WatermarkPlacement], bool] | None = None
        self._pending_project_reopen: tuple[Path, bool] | None = None
        self._analyzed_source_fingerprints: dict[Path, dict[str, int | str]] = {}
        self._pending_preserved_cuts: list[CutCandidate] = []
        self._pending_preserved_watermarks: dict[int, WatermarkPlacement] = {}
        self._preserve_human_decisions = False
        self._settings_store = create_settings_store()
        self.settings = load_settings(self._settings_store)
        self.settings.apply_runtime_environment()
        self._semantic_analyzer = default_semantic_analyzer(self.settings.use_cache)
        self._analyzer_configuration = self._current_analyzer_configuration()
        self._build_ui()
        self._build_project_menu()
        self._build_help_menu()
        self._build_review_shortcuts()
        self._apply_settings_to_runtime(rebuild_analyzer=False)
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(1800)
        self._autosave_timer.timeout.connect(self._perform_autosave)
        self._restore_window_state()
        self._bind_project_changes()
        self._update_window_title()
        QTimer.singleShot(0, self._offer_recovery)

    def _build_project_menu(self) -> None:
        menu = self.menuBar().addMenu("Arquivo")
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
        menu.addSeparator()
        restore_defaults = QAction("Restaurar configurações padrão…", self)
        restore_defaults.triggered.connect(self._restore_defaults)
        menu.addAction(restore_defaults)

    def _build_help_menu(self) -> None:
        menu = self.menuBar().addMenu("Ajuda")
        about = QAction(f"Sobre o {PRODUCT_NAME}…", self)
        about.triggered.connect(self._show_about)
        menu.addAction(about)

    def _show_about(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(f"Sobre o {PRODUCT_NAME}")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f"<b>{PRODUCT_NAME}</b><br>Versão {DISPLAY_VERSION}")
        box.setInformativeText(
            "Criado pela Lobizone Scan.<br><br>"
            "Aplicação Beta: revise os cortes antes de exportar.<br>"
            "Processamento e logs permanecem locais; nenhum arquivo é enviado automaticamente.<br><br>"
            "Licenças: consulte LICENSE e THIRD_PARTY_NOTICES no pacote."
        )
        repository = box.addButton("Abrir repositório", QMessageBox.ButtonRole.ActionRole)
        logs = box.addButton("Abrir pasta de logs", QMessageBox.ButtonRole.ActionRole)
        report = box.addButton("Reportar problema", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        clicked = box.clickedButton()
        if clicked is repository:
            QDesktopServices.openUrl(QUrl(GITHUB_REPOSITORY))
        elif clicked is logs:
            from ..diagnostics import log_directory

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_directory())))
        elif clicked is report:
            QDesktopServices.openUrl(QUrl(GITHUB_ISSUES))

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
        self.main_tabs = QTabWidget()
        self.main_tabs.addTab(self._build_production_tab(), "Produção")
        self.main_tabs.addTab(self._build_configuration_tab(), "Configurações")
        layout.addWidget(self.main_tabs)
        self._build_status_bar()

    def _build_status_bar(self) -> None:
        bar = QStatusBar()
        self.setStatusBar(bar)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedWidth(240)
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
        splitter.setSizes([260, 900, 360])
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter)
        return page

    def _build_sources_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        title = QLabel("Imagens de origem")
        title.setStyleSheet("font-weight: 600")
        layout.addWidget(title)
        self.image_list = QListWidget()
        self.image_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.image_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.image_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.image_list.model().rowsMoved.connect(self._invalidate_plan)
        self.image_list.currentRowChanged.connect(self._navigate_to_source)
        layout.addWidget(self.image_list)
        buttons = QHBoxLayout()
        for text, slot in (("Importar…", self._import_images), ("Remover", self._remove_selected), ("Limpar", self._clear_images)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        return panel

    def _build_visual_workspace(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.view_tabs = QTabWidget()

        self.original_view = VirtualChapterView()
        self.original_view.zoomChanged.connect(lambda value: self.zoom_label.setText(f"{value}%") if hasattr(self, "zoom_label") else None)
        self.original_view.visibleSourceChanged.connect(self._sync_source_selection)
        self.view_tabs.addTab(self.original_view, "Capítulo de produção")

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

        controls = QHBoxLayout()
        zoom_out = QPushButton("−")
        zoom_out.clicked.connect(self._zoom_out)
        zoom_reset = QPushButton("Ajustar largura")
        zoom_reset.clicked.connect(self._reset_zoom)
        zoom_in = QPushButton("+")
        zoom_in.clicked.connect(self._zoom_in)
        self.zoom_label = QLabel("100%")
        controls.addWidget(zoom_out)
        controls.addWidget(zoom_reset)
        controls.addWidget(zoom_in)
        controls.addWidget(self.zoom_label)
        controls.addStretch()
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
            controls.addWidget(checkbox)
        controls.addWidget(QLabel("Roda: rolar · Ctrl + roda: zoom"))
        layout.addLayout(controls)
        return panel

    def _build_workflow_panel(self) -> QWidget:
        self.workflow_scroll = QScrollArea()
        self.workflow_scroll.setWidgetResizable(True)
        self.workflow_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.workflow_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        panel = QWidget()
        panel.setMinimumWidth(340)
        layout = QVBoxLayout(panel)
        setup = QGroupBox("1. Preparar e analisar")
        form = QFormLayout(setup)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(0, 20000)
        self.width_spin.setSpecialValueText("Manter larguras")
        self.width_spin.setValue(self.settings.default_output_width)
        self.maximum_height_spin = QSpinBox()
        self.maximum_height_spin.setRange(64, 100000)
        self.maximum_height_spin.setValue(self.settings.default_height)
        self.window_spin = QSpinBox()
        self.window_spin.setRange(1, 40)
        self.window_spin.setValue(self.settings.search_window_percent)
        self.strict_limit_check = QCheckBox("Não ultrapassar automaticamente")
        self.strict_limit_check.setChecked(self.settings.strict_height)
        self.upscale_check = QCheckBox("Permitir ampliar imagens menores")
        self.upscale_check.setChecked(self.settings.allow_upscale)
        self.resize_quality_combo = QComboBox()
        self.resize_quality_combo.addItems(["Rápida", "Padrão", "Alta"])
        self.resize_quality_combo.setCurrentText(self.settings.resize_quality)
        form.addRow("Largura final", self.width_spin)
        form.addRow("Qualidade do resize", self.resize_quality_combo)
        form.addRow("Altura máxima", self.maximum_height_spin)
        form.addRow("Janela (%)", self.window_spin)
        form.addRow(self.strict_limit_check)
        form.addRow(self.upscale_check)
        layout.addWidget(setup)
        self.analyze_button = QPushButton("Analisar capítulo")
        self.analyze_button.clicked.connect(self._analyze)
        layout.addWidget(self.analyze_button)

        outputs = QGroupBox("2. Revisar saídas")
        # This group contains a fixed-height segment list plus two action rows.
        # Keep the controls in the natural layout flow; the enclosing workflow
        # scroll area handles short application windows.
        outputs.setMinimumHeight(480)
        outputs_layout = QVBoxLayout(outputs)
        self.review_summary_label = QLabel("Analise o capítulo para ver o resumo de revisão.")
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
        self.segment_list.currentRowChanged.connect(self._select_segment)
        self.segment_list.setMinimumHeight(240)
        outputs_layout.addWidget(self.segment_list)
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
        self.accept_review_button.setToolTip(
            "Aceita uma sugestão automática incerta sem mover a linha do corte."
        )
        self.accept_review_button.clicked.connect(self._accept_selected_cut)
        self.edit_review_button = QPushButton("Editar")
        self.edit_review_button.setToolTip("Abre a edição manual do corte selecionado.")
        self.edit_review_button.clicked.connect(self._edit_current_review)
        self.next_review_button = QPushButton("Aprovar e próxima →")
        self.next_review_button.setToolTip(
            "Marca a pendência atual como aceita e avança. Risco alto ainda exige confirmação."
        )
        self.next_review_button.clicked.connect(self._approve_current_and_next)
        self.high_risk_button = QPushButton("Risco alto")
        self.high_risk_button.clicked.connect(self._go_to_high_risk)
        review_actions.addWidget(self.previous_review_button, 0, 0)
        review_actions.addWidget(self.accept_review_button, 0, 1)
        review_actions.addWidget(self.next_review_button, 0, 2)
        review_actions.addWidget(self.edit_review_button, 1, 0, 1, 2)
        review_actions.addWidget(self.high_risk_button, 1, 2)
        outputs_layout.addLayout(review_actions)
        layout.addWidget(outputs)

        editor = QGroupBox("3. Editar corte global")
        editor_layout = QVBoxLayout(editor)
        self.cut_safety_label = QLabel("Selecione uma saída com corte.")
        self.cut_safety_label.setWordWrap(True)
        editor_layout.addWidget(self.cut_safety_label)
        position_row = QHBoxLayout()
        self.manual_y_spin = QSpinBox()
        self.manual_y_spin.setRange(1, 1_000_000)
        self.apply_manual_button = QPushButton("Aplicar")
        self.apply_manual_button.clicked.connect(self._apply_manual_spin)
        position_row.addWidget(QLabel("Y global"))
        position_row.addWidget(self.manual_y_spin)
        position_row.addWidget(self.apply_manual_button)
        editor_layout.addLayout(position_row)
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
        editor_layout.addLayout(history_row)
        layout.addWidget(editor)

        details = QGroupBox("Diagnóstico detalhado")
        details.setCheckable(True)
        details.setChecked(False)
        details_layout = QVBoxLayout(details)
        self.cut_diagnostic_label = QLabel("Selecione um corte.")
        self.cut_diagnostic_label.setWordWrap(True)
        self.cut_diagnostic_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        details_layout.addWidget(self.cut_diagnostic_label)
        layout.addWidget(details)

        export_group = QGroupBox("4. Exportar")
        export_layout = QVBoxLayout(export_group)
        directory_row = QHBoxLayout()
        self.output_directory = QLineEdit(self.settings.output_directory)
        browse = QPushButton("Pasta…")
        browse.clicked.connect(self._select_output_directory)
        directory_row.addWidget(self.output_directory)
        directory_row.addWidget(browse)
        export_layout.addLayout(directory_row)
        self.size_estimate_label = QLabel("Tamanho estimado: ainda não calculado")
        self.estimate_button = QPushButton("Estimar tamanho")
        self.estimate_button.setToolTip("Usa uma pequena amostra; não executa análise semântica.")
        self.estimate_button.clicked.connect(self._estimate_export_size)
        export_layout.addWidget(self.size_estimate_label)
        export_layout.addWidget(self.estimate_button)
        self.export_button = QPushButton("Exportar resultados")
        self.export_button.clicked.connect(self._export)
        self.diagnostics_button = QPushButton("Exportar diagnóstico CSV…")
        self.diagnostics_button.clicked.connect(self._export_diagnostics)
        export_layout.addWidget(self.export_button)
        export_layout.addWidget(self.diagnostics_button)
        layout.addWidget(export_group)
        layout.addStretch()
        self._update_edit_buttons()
        self.workflow_scroll.setWidget(panel)
        return self.workflow_scroll

    def _build_configuration_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)

        processing = QGroupBox("Processamento")
        form = QFormLayout(processing)
        self.profile_combo = QComboBox()
        self.profile_combo.addItems([profile.value for profile in ProcessingProfile])
        self.profile_combo.setCurrentText(self.settings.profile.value)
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
        form.addRow("Perfil", self.profile_combo)
        form.addRow(self.cache_check)
        form.addRow("Máximo de threads", self.threads_spin)
        form.addRow("Análise semântica", self.scope_combo)
        form.addRow("Fontes vizinhas antecipadas", self.prefetch_spin)
        form.addRow("Resolução dos detectores", self.resolution_combo)
        self.profile_help = QLabel()
        self.profile_help.setWordWrap(True)
        form.addRow(self.profile_help)
        clear_button = QPushButton("Limpar cache")
        clear_button.clicked.connect(self._clear_cache)
        cache_files, cache_bytes = semantic_cache_size()
        self.cache_size_label = QLabel(f"Cache atual: {cache_files} arquivo(s), {cache_bytes / (1024 * 1024):.1f} MB")
        form.addRow(self.cache_size_label)
        form.addRow(clear_button)
        layout.addWidget(processing)

        advanced = QGroupBox("Processamento avançado")
        advanced.setCheckable(True)
        advanced.setChecked(False)
        advanced_form = QFormLayout(advanced)
        self.ctd_size_spin = QSpinBox()
        self.ctd_size_spin.setRange(1024, 1024)
        self.ctd_size_spin.setValue(1024)
        self.ctd_size_spin.setToolTip("O checkpoint CTD ONNX oficial deste runtime possui entrada fixa em 1024.")
        self.balloon_size_spin = QSpinBox()
        self.balloon_size_spin.setRange(640, 2560)
        self.balloon_size_spin.setSingleStep(160)
        self.balloon_size_spin.setValue(self.settings.balloon_input_size)
        self.device_combo = QComboBox()
        self.device_combo.setEditable(True)
        self.device_combo.addItems(["cpu", "cuda:0"])
        self.device_combo.setCurrentText(self.settings.detector_device)
        advanced_form.addRow("Entrada CTD", self.ctd_size_spin)
        advanced_form.addRow("Entrada de balões", self.balloon_size_spin)
        advanced_form.addRow("Dispositivo", self.device_combo)
        layout.addWidget(advanced)
        self.profile_combo.currentTextChanged.connect(self._update_processing_controls)
        self.resolution_combo.currentTextChanged.connect(self._update_processing_controls)
        self._update_processing_controls()

        cutting = QGroupBox("Corte inteligente")
        cut_form = QFormLayout(cutting)
        self.config_height_spin = QSpinBox()
        self.config_height_spin.setRange(64, 100000)
        self.config_height_spin.setValue(self.settings.default_height)
        self.config_window_spin = QSpinBox()
        self.config_window_spin.setRange(1, 40)
        self.config_window_spin.setValue(self.settings.search_window_percent)
        self.config_strict_check = QCheckBox("Respeitar altura máxima automaticamente")
        self.config_strict_check.setChecked(self.settings.strict_height)
        self.margin_spin = QSpinBox()
        self.margin_spin.setRange(0, 64)
        self.margin_spin.setValue(self.settings.safety_margin)
        self.override_combo = QComboBox()
        self.override_combo.addItems(["Confirmar", "Bloquear"])
        self.override_combo.setCurrentText(self.settings.manual_override_policy)
        self.unsafe_combo = QComboBox()
        self.unsafe_combo.addItem("Exigir revisão manual")
        cut_form.addRow("Altura padrão", self.config_height_spin)
        cut_form.addRow("Janela padrão (%)", self.config_window_spin)
        cut_form.addRow(self.config_strict_check)
        cut_form.addRow("Margem de balão (px)", self.margin_spin)
        cut_form.addRow("Sem corte seguro", self.unsafe_combo)
        cut_form.addRow("Override manual", self.override_combo)
        layout.addWidget(cutting)

        review = QGroupBox("Revisão e exportação")
        review_form = QFormLayout(review)
        self.review_policy_combo = QComboBox()
        self.review_policy_combo.addItems([policy.value for policy in ReviewExportPolicy])
        self.review_policy_combo.setCurrentText(self.settings.review_export_policy)
        self.auto_advance_review_check = QCheckBox("Avançar automaticamente após aceitar")
        self.auto_advance_review_check.setChecked(self.settings.auto_advance_review)
        review_help = QLabel(
            "Seguir perfil: Econômico admite apenas incerteza baixa com confirmação; "
            "Equilibrado confirma uma vez; Preciso exige revisão individual. Risco alto sempre bloqueia."
        )
        review_help.setWordWrap(True)
        review_form.addRow("Cortes incertos", self.review_policy_combo)
        review_form.addRow(self.auto_advance_review_check)
        review_form.addRow(review_help)
        layout.addWidget(review)

        visualization = QGroupBox("Visualização")
        view_form = QFormLayout(visualization)
        self.default_zoom_spin = QSpinBox()
        self.default_zoom_spin.setRange(25, 400)
        self.default_zoom_spin.setValue(self.settings.default_zoom)
        self.initial_view_combo = QComboBox()
        self.initial_view_combo.addItems(["Original", "Saídas", "Comparação"])
        self.initial_view_combo.setCurrentText(self.settings.initial_view)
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
        view_form.addRow(QLabel("Roda do mouse rola o conteúdo; Ctrl + roda altera o zoom."))
        layout.addWidget(visualization)

        production = QGroupBox("Produção")
        production_form = QFormLayout(production)
        self.production_preset_combo = QComboBox()
        self.production_preset_combo.addItems(["Personalizado", "Alta qualidade", "Compacto", "Lossless"])
        self.production_preset_combo.setCurrentText(self.settings.production_preset)
        self.production_preset_combo.currentTextChanged.connect(self._apply_production_preset)
        self.config_width_spin = QSpinBox()
        self.config_width_spin.setRange(0, 20000)
        self.config_width_spin.setSpecialValueText("Manter larguras")
        self.config_width_spin.setValue(self.settings.default_output_width)
        self.config_upscale_check = QCheckBox("Permitir upscale")
        self.config_upscale_check.setChecked(self.settings.allow_upscale)
        self.config_resize_quality_combo = QComboBox()
        self.config_resize_quality_combo.addItems(["Rápida", "Padrão", "Alta"])
        self.config_resize_quality_combo.setCurrentText(self.settings.resize_quality)
        self.config_resize_filter_combo = QComboBox()
        self.config_resize_filter_combo.addItems(["lanczos", "bicubic", "bilinear", "nearest"])
        self.config_resize_filter_combo.setCurrentText(self.settings.resize_filter)
        production_form.addRow("Preset", self.production_preset_combo)
        production_form.addRow("Largura padrão", self.config_width_spin)
        production_form.addRow(self.config_upscale_check)
        production_form.addRow("Qualidade", self.config_resize_quality_combo)
        production_form.addRow("Filtro avançado", self.config_resize_filter_combo)
        production_form.addRow(QLabel("Largura/resize entram no plano antes dos cortes. Para um capítulo já analisado, aplique numa nova análise."))
        layout.addWidget(production)

        export = QGroupBox("Exportação")
        export_form = QFormLayout(export)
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
        self.name_pattern_edit = QLineEdit(self.settings.name_pattern)
        self.existing_combo = QComboBox()
        self.existing_combo.addItems(["Incrementar", "Falhar"])
        self.existing_combo.setCurrentText(self.settings.existing_policy)
        config_directory_row = QHBoxLayout()
        self.config_output_directory = QLineEdit(self.settings.output_directory)
        config_browse = QPushButton("Pasta…")
        config_browse.clicked.connect(self._select_config_output_directory)
        config_directory_row.addWidget(self.config_output_directory)
        config_directory_row.addWidget(config_browse)
        export_form.addRow("Formato padrão", self.format_combo)
        export_form.addRow("Preset JPG/WEBP", self.quality_preset_combo)
        export_form.addRow("Qualidade JPG/WEBP (1–100)", self.quality_spin)
        export_form.addRow("Compressão PNG (sem perda)", self.compression_spin)
        export_form.addRow(self.webp_lossless_check)
        export_form.addRow(self.png_optimize_check)
        export_form.addRow("Nome ({index})", self.name_pattern_edit)
        export_form.addRow("Arquivo existente", self.existing_combo)
        export_form.addRow("Pasta padrão", config_directory_row)
        layout.addWidget(export)

        watermark = QGroupBox("Marca d'água")
        watermark.setCheckable(True)
        watermark.setChecked(self.settings.watermark_enabled)
        self.watermark_enabled_group = watermark
        watermark_form = QFormLayout(watermark)
        self.watermark_kind_combo = QComboBox()
        self.watermark_kind_combo.addItems(["Texto", "Imagem"])
        self.watermark_kind_combo.setCurrentText("Imagem" if self.settings.watermark_kind == "image" else "Texto")
        self.watermark_text_edit = QLineEdit(self.settings.watermark_text)
        self.watermark_text_color_edit = QLineEdit(self.settings.watermark_text_color)
        text_color_button = QPushButton("Cor…")
        text_color_button.clicked.connect(lambda: self._choose_watermark_color(self.watermark_text_color_edit, "Cor do texto"))
        text_color_row = QHBoxLayout(); text_color_row.addWidget(self.watermark_text_color_edit); text_color_row.addWidget(text_color_button)
        self.watermark_font_edit = QLineEdit(self.settings.watermark_font_path)
        font_browse = QPushButton("Fonte…")
        font_browse.clicked.connect(self._select_watermark_font)
        font_row = QHBoxLayout(); font_row.addWidget(self.watermark_font_edit); font_row.addWidget(font_browse)
        self.watermark_text_size_spin = QSpinBox(); self.watermark_text_size_spin.setRange(8, 512); self.watermark_text_size_spin.setValue(self.settings.watermark_text_size)
        self.watermark_outline_check = QCheckBox("Contorno")
        self.watermark_outline_check.setChecked(self.settings.watermark_outline_enabled)
        self.watermark_outline_color_edit = QLineEdit(self.settings.watermark_outline_color)
        outline_color_button = QPushButton("Cor…")
        outline_color_button.clicked.connect(lambda: self._choose_watermark_color(self.watermark_outline_color_edit, "Cor do contorno"))
        outline_color_row = QHBoxLayout(); outline_color_row.addWidget(self.watermark_outline_color_edit); outline_color_row.addWidget(outline_color_button)
        self.watermark_outline_width_spin = QSpinBox(); self.watermark_outline_width_spin.setRange(0, 32); self.watermark_outline_width_spin.setValue(self.settings.watermark_outline_width)
        self.watermark_image_edit = QLineEdit(self.settings.watermark_image_path)
        image_browse = QPushButton("Imagem…")
        image_browse.clicked.connect(self._select_watermark_image)
        image_row = QHBoxLayout(); image_row.addWidget(self.watermark_image_edit); image_row.addWidget(image_browse)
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
        self.watermark_position_combo.addItems(["Superior esquerda", "Superior direita", "Inferior esquerda", "Inferior direita", "Centro"])
        self.watermark_position_combo.setCurrentText({"top_left": "Superior esquerda", "top_right": "Superior direita", "bottom_left": "Inferior esquerda", "bottom_right": "Inferior direita", "center": "Centro"}.get(legacy_position, "Inferior direita"))
        self.watermark_region_combo = QComboBox()
        self.watermark_region_combo.addItems(["Superior esquerda", "Superior direita", "Inferior esquerda", "Inferior direita", "Esquerda", "Direita", "Livre"])
        self.watermark_region_combo.setCurrentText({"top_left": "Superior esquerda", "top_right": "Superior direita", "bottom_left": "Inferior esquerda", "bottom_right": "Inferior direita", "left": "Esquerda", "right": "Direita", "free": "Livre"}.get(self.settings.watermark_intelligent_region, "Inferior direita"))
        self.watermark_allow_outside_region_check = QCheckBox("Permitir fallback fora da região")
        self.watermark_allow_outside_region_check.setChecked(self.settings.watermark_intelligent_allow_outside_region)
        self.watermark_snap_check = QCheckBox("Snap suave nas bordas/cantos")
        self.watermark_snap_check.setChecked(self.settings.watermark_snap_enabled)
        self.watermark_snap_tolerance_spin = QSpinBox(); self.watermark_snap_tolerance_spin.setRange(1, 32); self.watermark_snap_tolerance_spin.setValue(self.settings.watermark_snap_tolerance)
        self.watermark_margin_spin = QSpinBox(); self.watermark_margin_spin.setRange(0, 1000); self.watermark_margin_spin.setValue(self.settings.watermark_margin)
        self.watermark_x_spin = QSpinBox(); self.watermark_x_spin.setRange(0, 100); self.watermark_x_spin.setValue(self.settings.watermark_custom_x)
        self.watermark_y_spin = QSpinBox(); self.watermark_y_spin.setRange(0, 100); self.watermark_y_spin.setValue(self.settings.watermark_custom_y)
        custom_row = QHBoxLayout(); custom_row.addWidget(QLabel("X%")); custom_row.addWidget(self.watermark_x_spin); custom_row.addWidget(QLabel("Y%")); custom_row.addWidget(self.watermark_y_spin)
        self.watermark_repeat_check = QCheckBox("Repetir")
        self.watermark_repeat_check.setChecked(self.settings.watermark_repeat)
        self.watermark_spacing_spin = QSpinBox(); self.watermark_spacing_spin.setRange(1, 3000); self.watermark_spacing_spin.setValue(self.settings.watermark_repeat_spacing)
        self.watermark_apply_combo = QComboBox(); self.watermark_apply_combo.addItems(["Todas as saídas", "Saídas selecionadas"])
        self.watermark_apply_combo.setCurrentIndex(0 if self.settings.watermark_apply_to == "all" else 1)
        self.watermark_output_list = QListWidget(); self.watermark_output_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection); self.watermark_output_list.setMaximumHeight(100)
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
        watermark_form.addRow("Distância de proteção (px)", self.watermark_intelligent_margin_spin)
        watermark_form.addRow(self.watermark_consistent_check)
        watermark_form.addRow(self.watermark_show_analysis_check)
        watermark_form.addRow(self.recalculate_watermark_button)
        watermark_form.addRow(self.watermark_manual_button)
        watermark_form.addRow(self.watermark_restore_button)
        watermark_form.addRow(self.watermark_undo_button)
        watermark_form.addRow(self.watermark_redo_button)
        watermark_form.addRow(self.watermark_diagnostic_label)
        layout.addWidget(watermark)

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
            self.watermark_spacing_spin, self.watermark_apply_combo, self.watermark_intelligent_margin_spin,
            self.watermark_consistent_check, self.watermark_show_analysis_check,
        ):
            signal = getattr(control, "valueChanged", None) or getattr(control, "textChanged", None) or getattr(control, "currentTextChanged", None) or getattr(control, "toggled", None)
            if signal is not None:
                signal.connect(self._refresh_production_preview)
        self.watermark_output_list.itemSelectionChanged.connect(self._refresh_production_preview)
        self.watermark_mode_combo.currentTextChanged.connect(self._update_watermark_mode_controls)
        self._update_watermark_mode_controls()

        apply_button = QPushButton("Aplicar configurações")
        apply_button.clicked.connect(self._save_configuration)
        layout.addWidget(apply_button)
        layout.addStretch()
        scroll.setWidget(content)
        return scroll

    def _items(self) -> list[ImageItem]:
        return [self.image_list.item(index).data(Qt.ItemDataRole.UserRole) for index in range(self.image_list.count())]

    def _add_items(self, items: list[ImageItem]) -> None:
        existing = {item.path for item in self._items()}
        for image_item in items:
            if image_item.path in existing:
                continue
            item = QListWidgetItem(f"{image_item.name}\n{image_item.width} × {image_item.height} · {image_item.image_format}")
            item.setData(Qt.ItemDataRole.UserRole, image_item)
            item.setToolTip(str(image_item.path))
            self.image_list.addItem(item)

    def _import_images(self) -> None:
        initial = str(self._settings_store.value("paths/last_source_directory", ""))
        paths, _ = QFileDialog.getOpenFileNames(self, "Importar imagens", initial, "Imagens (*.png *.jpg *.jpeg *.webp)")
        if paths:
            self._settings_store.setValue("paths/last_source_directory", str(Path(paths[0]).parent))
            self._run_in_worker(lambda _report, _cancel: load_image_items(paths), self._finish_import)

    def _finish_import(self, result: object) -> None:
        items, errors = result  # type: ignore[misc]
        self._add_items(items)
        self._invalidate_plan()
        source_directory = items[0].path.parent if items else None
        if source_directory is not None:
            self.output_directory.setText(str(source_directory))
        if errors:
            QMessageBox.warning(self, "Alguns arquivos foram ignorados", "\n".join(errors))
        suffix = f" · saída: {source_directory}" if source_directory is not None else ""
        self.statusBar().showMessage(f"{len(items)} imagem(ns) importada(s){suffix}.")

    def _remove_selected(self) -> None:
        row = self.image_list.currentRow()
        if row >= 0:
            self.image_list.takeItem(row)
            self._invalidate_plan()

    def _clear_images(self) -> None:
        self.image_list.clear()
        self._invalidate_plan()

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
        self._update_edit_buttons()
        if self.image_list.count():
            self.statusBar().showMessage("A origem mudou; analise o capítulo novamente.")
        self._set_project_dirty("As fontes ou sua ordem mudaram.", "sources")

    def _analyze(self) -> None:
        items = self._items()
        if not items:
            QMessageBox.information(self, "Sem imagens", "Importe imagens antes de analisar.")
            return
        old_chapter = self._chapter
        self._pending_preserved_cuts = list(old_chapter.cuts) if old_chapter else []
        self._pending_preserved_watermarks = {index: placement for index, placement in self._watermark_placements.items() if placement.manual}
        self._preserve_human_decisions = old_chapter is not None and self._invalidation.level < InvalidationLevel.GEOMETRY
        self._save_configuration(show_message=False)
        target_width = self.width_spin.value() or None
        assessment = assess_resize([item.width for item in items], target_width or 0)
        if assessment is not None and assessment.extreme and not self._confirm_extreme_resize(assessment.reason):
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
                    chapter = build_chapter_plan(
                        items, target_width, upscale, lambda p, m: report(round(p * .875), m), cancellation,
                        resize_filter_name=resize_filter_name,
                    )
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
        new_chapter.cuts, _preserved = preserve_human_cuts(
            self._pending_preserved_cuts, new_chapter.cuts, new_chapter.total_height,
            self._preserve_human_decisions,
        )
        self._chapter = new_chapter
        restored_watermarks: dict[int, WatermarkPlacement] = {}
        for index, placement in self._pending_preserved_watermarks.items():
            if index < new_chapter.segment_count:
                segment = new_chapter.segments()[index]
                restored_watermarks[index] = replace(
                    placement,
                    x=max(0, min(max(0, new_chapter.width - placement.width), placement.x)),
                    y=max(0, min(max(0, segment.height - placement.height), placement.y)),
                )
        self._watermark_placements = restored_watermarks
        self._watermark_diagnostics = {index: PlacementDiagnostics(value) for index, value in restored_watermarks.items()}
        self._pending_preserved_cuts = []
        self._pending_preserved_watermarks = {}
        self._preserve_human_decisions = False
        self._analyzed_source_fingerprints = {item.path: quick_fingerprint(item.path) for item in self._items() if item.path.is_file()}
        self._invalidation.clear()
        self._set_project_dirty("A análise do capítulo foi atualizada.", "watermark_style")
        self._history = CutEditHistory(self._chapter)
        self._has_unexported_results = True
        self.original_view.set_chapter(self._chapter)
        self.comparison_original.set_chapter(self._chapter)
        self.original_view.set_zoom_percent(self.settings.default_zoom)
        self.comparison_original.set_zoom_percent(self.settings.default_zoom)
        self._apply_layer_visibility()
        self._refresh_outputs()
        if self.segment_list.count():
            self.segment_list.setCurrentRow(0)
        mode = {"Original": 0, "Saídas": 1, "Comparação": 2}.get(self.settings.initial_view, 2)
        self.view_tabs.setCurrentIndex(mode)
        review = summarize_review(self._chapter.cuts).pending
        performance = self._chapter.performance_metrics
        analyzed = int(performance.get("selected_sources", len(self._chapter.semantic_analyzed_layouts))) if performance else len(self._chapter.semantic_analyzed_layouts)
        semantic_runs = int(performance.get("semantic", {}).get("analyzed_sources", analyzed)) if performance else analyzed  # type: ignore[union-attr]
        total = float(performance.get("stage_seconds", {}).get("total", 0.0)) if performance else 0.0  # type: ignore[union-attr]
        cache_hits = int(performance.get("semantic", {}).get("cache_hits", 0)) if performance else 0  # type: ignore[union-attr]
        self.statusBar().showMessage(
            f"Análise pronta em {total:.1f}s: {self._chapter.segment_count} saídas · "
            f"{semantic_runs} análise(s) semântica(s) em {analyzed}/{len(self._chapter.layouts)} fontes · "
            f"{cache_hits} acertos de cache · {review} para revisar."
            + (
                f" Largura solicitada {self._chapter.requested_target_width}px limitada a "
                f"{self._chapter.effective_target_width}px porque upscale está desativado."
                if self._chapter.requested_target_width and self._chapter.effective_target_width != self._chapter.requested_target_width
                else ""
            )
        )

    def _refresh_outputs(self, *_args: object) -> None:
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
            labels = {
                CutStatus.SAFE: "Seguro", CutStatus.SAFE_SHIFTED: "Seguro",
                CutStatus.UNCERTAIN: "Revisar", CutStatus.REVIEWED_ACCEPTED: "Aceito",
                CutStatus.HIGH_RISK: "Risco alto", CutStatus.MANUAL: "Manual", CutStatus.ERROR: "Erro",
                CutStatus.NEEDS_REVIEW_NO_SAFE_LINE: "Revisar",
                CutStatus.NEEDS_REVIEW_LOW_CONFIDENCE: "Revisar",
            }
            selected_filter = ReviewFilter(self.review_filter_combo.currentText())
            summary = summarize_review(self._chapter.cuts)
            accepted_high = (
                f" · {summary.reviewed_accepted_high} aceito(s) com risco confirmado"
                if summary.reviewed_accepted_high else ""
            )
            self.review_summary_label.setText(
                f"{summary.safe} seguros · {summary.uncertain} incertos · "
                f"{summary.reviewed_accepted} aceitos · {summary.manual} manuais · "
                f"{summary.high_risk} de risco alto{accepted_high}"
            )
            for segment in self._chapter.segments():
                cut = segment.ending_cut
                if cut is None and selected_filter is not ReviewFilter.ALL:
                    continue
                if cut is not None and not matches_filter(cut, selected_filter):
                    continue
                state = (
                    "Final" if cut is None else
                    "Aceito com risco alto" if cut.status is CutStatus.REVIEWED_ACCEPTED and cut.review_level == "high"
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
                state = "Aceito com risco alto" if cut.status is CutStatus.REVIEWED_ACCEPTED and cut.review_level == "high" else labels[cut.status]
                self.cut_combo.addItem(f"Corte {index + 1:03d} · y={cut.suggested_y:,} · {state}", index)
            for segment in self._chapter.segments():
                item = QListWidgetItem(f"Saída {segment.index + 1:03d}")
                item.setData(Qt.ItemDataRole.UserRole, segment.index)
                self.watermark_output_list.addItem(item)
                if segment.index in self._watermark_selected_outputs:
                    item.setSelected(True)
        self.watermark_output_list.blockSignals(False)
        self.cut_combo.blockSignals(False)
        self.segment_list.blockSignals(False)
        if selected is not None:
            self._select_segment_index(int(selected), load_preview=False)
        self._update_edit_buttons()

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
            self.cut_combo.blockSignals(True)
            self.cut_combo.setCurrentIndex(segment_index)
            self.cut_combo.blockSignals(False)
            self._show_cut(segment_index)
        else:
            self.cut_combo.setCurrentIndex(-1)
            self.cut_diagnostic_label.setText("A última saída termina no fim do capítulo.")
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
        self.cut_safety_label.setText("Arraste a linha no preview. Verde: livre · amarelo: risco · vermelho: proteção rígida.")
        self._update_edit_buttons()

    def _load_segment_preview(self, index: int) -> None:
        if not self._chapter:
            return
        if self._thread is not None:
            self._pending_preview_segment = index
            return
        chapter = self._chapter
        segments = chapter.segments()
        if not 0 <= index < len(segments):
            return
        segment = segments[index]
        context = min(1200, max(256, self.maximum_height_spin.value() // 4))
        render_start = segment.start_y
        render_end = min(chapter.total_height, segment.end_y + (context if segment.ending_cut else 0))
        watermark = self._resolve_missing_watermark(self._watermark_settings())
        if watermark is None:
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
            placement = self._watermark_placements.get(index) or resolved_watermark_placement((chapter.width, segment.height), watermark, index)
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
        if hasattr(self, "analyze_button"):
            self.analyze_button.setEnabled(has_sources and self._thread is None)
        for name in ("estimate_button", "export_button", "diagnostics_button"):
            if hasattr(self, name):
                getattr(self, name).setEnabled(has_chapter and self._thread is None)
        if hasattr(self, "apply_manual_button"):
            self.apply_manual_button.setEnabled(has_cut)
            self.restore_button.setEnabled(has_cut)
            self.undo_button.setEnabled(bool(self._history and self._history.can_undo))
            self.redo_button.setEnabled(bool(self._history and self._history.can_redo))
        if hasattr(self, "accept_review_button"):
            index = self._selected_cut_index()
            can_accept = bool(
                self._chapter and index is not None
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
        if not hasattr(self, "resolution_combo"):
            return
        manual = self.resolution_combo.currentText() == ResolutionMode.MANUAL.value
        self.ctd_size_spin.setEnabled(manual)
        self.balloon_size_spin.setEnabled(manual)
        profile = ProcessingProfile(self.profile_combo.currentText())
        descriptions = {
            ProcessingProfile.ECONOMY: (
                "Hardware modesto: 1 thread, somente fontes próximas aos cortes, sem antecipação; "
                "balões em 960 com escalada conservadora para 1600 quando houver ambiguidade."
            ),
            ProcessingProfile.BALANCED: (
                "Recomendado: até 4 threads, análise próxima aos cortes, antecipação configurável; "
                "balões em 1280 com escalada seletiva para 1600."
            ),
            ProcessingProfile.PRECISE: (
                "Cobertura máxima: capítulo inteiro, resolução validada de 1600 para balões e maior custo de CPU/RAM."
            ),
        }
        self.profile_help.setText(descriptions[profile])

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

    def _watermark_settings(self) -> WatermarkSettings:
        positions = {
            "Superior esquerda": "top_left", "Superior direita": "top_right",
            "Inferior esquerda": "bottom_left", "Inferior direita": "bottom_right",
            "Centro": "center",
        }
        mode = self.watermark_mode_combo.currentText()
        position = "intelligent" if mode == "Inteligente" else "custom" if mode == "Personalizado" else positions[self.watermark_position_combo.currentText()]
        regions = {
            "Superior esquerda": "top_left", "Superior direita": "top_right",
            "Inferior esquerda": "bottom_left", "Inferior direita": "bottom_right",
            "Esquerda": "left", "Direita": "right", "Livre": "free",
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
            apply_to="all" if self.watermark_apply_combo.currentIndex() == 0 else "selected",
            selected_outputs=self._selected_watermark_output_indexes(),
            intelligent_safety_margin=self.watermark_intelligent_margin_spin.value(),
            intelligent_consistent=self.watermark_consistent_check.isChecked(),
            intelligent_region=regions[self.watermark_region_combo.currentText()],
            intelligent_allow_outside_region=self.watermark_allow_outside_region_check.isChecked(),
            snap_enabled=self.watermark_snap_check.isChecked(), snap_tolerance=self.watermark_snap_tolerance_spin.value(),
            placements=tuple(self._watermark_placements.values()),
        )

    def _export_settings(self) -> ExportSettings:
        return ExportSettings(
            self.format_combo.currentText(), self.quality_spin.value(), self.compression_spin.value(),
            self.name_pattern_edit.text().strip() or "smart_stitch_{index:03d}",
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
        if settings.apply_to == "selected":
            return list(settings.selected_outputs)
        return list(range(self._chapter.segment_count))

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
        width, height = watermark_bounds(settings)
        x = round((self._chapter.width - width) * self.watermark_x_spin.value() / 100)
        y = round((segment.height - height) * self.watermark_y_spin.value() / 100)
        self._set_manual_watermark_placement(index, max(0, x), max(0, y), width, height)

    def _set_manual_watermark_placement(self, index: int, x: int, y: int, width: int, height: int) -> None:
        previous = self._watermark_placements.get(index)
        if previous is None and self._chapter:
            previous = resolved_watermark_placement((self._chapter.width, self._chapter.segments()[index].height), self._watermark_settings(), index)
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
        width, height = watermark_bounds(settings)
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
                    width, height = watermark_bounds(settings)
                    for index, placement in self._watermark_placements.items():
                        if not placement.manual or not 0 <= index < self._chapter.segment_count:
                            continue
                        segment_height = self._chapter.segments()[index].height
                        retained[index] = replace(
                            placement, width=width, height=height,
                            x=max(0, min(max(0, self._chapter.width - width), placement.x)),
                            y=max(0, min(max(0, segment_height - height), placement.y)),
                        )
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
        self.settings.detector_device = self.device_combo.currentText().strip() or "cpu"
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
        self.settings.default_output_width = self.config_width_spin.value()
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
        self.settings.watermark_intelligent_margin = watermark.intelligent_safety_margin
        self.settings.watermark_intelligent_consistent = watermark.intelligent_consistent
        self.settings.watermark_intelligent_region = watermark.intelligent_region
        self.settings.watermark_intelligent_allow_outside_region = watermark.intelligent_allow_outside_region
        self.settings.watermark_snap_enabled = watermark.snap_enabled
        self.settings.watermark_snap_tolerance = watermark.snap_tolerance
        self.settings.watermark_show_analysis = self.watermark_show_analysis_check.isChecked()
        self.settings.output_directory = self.config_output_directory.text().strip()
        self.settings.name_pattern = self.name_pattern_edit.text().strip() or "smart_stitch_{index:03d}"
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
            self.width_spin.setValue(self.settings.default_output_width)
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
        watermark = self._resolve_missing_watermark(settings.watermark)
        if watermark is None:
            return False
        settings = replace(settings, watermark=watermark)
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

    def _resolve_missing_watermark(self, watermark: WatermarkSettings) -> WatermarkSettings | None:
        """Let the user repair a moved image watermark before preview/export.

        Project data remains untouched until the user chooses a repair.  This
        also covers projects deliberately opened from another machine.
        """
        try:
            validate_watermark_image(watermark)
        except WatermarkImageUnavailableError as error:
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Imagem da marca d’água não encontrada")
            dialog.setIcon(QMessageBox.Icon.Warning)
            dialog.setText(str(error))
            dialog.setInformativeText(
                "Escolha uma nova imagem, desative a marca d’água para continuar sem ela ou cancele a operação."
            )
            locate = dialog.addButton("Localizar imagem…", QMessageBox.ButtonRole.ActionRole)
            disable = dialog.addButton("Desativar marca d’água", QMessageBox.ButtonRole.DestructiveRole)
            dialog.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
            dialog.exec()
            if dialog.clickedButton() is locate:
                path, _ = QFileDialog.getOpenFileName(
                    self,
                    "Localizar imagem de marca d’água",
                    str(Path(watermark.image_path).parent) if watermark.image_path else "",
                    "Imagens (*.png *.jpg *.jpeg *.webp)",
                )
                if not path:
                    return None
                self.watermark_image_edit.setText(path)
                self.watermark_enabled_group.setChecked(True)
                return self._watermark_settings()
            if dialog.clickedButton() is disable:
                self.watermark_enabled_group.setChecked(False)
                return self._watermark_settings()
            return None
        return watermark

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
        initial = Path(self.output_directory.text() or ".") / "smart_stitch_diagnostico.csv"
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
        if not self._close_after_export:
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
            "target_width": self.width_spin.value(), "allow_upscale": self.upscale_check.isChecked(),
            "resize_quality": self.resize_quality_combo.currentText(), "maximum_height": self.maximum_height_spin.value(),
            "search_window_percent": self.window_spin.value(), "strict_height": self.strict_limit_check.isChecked(),
            "profile": self.profile_combo.currentText(), "semantic_scope": self.scope_combo.currentText(),
            "prefetch_layouts": self.prefetch_spin.value(), "resolution_mode": self.resolution_combo.currentText(),
            "ctd_input_size": self.ctd_size_spin.value(), "balloon_input_size": self.balloon_size_spin.value(),
            "detector_device": self.device_combo.currentText(),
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
        }
        return build_payload(
            project_path=destination, sources=self._items(), planning=planning,
            cuts=list(self._chapter.cuts) if self._chapter else [], production=production,
            watermark=watermark_data, placements=list(self._watermark_placements.values()), interface=interface,
        )

    def _save_project(self) -> bool:
        if self._project_path is None:
            return self._save_project_as()
        if not self._items():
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
        initial = str(self._project_path or (self._items()[0].path.parent / "capitulo.smartstitch" if self._items() else Path("capitulo.smartstitch")))
        path, _ = QFileDialog.getSaveFileName(self, "Salvar projeto", initial, "Projeto LobiStitch (*.smartstitch)")
        if not path:
            return False
        self._project_path = Path(path).with_suffix(".smartstitch").resolve()
        self._settings_store.setValue("paths/last_project_directory", str(self._project_path.parent))
        return self._save_project()

    def _perform_autosave(self) -> None:
        if os.environ.get("PYTEST_CURRENT_TEST") and self._project_path is None:
            return
        if not self._project_dirty or not self._items() or self._thread is not None:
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
        path, _ = QFileDialog.getOpenFileName(self, "Abrir projeto", initial, "Projeto LobiStitch (*.smartstitch)")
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

        self._pending_project_materialization = (loaded, items, cuts, placements, recovery)
        self.statusBar().showMessage("Validando geometria e decisões do projeto…")

    def _start_project_materialization(self) -> None:
        pending = self._pending_project_materialization
        self._pending_project_materialization = None
        if pending is None:
            return
        loaded, items, cuts, placements, recovery = pending
        planning = loaded.payload.get("planning", {})

        def build(_report: ProgressCallback, cancellation: CancellationToken):
            if not items:
                return loaded, None, cuts, placements, recovery
            chapter = build_chapter_plan(
                items, int(planning.get("target_width", 0)) or None, bool(planning.get("allow_upscale", False)),
                cancellation=cancellation, resize_filter_name=resize_quality_filter(str(planning.get("resize_quality", "Alta"))),
            )
            positions = [cut.suggested_y for cut in cuts]
            if positions == sorted(set(positions)) and all(0 < value < chapter.total_height for value in positions):
                chapter.cuts = cuts
                chapter.semantic_status = "project_restored"
            return loaded, chapter, cuts, placements, recovery

        self._run_in_worker(build, self._finish_project_open)

    def _apply_project_controls(self, loaded: ProjectLoadResult) -> None:
        payload = loaded.payload
        planning, production, watermark = payload.get("planning", {}), payload.get("production", {}), payload.get("watermark", {})
        self._loading_project = True
        try:
            self.image_list.clear(); self._add_items(list(loaded.items))
            self.width_spin.setValue(int(planning.get("target_width", 0)))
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
            self.device_combo.setCurrentText(str(planning.get("detector_device", self.settings.detector_device)))
            self.production_preset_combo.setCurrentText(str(production.get("preset", "Personalizado")))
            self.format_combo.setCurrentText(str(production.get("format", "PNG")))
            self.quality_spin.setValue(int(production.get("quality", 90)))
            self.compression_spin.setValue(int(production.get("compression", 6)))
            self.webp_lossless_check.setChecked(bool(production.get("webp_lossless", False)))
            self.png_optimize_check.setChecked(bool(production.get("png_optimize", True)))
            self.output_directory.setText(str(production.get("output_directory", "")))
            self.name_pattern_edit.setText(str(production.get("name_pattern", "smart_stitch_{index:03d}")))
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
            self.watermark_apply_combo.setCurrentIndex(0 if watermark.get("apply_to", "all") == "all" else 1)
            self._watermark_selected_outputs = {int(value) for value in watermark.get("selected_outputs", [])}
            self.watermark_intelligent_margin_spin.setValue(int(watermark.get("intelligent_safety_margin", 20)))
            self.watermark_consistent_check.setChecked(bool(watermark.get("intelligent_consistent", False)))
            self.watermark_allow_outside_region_check.setChecked(bool(watermark.get("intelligent_allow_outside_region", False)))
            self.watermark_show_analysis_check.setChecked(bool(watermark.get("show_analysis", False)))
            self.watermark_region_combo.setCurrentText({"top_left":"Superior esquerda","top_right":"Superior direita","bottom_left":"Inferior esquerda","bottom_right":"Inferior direita","left":"Esquerda","right":"Direita","free":"Livre"}.get(str(watermark.get("intelligent_region", "bottom_right")), "Inferior direita"))
            position = str(watermark.get("position", "bottom_right"))
            self.watermark_mode_combo.setCurrentText("Inteligente" if position == "intelligent" else "Personalizado" if position == "custom" else "Fixo")
            self.watermark_position_combo.setCurrentText({"top_left":"Superior esquerda","top_right":"Superior direita","bottom_left":"Inferior esquerda","bottom_right":"Inferior direita","center":"Centro"}.get(position, "Inferior direita"))
            self.watermark_snap_check.setChecked(bool(watermark.get("snap_enabled", True)))
            self.watermark_snap_tolerance_spin.setValue(int(watermark.get("snap_tolerance", 8)))
        finally:
            self._loading_project = False

    def _finish_project_open(self, result: object) -> None:
        loaded, chapter, cuts, placements, recovery = result  # type: ignore[misc]
        self._chapter = chapter
        self._analyzed_source_fingerprints = {item.path: quick_fingerprint(item.path) for item in self._items() if item.path.is_file()}
        self._history = CutEditHistory(chapter) if chapter else None
        self._watermark_placements = {placement.output_index: placement for placement in placements}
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
        self._refresh_outputs()
        interface = loaded.payload.get("interface", {})
        self.view_tabs.setCurrentIndex(max(0, min(self.view_tabs.count() - 1, int(interface.get("view", 0)))))
        self.main_tabs.setCurrentIndex(max(0, min(self.main_tabs.count() - 1, int(interface.get("main_tab", 0)))))
        review_filter = str(interface.get("review_filter", ReviewFilter.ALL.value))
        if self.review_filter_combo.findText(review_filter) >= 0:
            self.review_filter_combo.setCurrentText(review_filter)
        selected = int(interface.get("selected_output", -1))
        if selected >= 0:
            self._select_segment_index(selected)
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
            self.device_combo.setCurrentText(defaults.detector_device)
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
            self.config_width_spin.setValue(defaults.default_output_width)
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
        self._thread = QThread(self)
        self._worker = _Worker(function)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.succeeded.connect(on_success)
        self._worker.failed.connect(self._show_worker_error)
        self._worker.cancelled.connect(self._on_worker_cancelled)
        self._worker.progress.connect(self._show_progress)
        self._worker.finished.connect(self._thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.finished.connect(self._clear_worker)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.cancel_button.setEnabled(True)
        self._update_edit_buttons()
        self._thread.start()

    def _show_progress(self, percent: int, message: str) -> None:
        self.progress_bar.setValue(max(0, min(100, percent)))
        self.statusBar().showMessage(message)

    def _cancel_active_operation(self) -> None:
        if self._worker:
            self._pending_export_request = None
            self._worker.cancellation.cancel()
            self.cancel_button.setEnabled(False)
            self.statusBar().showMessage("Cancelamento solicitado; finalizando com segurança…")

    def _show_worker_error(self, message: str) -> None:
        self._pending_export_request = None
        self._close_after_export = False
        from ..diagnostics import log_directory

        QMessageBox.critical(
            self,
            "Não foi possível concluir",
            f"{message}\n\nVersão: {DISPLAY_VERSION}\nLog local: {log_directory()}",
        )
        self.statusBar().showMessage("Operação interrompida.")

    def _on_worker_cancelled(self) -> None:
        self._pending_export_request = None
        self._close_after_export = False
        self.statusBar().showMessage("Operação cancelada com segurança.")

    def _clear_worker(self) -> None:
        self._thread = None
        self._worker = None
        self.progress_bar.hide()
        self.cancel_button.setEnabled(False)
        self._update_edit_buttons()
        pending = self._pending_preview_segment
        self._pending_preview_segment = None
        pending_export = self._pending_export_request
        self._pending_export_request = None
        pending_reopen = self._pending_project_reopen
        self._pending_project_reopen = None
        pending_project = self._pending_project_materialization is not None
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
        elif pending is not None and self._chapter:
            self._load_segment_preview(pending)

    def _close_unexported_results_choice(self) -> str:
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Resultados ainda não exportados")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setText("Há uma análise ou edição de cortes que ainda não foi exportada.")
        dialog.setInformativeText(
            "“Exportar e sair” cria as imagens finais na pasta configurada e fecha quando terminar. "
            "Para continuar o trabalho depois, cancele e salve um projeto .smartstitch."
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
