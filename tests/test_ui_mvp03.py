from __future__ import annotations

import os
from pathlib import Path
from threading import Event

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QSettings, QThreadPool, Qt
from PySide6.QtGui import QCloseEvent, QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QFrame, QMessageBox, QScrollArea, QToolBar

from lobistitch.image_io import load_image_items
from lobistitch.online.models import DownloadedChapter, OnlineChapter
from lobistitch.models import CutCandidate, CutStatus, ExportSettings, WatermarkPlacement, WatermarkSettings
from lobistitch.production import watermark_applies
from lobistitch.stitcher import CancellationToken, CutEditHistory, build_chapter_plan
from lobistitch.project import load_project, save_payload
from lobistitch.ui.chapter_view import VirtualChapterView
from lobistitch.ui import main_window as main_window_module
from lobistitch.ui.main_window import MainWindow
from lobistitch.ui.preview import PreviewWidget
from lobistitch.ui.workflow import WorkflowStage


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _chapter(tmp_path: Path, count: int = 8):
    paths = []
    for index in range(count):
        path = tmp_path / f"{index:03d}.png"
        Image.new("RGB", (40, 300), (index, index, index)).save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    chapter = build_chapter_plan(items)
    chapter.cuts = [CutCandidate(y, y, 0.0, CutStatus.SAFE, "auto") for y in (600, 1200, 1800)]
    return chapter


def test_virtual_original_navigation_uses_bounded_tiles_and_scrolls_to_source(tmp_path: Path) -> None:
    app = _app()
    chapter = _chapter(tmp_path, 20)
    view = VirtualChapterView()
    view.resize(320, 240)
    view.show()
    view.set_chapter(chapter)
    view.scroll_to_layout(12)
    app.processEvents()
    QThreadPool.globalInstance().waitForDone(5000)
    app.processEvents()

    assert view.sceneRect().height() == chapter.total_height
    assert view.verticalScrollBar().value() > 0
    assert view.loaded_tile_count <= 4
    view.close()


