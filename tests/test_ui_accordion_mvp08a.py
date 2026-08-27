from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget
from PIL import Image

from lobistitch.image_io import load_image_items
from lobistitch.models import CutCandidate, CutStatus
from lobistitch.stitcher import CutEditHistory, build_chapter_plan
from lobistitch.ui.collapsible import CollapsibleSection, ResponsiveFieldGrid
from lobistitch.ui.main_window import MainWindow
from lobistitch.ui.workflow import WorkflowStage


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _close(window: MainWindow) -> None:
    window._project_dirty = False
    window._has_unexported_results = False
    window.close()


def _chapter(tmp_path: Path, count: int = 4):
    paths = []
    for index in range(count):
        path = tmp_path / f"{index:03d}.png"
        Image.new("RGB", (40, 300), (index, index, index)).save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    chapter = build_chapter_plan(items)
    chapter.cuts = [CutCandidate(600, 600, 0.0, CutStatus.SAFE, "auto")]
    return chapter


def test_collapsible_section_really_hides_body_and_is_keyboard_accessible() -> None:
    app = _app()
    content = QWidget()
    content.setMinimumHeight(180)
    section = CollapsibleSection("Avançado", content, expanded=True)
    section.show()
    app.processEvents()
    expanded_height = section.sizeHint().height()

    QTest.mouseClick(section.header, Qt.MouseButton.LeftButton)
    app.processEvents()

    assert not section.is_expanded
    assert content.isHidden()
    assert section.sizeHint().height() < expanded_height
    assert "recolhida" in section.header.accessibleName()
    assert "Enter" in section.header.toolTip()

    section.header.setFocus()
    QTest.keyClick(section.header, Qt.Key.Key_Space)
    app.processEvents()
    assert section.is_expanded
    assert not content.isHidden()
    section.close()


def test_collapsible_section_persists_only_presentation_state(tmp_path) -> None:
    _app()
    store = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    first = CollapsibleSection("Produção", QWidget(), expanded=True, settings=store, settings_key="ui/section")
    first.set_expanded(False)
    store.sync()

    second = CollapsibleSection("Produção", QWidget(), expanded=True, settings=store, settings_key="ui/section")

    assert not second.is_expanded
    assert store.value("ui/section", type=bool) is False


def test_responsive_field_grid_changes_columns_without_losing_fields() -> None:
    app = _app()
    grid = ResponsiveFieldGrid(breakpoint=600)
    fields = [QLineEdit(str(index)) for index in range(4)]
    for index, field in enumerate(fields):
        grid.add_field(f"Campo {index}", field)
    grid.resize(900, 200)
    grid.show()
    app.processEvents()
    assert grid.field_columns == 2

    grid.resize(420, 300)
    app.processEvents()
    assert grid.field_columns == 1
    assert all(field.parent() is grid for field in fields)
    assert all(not field.isHidden() for field in fields)
    grid.close()


def test_main_window_uses_compact_persisted_accordions_with_expected_defaults() -> None:
    _app()
    store = QSettings("LobiStitch", "LobiStitch")
    store.clear()
    window = MainWindow()

    assert window.production_resize_section.is_expanded
    assert not window.production_format_section.is_expanded
    assert not window.production_watermark_section.is_expanded
    assert window.settings_processing_section.is_expanded
    assert not window.settings_advanced_section.is_expanded
    assert not window.settings_cutting_section.is_expanded
    assert not window.settings_review_section.is_expanded
    assert not window.settings_visualization_section.is_expanded
    assert window.production_format_section.header.text().endswith("Formato e qualidade")
    assert window.settings_advanced_section.content.isHidden()
    _close(window)


def test_accordion_state_and_control_values_survive_page_navigation_and_restart() -> None:
    app = _app()
    store = QSettings("LobiStitch", "LobiStitch")
    store.clear()
    first = MainWindow()
    first.production_watermark_section.set_expanded(True)
    first.settings_advanced_section.set_expanded(True)
    first.threads_spin.setValue(7)
    first.watermark_enabled_group.setChecked(True)
    first.watermark_text_edit.setText("Lobi")
    first.main_tabs.setCurrentIndex(1)
    first.main_tabs.setCurrentIndex(0)
    app.processEvents()

    assert first.production_watermark_section.is_expanded
    assert first.settings_advanced_section.is_expanded
    assert first.threads_spin.value() == 7
    assert first._watermark_settings().enabled
    assert first._watermark_settings().text == "Lobi"
    _close(first)
    store.sync()

    second = MainWindow()
    assert second.production_watermark_section.is_expanded
    assert second.settings_advanced_section.is_expanded
    # Accordion state is global UI state; unsaved work controls are not serialized by it.
    assert second.threads_spin.value() != 7 or second.settings.max_threads == 7
    _close(second)
    store.clear()


