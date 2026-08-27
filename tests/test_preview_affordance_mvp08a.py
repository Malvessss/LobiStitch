from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from lobistitch.models import CutCandidate, CutStatus, WatermarkPlacement
from lobistitch.ui.preview import PreviewWidget


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _overlap(first: dict[str, object], second: dict[str, object]) -> bool:
    return (
        float(first["x"]) < float(second["x"]) + float(second["width"])
        and float(first["x"]) + float(first["width"]) > float(second["x"])
        and float(first["label_y"]) < float(second["label_y"]) + float(second["height"])
        and float(first["label_y"]) + float(first["height"]) > float(second["label_y"])
    )


def _line_labels(preview: PreviewWidget) -> list[dict[str, object]]:
    return [item for item in preview.marker_layout_snapshot() if item["kind"] == "line"]


def _hover(preview: PreviewWidget, point) -> None:  # type: ignore[no-untyped-def]
    event = QMouseEvent(
        QEvent.Type.MouseMove, QPointF(point), QPointF(preview.mapToGlobal(point)),
        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
    )
    preview.mouseMoveEvent(event)


def test_coincident_markers_are_combined_with_real_cut_first() -> None:
    app = _app()
    preview = PreviewWidget(); preview.resize(480, 420); preview.show(); app.processEvents()
    cut = CutCandidate(250, 250, 0.0, CutStatus.SAFE, "auto")
    preview.set_composition(Image.new("RGB", (800, 500), "white"), [cut], cut_indices=[0], maximum_height_y=250)
    app.processEvents()

    labels = _line_labels(preview)

    assert len(labels) == 1
    assert all(name in str(labels[0]["text"]) for name in ("CORTE REAL", "PONTO IDEAL", "LIMITE MÁXIMO"))
    assert labels[0]["combined"] is True
    preview.close()


def test_nearby_distinct_markers_stack_without_overlapping_labels() -> None:
    app = _app()
    preview = PreviewWidget(); preview.resize(480, 420); preview.show(); app.processEvents()
    cut = CutCandidate(250, 266, 0.0, CutStatus.SAFE_SHIFTED, "auto")
    preview.set_composition(Image.new("RGB", (800, 500), "white"), [cut], cut_indices=[0], maximum_height_y=282)
    app.processEvents()

    labels = _line_labels(preview)

    assert len(labels) == 3
    assert all(not _overlap(first, second) for index, first in enumerate(labels) for second in labels[index + 1:])
    real = next(item for item in labels if str(item["text"]).startswith("CORTE REAL"))
    assert float(real["label_y"]) < float(real["anchor_y"])
    preview.close()


def test_next_output_uses_context_area_and_not_the_line_label_lane() -> None:
    app = _app()
    preview = PreviewWidget(); preview.resize(480, 420); preview.show(); app.processEvents()
    cut = CutCandidate(200, 220, 0.0, CutStatus.SAFE_SHIFTED, "auto")
    preview.set_composition(Image.new("RGB", (800, 500), "white"), [cut], cut_indices=[0])
    app.processEvents()

    labels = preview.marker_layout_snapshot()
    line = next(item for item in labels if item["kind"] == "line" and str(item["text"]).startswith("CORTE REAL"))
    context = next(item for item in labels if item["kind"] == "context")

    assert float(context["x"]) > float(line["x"])
    assert float(context["label_y"]) >= float(context["anchor_y"])
    assert not _overlap(line, context)
    preview.close()


def test_label_layout_stays_inside_small_viewport_and_keeps_screen_size_across_zoom() -> None:
    app = _app()
    preview = PreviewWidget(); preview.resize(240, 240); preview.show(); app.processEvents()
    cut = CutCandidate(4, 10, 0.0, CutStatus.SAFE_SHIFTED, "auto")
    preview.set_composition(Image.new("RGB", (800, 500), "white"), [cut], cut_indices=[0], maximum_height_y=16)
    app.processEvents()

    at_100 = preview.marker_layout_snapshot()
    width_at_100 = preview.viewport().width()
    preview.set_zoom_percent(50)
    app.processEvents()
    at_50 = preview.marker_layout_snapshot()
    width_at_50 = preview.viewport().width()
    preview.set_zoom_percent(200)
    app.processEvents()
    at_200 = preview.marker_layout_snapshot()
    width_at_200 = preview.viewport().width()

    for snapshot, viewport_width in ((at_100, width_at_100), (at_50, width_at_50), (at_200, width_at_200)):
        for label in snapshot:
            assert float(label["x"]) >= 4
            assert float(label["label_y"]) >= 4
            assert float(label["x"]) + float(label["width"]) <= viewport_width - 2
        assert all(not _overlap(first, second) for index, first in enumerate(snapshot) for second in snapshot[index + 1:])
    assert [item["height"] for item in at_50] == [item["height"] for item in at_200]
    preview.close()