def test_output_navigation_updates_selection_in_both_directions(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window._chapter = _chapter(tmp_path)
    window._history = CutEditHistory(window._chapter)
    visited = []
    window._load_segment_preview = visited.append  # type: ignore[method-assign]
    window._refresh_outputs()
    window.segment_list.setCurrentRow(0)

    window.output_preview.navigateRelative.emit(1)
    assert window.segment_list.currentRow() == 1
    window.comparison_output.navigateRelative.emit(-1)
    assert window.segment_list.currentRow() == 0
    assert visited[-2:] == [1, 0]
    window.close()


def test_clicking_source_navigates_original_view(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    window._chapter = chapter
    window.original_view.set_chapter(chapter)
    calls = []
    window.original_view.scroll_to_layout = calls.append  # type: ignore[method-assign]

    window._navigate_to_source(4)

    assert window.view_tabs.currentIndex() == 0
    assert calls == [4]
    window.close()


def test_mvp03_ui_smoke_has_production_configuration_and_comparison() -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()

    assert window.windowTitle() == "LobiStitch — Sem projeto — 0.9 Beta 3"
    assert [window.main_tabs.tabText(i) for i in range(window.main_tabs.count())] == ["Produção", "Configurações"]
    assert [window.view_tabs.tabText(i) for i in range(window.view_tabs.count())] == ["Original contínuo", "Saída / Editor", "Comparação"]
    assert window.content_stack.currentWidget() is window.empty_state
    assert list(window.flow_actions) == ["Importar", "Analisar", "Revisar", "Exportar"]
    assert window.online_import_action.text() == "Importar online…"
    assert window.empty_import_online_button.text() == "Importar online…"
    assert window.profile_combo.count() == 3
    assert window.config_profile_combo.count() == 3
    assert window.restore_button.text() == "Restaurar automático"
    assert window.production_preset_combo.count() == 4
    assert window.watermark_mode_combo.count() == 3
    assert window.watermark_position_combo.count() == 4
    assert window.watermark_region_combo.count() == 5
    assert window.watermark_trim_check.isChecked()
    assert window.watermark_snap_check.isChecked()
    assert window.watermark_text_color_edit.text().startswith("#")
    assert window.recalculate_watermark_button.text() == "Recalcular posição inteligente"
    assert window.size_estimate_label.text().startswith("Tamanho estimado")
    window.close()


def test_online_import_is_accessible_from_toolbar_and_empty_state_without_replacing_local_import(monkeypatch) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    opened: list[object] = []

    class _Dialog:
        def __init__(self, parent, *, backend, import_pages) -> None:
            assert parent is window
            assert backend is window._online_backend_for_ui()
            assert callable(import_pages)
            opened.append(self)

        def exec(self) -> int:
            return 0

    monkeypatch.setattr(main_window_module, "OnlineImportDialog", _Dialog)
    window.online_import_action.trigger()
    window.empty_import_online_button.click()
    assert len(opened) == 2

    selected: list[tuple[str, str, str]] = []

    def choose_images(_parent, title: str, initial: str, filter_text: str):
        selected.append((title, initial, filter_text))
        return [], ""

    monkeypatch.setattr(main_window_module.QFileDialog, "getOpenFileNames", choose_images)
    window.flow_actions["Importar"].trigger()
    assert selected == [("Importar imagens", "", "Imagens (*.png *.jpg *.jpeg *.webp)")]
    window.close()


def test_online_page_import_schedules_image_loading_off_the_qt_main_thread(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    page = tmp_path / "0001.png"; Image.new("RGB", (8, 8), "white").save(page)
    downloaded = DownloadedChapter(OnlineChapter("1", "1", "Capítulo"), (page,), page.parent)
    window = MainWindow()
    scheduled = []
    window._run_in_worker = lambda operation, success: scheduled.append((operation, success))  # type: ignore[method-assign]

    assert window._import_online_pages(downloaded)
    assert len(scheduled) == 1
    window.close()


def test_online_import_completion_waits_until_main_worker_is_cleared(tmp_path: Path) -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    page = tmp_path / "0001.png"; Image.new("RGB", (8, 8), "white").save(page)
    item, errors = load_image_items([page]); assert not errors
    downloaded = DownloadedChapter(OnlineChapter("1", "1", "Capítulo"), (page,), page.parent)
    window = MainWindow(); completed: list[bool] = []
    window._online_import_completion = completed.append
    window._finish_online_page_import((downloaded, "add", item, []))
    assert completed == []
    window._clear_worker()
    assert completed == [True]
    assert window._thread is None and window.analyze_button.isEnabled()
    window.close()


def test_online_import_terminal_stops_worker_before_gui_queue_and_returns_idle(tmp_path: Path) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    pages: list[Path] = []
    for index in range(104):
        page = tmp_path / f"{index + 1:04}.png"
        Image.new("RGB", (8, 8), "white").save(page)
        pages.append(page)
    downloaded = DownloadedChapter(OnlineChapter("36", "36", "Capítulo"), tuple(pages), tmp_path)
    window = MainWindow(); completed: list[bool] = []; terminal = Event(); analyses: list[bool] = []
    window._analyze = lambda: analyses.append(True)  # type: ignore[method-assign]

    assert window._import_online_pages(downloaded, completed.append)
    thread = window._thread; worker = window._worker
    assert thread is not None and worker is not None
    worker.finished.connect(terminal.set, Qt.ConnectionType.DirectConnection)

    # The worker must be able to terminate even while the GUI queue is busy
    # incorporating a large chapter. Otherwise the MainWindow remains busy
    # with Cancel active until a queued QThread.quit happens to be delivered.
    assert terminal.wait(5)
    assert thread.wait(1000)

    for _ in range(1000):
        app.processEvents()
        if completed:
            break
        QTest.qWait(2)

    assert completed == [True]
    assert window.image_list.count() == 104
    assert window._worker is None and window._thread is None
    assert not window.cancel_button.isEnabled()
    assert not window.progress_bar.isVisible()
    assert window.analyze_button.isEnabled()
    assert analyses == []
    window.close()


def test_online_import_cancel_clears_token_worker_and_mainwindow_state(tmp_path: Path) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    pages: list[Path] = []
    for index in range(20):
        page = tmp_path / f"{index + 1:04}.png"
        Image.new("RGB", (8, 8), "white").save(page)
        pages.append(page)
    downloaded = DownloadedChapter(OnlineChapter("36", "36", "Capítulo"), tuple(pages), tmp_path)
    window = MainWindow(); completed: list[bool] = []

    assert window._import_online_pages(downloaded, completed.append)
    worker = window._worker
    assert worker is not None
    window._cancel_active_operation()

    for _ in range(1000):
        app.processEvents()
        if window._thread is None:
            break
        QTest.qWait(2)

    assert worker.cancellation._event.is_set()
    assert completed == [False]
    assert window.image_list.count() == 0
    assert window._worker is None and window._thread is None
    assert not window.cancel_button.isEnabled()
    assert not window.progress_bar.isVisible()
    assert not window.analyze_button.isEnabled()
    window.close()


def test_explicit_analysis_cancel_returns_mainwindow_to_idle(tmp_path: Path, monkeypatch) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    page = tmp_path / "0001.png"; Image.new("RGB", (32, 32), "white").save(page)
    items, errors = load_image_items([page]); assert not errors
    window = MainWindow(); window._finish_import((items, [])); started = Event()
    window._target_width = lambda: None  # type: ignore[method-assign]

    def wait_for_cancel(*_args, **kwargs):
        cancellation = kwargs.get("cancellation") or _args[4]
        started.set()
        cancellation._event.wait(5)
        cancellation.raise_if_cancelled()

    monkeypatch.setattr(main_window_module, "build_chapter_plan", wait_for_cancel)
    window._analyze()
    assert started.wait(5)
    worker = window._worker
    assert worker is not None
    window._cancel_active_operation()

    for _ in range(1000):
        app.processEvents()
        if window._thread is None:
            break
        QTest.qWait(2)

    assert worker.cancellation._event.is_set()
    assert window._worker is None and window._thread is None
    assert not window.cancel_button.isEnabled()
    assert not window.progress_bar.isVisible()
    assert window.analyze_button.isEnabled()
    assert "cancelada" in window.statusBar().currentMessage().lower()
    window.close()


def test_processing_mode_is_visible_in_settings_and_synced_without_wide_stretching() -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()

    window.config_profile_combo.setCurrentText("Econômico")
    assert window.profile_combo.currentText() == "Econômico"
    window.profile_combo.setCurrentText("Preciso")
    assert window.config_profile_combo.currentText() == "Preciso"
    assert "Preparar e analisar" in window.config_profile_help.text()
    assert window.configuration_content.maximumWidth() == 1180
    assert window.configuration_scroll.alignment() & Qt.AlignmentFlag.AlignHCenter
    window.close()


def test_visual_identity_toolbar_review_badges_and_preview_controls_are_centralized() -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()

    toolbar = window.findChild(QToolBar, "primaryToolbar")
    assert toolbar is not None
    assert toolbar.toolButtonStyle() is Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    assert all(not action.icon().isNull() for action in window.flow_actions.values())
    assert set(window.review_badges) == {"safe", "review", "accepted", "manual", "risk"}
    assert len([frame for frame in window.findChildren(QFrame) if frame.objectName() == "previewControlGroup"]) == 3
    stylesheet = window.styleSheet()
    assert "QToolBar#primaryToolbar" in stylesheet
    assert "QLabel#reviewBadge" in stylesheet
    assert "QFrame#previewControlGroup" in stylesheet
    window.close()


def test_empty_state_leads_to_import_and_workspace_appears_after_sources(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    assert window.content_stack.currentWidget() is window.empty_state
    assert not window.flow_actions["Analisar"].isEnabled()

    chapter = _chapter(tmp_path, 1)
    window._add_items([chapter.layouts[0].item])

    assert window.content_stack.currentWidget() is window.main_tabs
    window._update_edit_buttons()
    assert window.flow_actions["Analisar"].isEnabled()
    window.close()


def test_about_action_exposes_product_version_and_local_logs(monkeypatch) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    shown = []
    monkeypatch.setattr(QMessageBox, "about", lambda _parent, title, text: shown.append((title, text)))
    window = MainWindow()

    window._show_about()

    assert shown and "LobiStitch" in shown[0][0]
    assert "0.9 Beta 3" in shown[0][1]
    assert "Candidate" not in shown[0][1]
    assert "logs" in shown[0][1].casefold()
    window.close()


def test_preview_explains_real_cut_ideal_point_and_next_output() -> None:
    _app()
    preview = PreviewWidget()
    cut = CutCandidate(250, 270, 0.0, CutStatus.SAFE_SHIFTED, "linha melhor")
    preview.set_composition(Image.new("RGB", (100, 500), "white"), [cut], cut_indices=[0])

    tooltips = [item.toolTip() for item in preview.scene().items() if item.toolTip()]
    labels = [item.toPlainText() for item in preview.scene().items() if hasattr(item, "toPlainText")]
    assert any("Corte real" in tooltip for tooltip in tooltips)
    assert any("Ponto ideal" in tooltip for tooltip in tooltips)
    assert any("Próxima saída" in tooltip for tooltip in tooltips)
    assert {"CORTE REAL", "PONTO IDEAL", "PRÓXIMA SAÍDA"}.issubset(labels)


def test_watermark_position_ui_is_simplified_but_retains_legacy_side_region() -> None:
    _app()
    settings = QSettings("LobiStitch", "LobiStitch")
    settings.clear()
    window = MainWindow()
    window.watermark_region_combo.setCurrentText("Livre")
    window._legacy_intelligent_region = "left"

    assert [window.watermark_position_combo.itemText(index) for index in range(window.watermark_position_combo.count())] == [
        "Superior esquerda", "Superior direita", "Inferior esquerda", "Inferior direita",
    ]
    assert [window.watermark_region_combo.itemText(index) for index in range(window.watermark_region_combo.count())] == [
        "Superior esquerda", "Superior direita", "Inferior esquerda", "Inferior direita", "Livre",
    ]
    assert window._watermark_settings().intelligent_region == "left"
    window.watermark_region_combo.setCurrentText("Inferior direita")
    assert window._watermark_settings().intelligent_region == "bottom_right"
    window.close()
    settings.clear()


def test_watermark_form_hides_irrelevant_mode_type_and_schedule_controls() -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()

    window.watermark_kind_combo.setCurrentText("Imagem")
    window.watermark_mode_combo.setCurrentText("Inteligente")
    window.watermark_apply_combo.setCurrentText("Intervalo / frequência")
    window._update_watermark_visibility()

    assert window.watermark_text_edit.isHidden()
    assert not window.watermark_image_edit.isHidden()
    assert window.watermark_position_combo.isHidden()
    assert not window.watermark_region_combo.isHidden()
    assert window.watermark_output_list.isHidden()
    assert not window.watermark_range_start_spin.isHidden()
    window.close()


def test_import_sets_current_output_to_source_directory_without_changing_default(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    source_directory = tmp_path / "capitulo"
    source_directory.mkdir()
    paths = []
    for index in range(2):
        path = source_directory / f"{index + 1:03d}.webp"
        Image.new("RGB", (40, 60), "white").save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    window = MainWindow()
    window.config_output_directory.setText("C:/pasta-padrao")

    window._finish_import((items, []))

    assert Path(window.output_directory.text()) == source_directory.resolve()
    assert window.config_output_directory.text() == "C:/pasta-padrao"
    assert window.workflow_panel.current_stage is WorkflowStage.PREPARE
    window.close()


def test_preanalysis_configuration_does_not_overwrite_current_job_height() -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window.maximum_height_spin.setValue(1234)

    window._save_configuration(show_message=False)

    assert window.maximum_height_spin.value() == 1234
    window.close()


def test_prepare_width_mode_is_explicit_and_resize_quality_lives_in_production() -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()

    assert window.keep_original_width_radio.isChecked()
    assert window.width_value_widget.isHidden()
    assert window.upscale_check.isHidden()
    assert window._target_width() is None
    assert not window.prepare_chapter_section.content.isAncestorOf(window.resize_quality_combo)

    window.define_width_radio.setChecked(True)
    window.width_spin.setValue(1200)
    assert not window.width_value_widget.isHidden()
    assert not window.upscale_check.isHidden()
    assert window._target_width() == 1200

    window.keep_original_width_radio.setChecked(True)
    assert window._target_width() is None
    window.close()


def test_device_is_a_noneditable_cpu_only_choice_and_legacy_value_falls_back() -> None:
    _app()
    store = QSettings("LobiStitch", "LobiStitch")
    store.clear()
    store.setValue("processing/device", "cuda:0")
    window = MainWindow()

    assert not window.device_combo.isEditable()
    assert window.device_combo.count() == 1
    assert window.device_combo.currentText() == "CPU"
    assert window._detector_device() == "cpu"
    window.close()
    store.clear()


def test_refresh_outputs_after_analysis_replaces_stale_review_state(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    initial = _chapter(tmp_path, 4)
    initial.cuts = [CutCandidate(600, 600, 0.0, CutStatus.HIGH_RISK, "antigo")]
    window._finish_import(([layout.item for layout in initial.layouts], []))
    document = window._active_document()
    assert document is not None
    document.plan = initial
    window._chapter = initial
    window._history = CutEditHistory(initial)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window._refresh_outputs(preferred_segment=0)
    assert "Risco alto" in window.segment_list.item(0).text()

    replacement = _chapter(tmp_path, 4)
    replacement.cuts = [
        CutCandidate(600, 600, 0.0, CutStatus.SAFE, "novo"),
        CutCandidate(900, 900, 0.0, CutStatus.SAFE_SHIFTED, "novo"),
    ]
    window._pending_preserved_cuts = []
    window._pending_preserved_watermarks = {}
    window._preserve_human_decisions = False
    window._finish_analysis(replacement)

    assert window.segment_list.count() == replacement.segment_count
    assert "Risco alto" not in window.review_summary_label.text()
    assert window.segment_list.currentRow() == 0
    assert "Seguro" in window.segment_list.item(0).text()
    assert window.review_badges["safe"].text().startswith("✓ 2")
    window._project_dirty = False
    window._has_unexported_results = False
    window.close()


def test_empty_review_state_disables_actions_and_clears_stale_selection(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path, 8)
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window._refresh_outputs(preferred_segment=0)

    window._invalidate_plan()

    assert window.segment_list.count() == 0
    assert not window.review_filter_combo.isEnabled()
    assert not window.cut_combo.isEnabled()
    assert not window.start_review_button.isEnabled()
    assert not window.export_button.isEnabled()
    window._project_dirty = False
    window.close()


def test_cut_line_can_be_dragged_directly_in_preview() -> None:
    app = _app()
    preview = PreviewWidget()
    preview.resize(420, 360)
    preview.show()
    cut = CutCandidate(250, 250, 0.0, CutStatus.SAFE, "auto")
    preview.set_composition(
        Image.new("RGB", (100, 500), "white"), [cut], cut_indices=[0],
        editable_cut_index=0, edit_min_y=50, edit_max_y=450,
    )
    app.processEvents()
    spy = QSignalSpy(preview.cutMoveRequested)
    start = preview.mapFromScene(QPointF(50, 250))
    target = preview.mapFromScene(QPointF(50, 310))

    QTest.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(preview.viewport(), target)
    QTest.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
    app.processEvents()

    assert spy.count() == 1
    assert spy.at(0)[0] == 0
    assert 305 <= spy.at(0)[1] <= 315
    preview.close()


def test_watermark_can_be_dragged_in_preview_in_logical_coordinates(tmp_path: Path) -> None:
    app = _app()
    preview = PreviewWidget()
    preview.resize(420, 360)
    preview.show()
    placement = WatermarkPlacement(0, 10, 20, 30, 16, "Boa", "sugestão")
    preview.set_composition(
        Image.new("RGB", (120, 180), "white"), [], watermark_placement=placement,
        editable_watermark_index=0, watermark_output_height=180,
    )
    app.processEvents()
    spy = QSignalSpy(preview.watermarkMoveRequested)
    start = preview.mapFromScene(QPointF(25, 28))
    target = preview.mapFromScene(QPointF(75, 95))
    QTest.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(preview.viewport(), target)
    QTest.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
    app.processEvents()
    assert spy.count() == 1
    assert spy.at(0)[0] == 0
    assert 55 <= spy.at(0)[1] <= 65
    assert 85 <= spy.at(0)[2] <= 90
    preview.close()


def test_watermark_snap_and_keyboard_nudge_use_logical_output_pixels() -> None:
    app = _app()
    preview = PreviewWidget(); preview.resize(420, 360); preview.show()
    placement = WatermarkPlacement(0, 10, 20, 30, 16, "Manual", manual=True)
    preview.set_composition(
        Image.new("RGB", (120, 180), "white"), [], watermark_placement=placement,
        editable_watermark_index=0, watermark_output_height=180,
        watermark_snap_enabled=True, watermark_snap_tolerance=8,
    )
    app.processEvents()
    spy = QSignalSpy(preview.watermarkMoveRequested)
    start = preview.mapFromScene(QPointF(25, 28))
    near_right = preview.mapFromScene(QPointF(102, 50))  # proposed x=87, snaps to max x=90
    QTest.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(preview.viewport(), near_right)
    QTest.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, near_right)
    assert spy.at(spy.count() - 1)[1] == 90
    before = spy.count()
    QTest.keyClick(preview, Qt.Key.Key_Left)
    QTest.keyClick(preview, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    assert spy.count() == before + 2
    assert spy.at(spy.count() - 2)[1] == 89
    assert spy.at(spy.count() - 1)[2] == 52
    preview.close()


def test_segment_preview_completion_keeps_the_watermark_snapshot_used_by_renderer(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path, 2)
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window._refresh_outputs()
    segment = chapter.segments()[0]
    image = chapter.render_region(segment.start_y, segment.end_y)
    settings = window._watermark_settings()
    window._finish_segment_preview((0, segment, segment.start_y, segment.end_y, image, None, settings))
    assert window.output_preview._image_size is not None
    window.close()


def test_manual_watermark_is_preserved_when_automatic_appearance_changes(tmp_path: Path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window._chapter = _chapter(tmp_path, 2)
    manual = WatermarkPlacement(0, 0, 9, 20, 12, "Manual", manual=True, automatic_x=3, automatic_y=4)
    window._watermark_placements[0] = manual
    window._watermark_placement_signature = ("stale",)
    window.watermark_mode_combo.setCurrentText("Inteligente")
    window._refresh_production_preview()
    retained = window._watermark_placements[0]
    assert retained.manual
    assert (retained.x, retained.y) == (0, 9)
    assert retained.automatic_x == 3
    window.close()


def _intelligent_watermark_window(tmp_path: Path, *, invalid: tuple[int, ...] = (), scheduled: str = "all") -> MainWindow:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    paths = []
    for index in range(8):
        path = tmp_path / f"watermark-{index:03d}.png"
        Image.new("RGB", (300, 300), (index, index, index)).save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    chapter = build_chapter_plan(items)
    chapter.cuts = [CutCandidate(y, y, 0.0, CutStatus.SAFE, "auto") for y in (600, 1200, 1800)]
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window.output_directory.setText(str(tmp_path))
    window.watermark_enabled_group.setChecked(True)
    window.watermark_mode_combo.setCurrentText("Inteligente")
    window.watermark_text_edit.setText("L")
    window.watermark_text_size_spin.setValue(8)
    window.watermark_apply_combo.setCurrentIndex({"all": 0, "selected": 1, "range": 2}[scheduled])
    window._watermark_placements = {
        index: WatermarkPlacement(index, 0, 0, 12, 12, "Sem posição segura" if index in invalid else "Boa")
        for index in range(chapter.segment_count)
    }
    return window


def test_watermark_export_preflight_lists_only_invalid_scheduled_outputs(tmp_path: Path) -> None:
    window = _intelligent_watermark_window(tmp_path, invalid=(0, 2))
    settings = window._watermark_settings()
    assert window._unrenderable_intelligent_watermark_outputs(window._chapter, settings) == [0, 2]  # type: ignore[arg-type]
    assert "2 saídas não possuem posição segura" in window._watermark_export_issue_text([0, 2], settings)
    assert "1 e 3." in window._watermark_export_issue_text([0, 2], settings)
    window.watermark_apply_combo.setCurrentIndex(2)
    window.watermark_range_start_spin.setValue(2)
    window.watermark_range_end_spin.setValue(2)
    window.watermark_range_interval_spin.setValue(1)
    scheduled = window._watermark_settings()
    assert window._unrenderable_intelligent_watermark_outputs(window._chapter, scheduled) == []  # type: ignore[arg-type]
    window.close()


def test_export_without_mark_uses_an_explicit_temporary_schedule(tmp_path: Path) -> None:
    window = _intelligent_watermark_window(tmp_path, invalid=(1,))
    settings = ExportSettings("PNG", watermark=window._watermark_settings())
    filtered = window._export_settings_without_watermark_outputs(settings, [1], window._chapter)  # type: ignore[arg-type]
    assert settings.watermark is not None and settings.watermark.apply_to == "all"
    assert filtered.watermark is not None
    assert [index for index in range(window._chapter.segment_count) if watermark_applies(filtered.watermark, index)] == [0, 2, 3]  # type: ignore[union-attr]
    window.close()


def test_watermark_export_cancel_and_all_valid_paths_are_explicit(tmp_path: Path) -> None:
    cancelled = _intelligent_watermark_window(tmp_path, invalid=(1,))
    cancelled._resolve_missing_watermark = lambda _settings: True  # type: ignore[method-assign]
    cancelled._watermark_export_issue_choice = lambda *_args: "cancel"  # type: ignore[method-assign]
    starts: list[object] = []
    cancelled._start_export = lambda *args: starts.append(args) or True  # type: ignore[method-assign]
    assert not cancelled._export()
    assert not starts
    cancelled.close()

    without = _intelligent_watermark_window(tmp_path, invalid=(1,))
    without._resolve_missing_watermark = lambda _settings: True  # type: ignore[method-assign]
    without._watermark_export_issue_choice = lambda *_args: "without"  # type: ignore[method-assign]
    without_starts: list[tuple[object, ...]] = []
    without._start_export = lambda *args: without_starts.append(args) or True  # type: ignore[method-assign]
    assert without._export()
    filtered = without_starts[0][2].watermark
    assert filtered is not None
    assert [index for index in range(without._chapter.segment_count) if watermark_applies(filtered, index)] == [0, 2, 3]  # type: ignore[union-attr]
    without.close()

    valid = _intelligent_watermark_window(tmp_path, invalid=())
    valid._resolve_missing_watermark = lambda _settings: True  # type: ignore[method-assign]
    valid._watermark_export_issue_choice = lambda *_args: (_ for _ in ()).throw(AssertionError("não deve abrir diálogo"))  # type: ignore[method-assign]
    valid_starts: list[object] = []
    valid._start_export = lambda *args: valid_starts.append(args) or True  # type: ignore[method-assign]
    assert valid._export()
    assert len(valid_starts) == 1
    valid.close()


def test_watermark_export_review_and_fallback_are_scoped_to_the_affected_output(tmp_path: Path, monkeypatch) -> None:
    window = _intelligent_watermark_window(tmp_path, invalid=(1,))
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window._refresh_outputs()
    window._review_unrenderable_watermark_output(1)
    assert window.workflow_panel.current_stage is WorkflowStage.PRODUCTION
    assert window.production_watermark_section.is_expanded
    assert int(window.segment_list.currentItem().data(Qt.ItemDataRole.UserRole)) == 1

    # Fallback recalculates only the bad output and is carried by the export
    # request, while the persistent checkbox remains off.
    window._chapter.semantic_analyzed_layouts = set(range(len(window._chapter.layouts)))  # type: ignore[union-attr]
    window.watermark_allow_outside_region_check.setChecked(False)
    original = ExportSettings("PNG", watermark=window._watermark_settings())
    started: list[tuple[object, ...]] = []
    window._start_export = lambda *args: started.append(args) or True  # type: ignore[method-assign]
    window._run_in_worker = lambda function, success: success(function(lambda *_args: None, CancellationToken()))  # type: ignore[method-assign]
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: None)
    window._recalculate_fallback_for_export(window._chapter, str(tmp_path), original, [1], False)  # type: ignore[arg-type]
    assert not window.watermark_allow_outside_region_check.isChecked()
    assert len(started) == 1
    temporary = started[0][2].watermark  # type: ignore[index]
    assert temporary is not None and temporary.intelligent_allow_outside_region
    window.close()


def test_ui_project_snapshot_survives_save_and_reopen_with_manual_decisions(tmp_path: Path) -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path, 3)
    chapter.cuts[0].status = CutStatus.MANUAL
    chapter.cuts[0].suggested_y = 610
    chapter.cuts[1].status = CutStatus.REVIEWED_ACCEPTED
    window._add_items([layout.item for layout in chapter.layouts])
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    placement = WatermarkPlacement(0, 4, 5, 20, 10, "Manual", manual=True, automatic_x=2, automatic_y=3)
    window._watermark_placements[0] = placement
    path = tmp_path / "sessão.smartstitch"
    save_payload(path, window._project_snapshot(path))
    loaded = load_project(path)
    assert [record["status"] for record in loaded.payload["cuts"][:2]] == ["MANUAL", "REVIEWED_ACCEPTED"]
    restored = WatermarkPlacement(**loaded.payload["watermark"]["placements"][0])
    assert restored.manual and restored.automatic_x == 2
    window.close()


def test_wheel_at_output_boundary_requests_next_segment() -> None:
    app = _app()
    preview = PreviewWidget()
    preview.resize(420, 360)
    preview.show()
    preview.set_composition(Image.new("RGB", (100, 100), "white"), [])
    app.processEvents()
    preview.verticalScrollBar().setValue(preview.verticalScrollBar().maximum())
    spy = QSignalSpy(preview.navigateRelative)
    center = QPointF(100, 100)
    event = QWheelEvent(
        center, center, QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.ScrollUpdate, False,
    )

    preview.wheelEvent(event)

    assert spy.count() == 1
    assert spy.at(0)[0] == 1
    preview.close()


def test_workflow_uses_contextual_pages_without_a_global_scroll() -> None:
    app = _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window.content_stack.setCurrentWidget(window.main_tabs)
    window.resize(1000, 600)
    window.show()
    app.processEvents()

    assert not hasattr(window, "workflow_scroll")
    assert [window.workflow_panel.tabs.tabText(i).split(" (")[0] for i in range(4)] == [
        "1 Preparar", "2 Revisar", "3 Produção", "4 Exportar",
    ]
    assert isinstance(window.workflow_panel.page(WorkflowStage.PRODUCTION), QScrollArea)
    assert isinstance(window.workflow_panel.page(WorkflowStage.REVIEW), QScrollArea)
    assert window.workflow_panel.page(WorkflowStage.REVIEW).objectName() == "reviewPageScroll"
    assert window.minimumSizeHint().height() <= 700
    assert window.cut_combo.maxVisibleItems() == 10
    window.close()


def test_workflow_toolbar_and_diagnostic_disclosure_share_the_same_pages(tmp_path: Path) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path, 1)
    window._add_items([chapter.layouts[0].item])
    window._chapter = chapter
    window._update_edit_buttons()
    window.content_stack.setCurrentWidget(window.main_tabs)

    window.flow_actions["Revisar"].trigger()
    assert window.workflow_panel.current_stage is WorkflowStage.REVIEW
    window.flow_actions["Exportar"].trigger()
    assert window.workflow_panel.current_stage is WorkflowStage.EXPORT
    window.workflow_panel.set_stage(WorkflowStage.REVIEW)
    assert not window.diagnostic_body.isVisible()
    window.show(); app.processEvents()
    window.diagnostic_group.setChecked(True); app.processEvents()
    assert window.diagnostic_body.isVisible()
    window.diagnostic_group.setChecked(False); app.processEvents()
    assert not window.diagnostic_body.isVisible()
    window.close()


def test_workflow_switch_preserves_output_and_does_not_start_analysis(tmp_path: Path) -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window._chapter = _chapter(tmp_path)
    window._history = CutEditHistory(window._chapter)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window._refresh_outputs()
    window.segment_list.setCurrentRow(2)
    calls = []
    window._analyze = lambda: calls.append("analysis")  # type: ignore[method-assign]

    for stage in WorkflowStage:
        window.workflow_panel.set_stage(stage)

    assert window.segment_list.currentItem().data(Qt.ItemDataRole.UserRole) == 2
    assert calls == []
    window.close()


def test_analysis_with_pending_cut_opens_review_and_updates_badge(tmp_path: Path) -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    chapter.cuts[0].status = CutStatus.UNCERTAIN
    window._finish_import(([layout.item for layout in chapter.layouts], []))
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]

    window._finish_analysis(chapter)

    assert window.workflow_panel.current_stage is WorkflowStage.REVIEW
    assert window.workflow_panel.tabs.tabText(1) == "2 Revisar (1)"
    window._project_dirty = False
    window._has_unexported_results = False
    window.close()


def test_analysis_without_pending_cut_keeps_prepare_available(tmp_path: Path) -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path)
    window._finish_import(([layout.item for layout in chapter.layouts], []))
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window.workflow_panel.set_stage(WorkflowStage.PREPARE)

    window._finish_analysis(chapter)

    assert window.workflow_panel.current_stage is WorkflowStage.PREPARE
    assert window.workflow_panel.tabs.tabText(1) == "2 Revisar"
    window._project_dirty = False
    window._has_unexported_results = False
    window.close()


def test_production_and_export_pages_use_the_live_project_controls() -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window.workflow_panel.set_stage(WorkflowStage.PRODUCTION)
    window.format_combo.setCurrentText("WEBP")
    window.quality_spin.setValue(87)
    window.workflow_panel.set_stage(WorkflowStage.EXPORT)
    window.name_pattern_edit.setText("cap_{index:02d}")

    settings = window._export_settings()

    assert settings.image_format == "WEBP"
    assert settings.quality == 87
    assert settings.name_pattern == "cap_{index:02d}"
    window.close()


def test_many_sources_and_outputs_remain_inside_scrolling_lists(tmp_path: Path) -> None:
    app = _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path, 120)
    chapter.cuts = [CutCandidate(y, y, 0.0, CutStatus.SAFE, "auto") for y in range(600, 35_401, 600)]
    window._add_items([layout.item for layout in chapter.layouts])
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window._refresh_outputs()
    window.content_stack.setCurrentWidget(window.main_tabs)
    window.workflow_panel.set_stage(WorkflowStage.REVIEW)
    window.resize(1000, 600); window.show(); app.processEvents()

    assert window.image_list.count() == 120
    assert window.segment_list.count() == 60
    assert window.image_list.verticalScrollBar().maximum() > 0
    assert window.segment_list.verticalScrollBar().maximum() > 0
    window.close()


def test_project_snapshot_persists_workflow_stage_without_changing_format(tmp_path: Path) -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    chapter = _chapter(tmp_path, 2)
    window._add_items([layout.item for layout in chapter.layouts])
    window.workflow_panel.set_stage(WorkflowStage.PRODUCTION)
    payload = window._project_snapshot(tmp_path / "fluxo.lobistitch")

    assert payload["format_version"] == 1
    assert payload["interface"]["workflow_stage"] == "production"
    window.close()


def test_empty_state_disables_analysis_and_output_actions(tmp_path: Path) -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    assert not window.analyze_button.isEnabled()
    assert not window.export_button.isEnabled()
    assert not window.estimate_button.isEnabled()
    window._add_items([layout.item for layout in _chapter(tmp_path, 1).layouts])
    window._update_edit_buttons()
    assert window.analyze_button.isEnabled()
    assert not window.export_button.isEnabled()
    window.close()


def test_restore_defaults_updates_controls_immediately_without_clearing_project_or_cache(monkeypatch, tmp_path: Path) -> None:
    _app(); QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window.watermark_trim_check.setChecked(False)
    window.watermark_snap_check.setChecked(False)
    window.quality_spin.setValue(21)
    window._add_items([layout.item for layout in _chapter(tmp_path, 1).layouts])
    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes)
    window._restore_defaults()
    assert window.watermark_trim_check.isChecked()
    assert window.watermark_snap_check.isChecked()
    assert window.quality_spin.value() == 90
    assert window.image_list.count() == 1
    window.close()