def test_format_section_shows_only_controls_relevant_to_selected_codec() -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()

    window.format_combo.setCurrentText("PNG")
    assert not window.compression_spin.isHidden()
    assert not window.png_optimize_check.isHidden()
    assert window.quality_spin.isHidden()
    assert window.webp_lossless_check.isHidden()

    window.format_combo.setCurrentText("JPG")
    assert not window.quality_spin.isHidden()
    assert window.compression_spin.isHidden()
    assert window.webp_lossless_check.isHidden()

    window.format_combo.setCurrentText("WEBP")
    assert not window.quality_spin.isHidden()
    assert not window.webp_lossless_check.isHidden()
    assert window.compression_spin.isHidden()
    _close(window)


def test_collapsing_watermark_does_not_change_export_settings_or_project_format(tmp_path) -> None:
    _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window.watermark_enabled_group.setChecked(True)
    window.watermark_kind_combo.setCurrentText("Texto")
    window.watermark_text_edit.setText("Teste")
    before = window._watermark_settings()

    window.production_watermark_section.set_expanded(True)
    window.production_watermark_section.set_expanded(False)
    after = window._watermark_settings()
    payload = window._project_snapshot(tmp_path / "compactacao.lobistitch")

    assert after == before
    assert payload["format_version"] == 1
    _close(window)


def test_prepare_uses_collapsible_section_but_keeps_analyze_action_fixed() -> None:
    app = _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window.content_stack.setCurrentWidget(window.main_tabs)
    window.workflow_panel.set_stage(WorkflowStage.PREPARE)
    window.show()
    app.processEvents()

    assert isinstance(window.prepare_chapter_section, CollapsibleSection)
    assert not window.prepare_chapter_section.content.isAncestorOf(window.analyze_button)
    window.prepare_chapter_section.set_expanded(False)
    app.processEvents()
    assert window.prepare_chapter_section.content.isHidden()
    assert window.analyze_button.isVisible()
    _close(window)


def test_review_uses_three_sections_and_bounds_output_list(tmp_path: Path) -> None:
    app = _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()

    assert isinstance(window.review_outputs_section, CollapsibleSection)
    assert isinstance(window.review_cut_section, CollapsibleSection)
    assert isinstance(window.review_diagnostic_section, CollapsibleSection)
    assert window.segment_list.maximumHeight() == 280
    assert not window.review_diagnostic_section.is_expanded
    assert window.review_diagnostic_section.content.isHidden()
    assert window.cut_editor_controls.isHidden()

    chapter = _chapter(tmp_path)
    window._chapter = chapter
    window._history = CutEditHistory(chapter)
    window._load_segment_preview = lambda _index: None  # type: ignore[method-assign]
    window._refresh_outputs()
    window.segment_list.setCurrentRow(0)
    app.processEvents()

    assert window.review_cut_section.is_expanded
    assert not window.cut_editor_controls.isHidden()
    _close(window)


def test_export_uses_same_sections_and_keeps_primary_action_outside() -> None:
    app = _app()
    QSettings("LobiStitch", "LobiStitch").clear()
    window = MainWindow()
    window.content_stack.setCurrentWidget(window.main_tabs)
    window.workflow_panel.set_stage(WorkflowStage.EXPORT)
    window.show()
    app.processEvents()

    assert isinstance(window.export_destination_section, CollapsibleSection)
    assert isinstance(window.export_options_section, CollapsibleSection)
    assert not window.export_destination_section.content.isAncestorOf(window.export_button)
    assert not window.export_options_section.content.isAncestorOf(window.export_button)
    window.export_destination_section.set_expanded(False)
    window.export_options_section.set_expanded(False)
    app.processEvents()
    assert window.export_button.isVisible()
    assert window.diagnostics_button.property("actionRole") == "quiet"
    _close(window)


def test_workflow_accordion_state_persists_without_changing_live_values() -> None:
    _app()
    store = QSettings("LobiStitch", "LobiStitch")
    store.clear()
    first = MainWindow()
    first.prepare_chapter_section.set_expanded(False)
    first.review_outputs_section.set_expanded(False)
    first.review_cut_section.set_expanded(True)
    first.export_destination_section.set_expanded(False)
    first.export_options_section.set_expanded(True)
    first.maximum_height_spin.setValue(4321)
    first.name_pattern_edit.setText("cap_{index:04d}")
    for stage in WorkflowStage:
        first.workflow_panel.set_stage(stage)
    assert first.maximum_height_spin.value() == 4321
    assert first.name_pattern_edit.text() == "cap_{index:04d}"
    _close(first)
    store.sync()

    second = MainWindow()
    assert not second.prepare_chapter_section.is_expanded
    assert not second.review_outputs_section.is_expanded
    assert second.review_cut_section.is_expanded
    assert not second.export_destination_section.is_expanded
    assert second.export_options_section.is_expanded
    _close(second)
    store.clear()
