from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QSettings, QThreadPool, Qt
from PySide6.QtGui import QCloseEvent, QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from smart_stitch.image_io import load_image_items
from smart_stitch.models import CutCandidate, CutStatus, WatermarkPlacement
from smart_stitch.stitcher import CutEditHistory, build_chapter_plan
from smart_stitch.project import load_project, save_payload
from smart_stitch.ui.chapter_view import VirtualChapterView
from smart_stitch.ui.main_window import MainWindow
from smart_stitch.ui.preview import PreviewWidget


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
    QSettings("SmartStitch", "SmartStitch").clear()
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
    QSettings("SmartStitch", "SmartStitch").clear()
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
    QSettings("SmartStitch", "SmartStitch").clear()
    window = MainWindow()

    assert window.windowTitle() == "LobiStitch — Sem projeto — 0.7.0 Beta 1"
    assert [window.main_tabs.tabText(i) for i in range(window.main_tabs.count())] == ["Produção", "Configurações"]
    assert [window.view_tabs.tabText(i) for i in range(window.view_tabs.count())] == ["Capítulo de produção", "Saída / Editor", "Comparação"]
    assert window.profile_combo.count() == 3
    assert window.restore_button.text() == "Restaurar automático"
    assert window.production_preset_combo.count() == 4
    assert window.watermark_mode_combo.count() == 3
    assert window.watermark_position_combo.count() == 5
    assert window.watermark_region_combo.count() == 7
    assert window.watermark_trim_check.isChecked()
    assert window.watermark_snap_check.isChecked()
    assert window.watermark_text_color_edit.text().startswith("#")
    assert window.recalculate_watermark_button.text() == "Recalcular posição inteligente"
    assert window.size_estimate_label.text().startswith("Tamanho estimado")
    window.close()


def test_import_sets_current_output_to_source_directory_without_changing_default(tmp_path: Path) -> None:
    _app()
    QSettings("SmartStitch", "SmartStitch").clear()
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
    window.close()


def test_preanalysis_configuration_does_not_overwrite_current_job_height() -> None:
    _app()
    QSettings("SmartStitch", "SmartStitch").clear()
    window = MainWindow()
    window.maximum_height_spin.setValue(1234)

    window._save_configuration(show_message=False)

    assert window.maximum_height_spin.value() == 1234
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
    QSettings("SmartStitch", "SmartStitch").clear()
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
    QSettings("SmartStitch", "SmartStitch").clear()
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


def test_ui_project_snapshot_survives_save_and_reopen_with_manual_decisions(tmp_path: Path) -> None:
    _app(); QSettings("SmartStitch", "SmartStitch").clear()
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


def test_workflow_panel_scrolls_in_small_window_without_overlapping_review_controls() -> None:
    app = _app()
    QSettings("SmartStitch", "SmartStitch").clear()
    window = MainWindow()
    window.resize(1000, 600)
    window.show()
    app.processEvents()

    assert window.workflow_scroll.verticalScrollBar().maximum() > 0
    assert window.segment_list.geometry().bottom() < window.cut_combo.geometry().top()
    assert window.cut_combo.geometry().bottom() < window.previous_review_button.geometry().top()
    assert window.cut_combo.maxVisibleItems() == 10
    window.close()


def test_empty_state_disables_analysis_and_output_actions(tmp_path: Path) -> None:
    _app(); QSettings("SmartStitch", "SmartStitch").clear()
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
    _app(); QSettings("SmartStitch", "SmartStitch").clear()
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
    QSettings("SmartStitch", "SmartStitch").clear()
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
    QSettings("SmartStitch", "SmartStitch").clear()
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
    QSettings("SmartStitch", "SmartStitch").clear()
    window = MainWindow()
    window._has_unexported_results = True
    window._close_after_export = True

    window._on_worker_cancelled()

    assert window._has_unexported_results
    assert not window._close_after_export
    window._has_unexported_results = False
    window.close()