def test_cut_hover_changes_cursor_shows_handle_and_does_not_move_logical_cut() -> None:
    app = _app()
    preview = PreviewWidget(); preview.resize(480, 420); preview.show(); app.processEvents()
    cut = CutCandidate(250, 250, 0.0, CutStatus.SAFE, "auto")
    preview.set_composition(
        Image.new("RGB", (200, 500), "white"), [cut], cut_indices=[0],
        editable_cut_index=0, edit_min_y=50, edit_max_y=450,
    )
    app.processEvents()
    spy = QSignalSpy(preview.cutMoveRequested)
    point = preview.mapFromScene(QPointF(80, 250))

    _hover(preview, point)
    app.processEvents()

    assert preview.cursor().shape() == Qt.CursorShape.SizeVerCursor
    assert preview._cut_handle is not None
    assert preview._cut_lines[0].line().y1() == 250
    assert spy.count() == 0
    assert "Arraste para ajustar o corte" in preview._cut_lines[0].toolTip()
    preview.close()


def test_cut_drag_displays_feedback_without_changing_model_until_release() -> None:
    app = _app()
    preview = PreviewWidget(); preview.resize(480, 420); preview.show(); app.processEvents()
    cut = CutCandidate(250, 250, 0.0, CutStatus.SAFE, "auto")
    preview.set_composition(
        Image.new("RGB", (200, 500), "white"), [cut], cut_indices=[0],
        editable_cut_index=0, edit_min_y=50, edit_max_y=450,
    )
    app.processEvents()
    spy = QSignalSpy(preview.cutMoveRequested)
    start = preview.mapFromScene(QPointF(80, 250))
    target = preview.mapFromScene(QPointF(80, 310))

    QTest.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(preview.viewport(), target)
    app.processEvents()

    assert preview._drag_feedback is not None and preview._drag_feedback.isVisible()
    assert preview._drag_feedback_text is not None and "Deslocamento" in preview._drag_feedback_text.toPlainText()
    assert spy.count() == 0
    QTest.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
    app.processEvents()
    assert spy.count() == 1
    assert not preview._drag_feedback.isVisible()
    preview.close()


def test_watermark_hover_and_drag_use_matching_affordance_without_hover_mutation() -> None:
    app = _app()
    preview = PreviewWidget(); preview.resize(480, 420); preview.show(); app.processEvents()
    placement = WatermarkPlacement(0, 20, 30, 60, 30, "Boa", "sugestão")
    preview.set_composition(
        Image.new("RGB", (200, 200), "white"), [], watermark_placement=placement,
        editable_watermark_index=0, watermark_output_height=200,
    )
    app.processEvents()
    spy = QSignalSpy(preview.watermarkMoveRequested)
    start = preview.mapFromScene(QPointF(50, 45))

    _hover(preview, start)
    app.processEvents()
    assert preview.cursor().shape() == Qt.CursorShape.SizeAllCursor
    assert preview._watermark_handle is not None
    assert preview._watermark_placement is not None
    assert (preview._watermark_placement.x, preview._watermark_placement.y) == (20, 30)
    assert spy.count() == 0

    target = preview.mapFromScene(QPointF(100, 100))
    QTest.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(preview.viewport(), target)
    app.processEvents()
    assert preview._drag_feedback is not None and preview._drag_feedback.isVisible()
    assert preview._drag_feedback_text is not None and "X:" in preview._drag_feedback_text.toPlainText()
    QTest.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
    app.processEvents()
    assert spy.count() == 1
    assert "Arraste para reposicionar" in preview._watermark_item.toolTip()  # type: ignore[union-attr]
    preview.close()