def test_closing_with_unexported_results_can_cancel_or_export_before_exit() -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window._has_unexported_results = True
    window._close_unexported_results_choice = lambda: "cancel"  # type: ignore[method-assign]
    cancelled = QCloseEvent()

    window.closeEvent(cancelled)

    assert not cancelled.isAccepted()

    requests = []
    window._close_unexported_results_choice = lambda: "export"  # type: ignore[method-assign]
    window._export = lambda close_after_export=False: requests.append(close_after_export) or True  # type: ignore[method-assign]
    export_event = QCloseEvent()
    window.closeEvent(export_event)

    assert requests == [True]
    assert not export_event.isAccepted()
    window._has_unexported_results = False
    window.close()


def test_closing_with_unexported_results_can_discard_and_finish_export_clears_prompt_state() -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window._has_unexported_results = True
    window._close_unexported_results_choice = lambda: "discard"  # type: ignore[method-assign]
    event = QCloseEvent()

    window.closeEvent(event)

    assert event.isAccepted()

    finished = MainWindow()
    finished._has_unexported_results = True
    finished._close_after_export = True
    finished._finish_export([])
    assert not finished._has_unexported_results
    finished._close_after_export = False
    finished.close()


def test_cancelled_export_and_exit_keeps_the_window_open() -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window._has_unexported_results = True
    window._close_after_export = True

    window._on_worker_cancelled()

    assert window._has_unexported_results
    assert not window._close_after_export
    window._has_unexported_results = False
    window.close()
