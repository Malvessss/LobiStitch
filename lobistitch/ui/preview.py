from __future__ import annotations

from dataclasses import dataclass

from PIL import Image
from PIL.ImageQt import toqimage
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetricsF, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QGraphicsItem, QGraphicsLineItem, QGraphicsPixmapItem, QGraphicsPolygonItem,
    QGraphicsRectItem, QGraphicsScene, QGraphicsTextItem, QGraphicsView,
)

from ..models import CutCandidate, CutStatus, InheritedRisk, ProtectedRegion, SemanticRegion, WatermarkPlacement


def _rect_intersects(first: tuple[int, int, int, int], second: tuple[int, int, int, int]) -> bool:
    return first[0] < second[2] and first[2] > second[0] and first[1] < second[3] and first[3] > second[1]


@dataclass
class _MarkerLabel:
    text: str
    target_y: float
    color: str
    priority: int
    kind: str = "line"
    context_end_y: float | None = None
    marker_id: str | None = None


class PreviewWidget(QGraphicsView):
    zoomChanged = Signal(int)
    navigateRelative = Signal(int)
    cutPositionPreviewed = Signal(int, int, str)
    cutMoveRequested = Signal(int, int)
    watermarkPositionPreviewed = Signal(int, int, int, str)
    watermarkMoveRequested = Signal(int, int, int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(self.renderHints())
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setBackgroundBrush(QColor("#252525"))
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        # A vertical bar can appear after the first scene layout and narrow the
        # viewport by one scrollbar width.  Reflow once for that geometry change
        # instead of reacting to every scroll position.
        self.verticalScrollBar().rangeChanged.connect(lambda _minimum, _maximum: self._layout_marker_labels())
        self.horizontalScrollBar().rangeChanged.connect(lambda _minimum, _maximum: self._layout_marker_labels())
        self._image_size: tuple[int, int] | None = None
        self._zoom_percent = 100
        self._layer_items: dict[str, list[QGraphicsItem]] = {"text": [], "balloon": [], "inherited": [], "protected": [], "watermark": []}
        self._cut_lines: dict[int, QGraphicsLineItem] = {}
        self._marker_labels: list[_MarkerLabel] = []
        self._marker_label_items: list[QGraphicsRectItem] = []
        self._marker_label_text_items: list[QGraphicsTextItem] = []
        self._marker_layout_snapshot: list[dict[str, object]] = []
        self._marker_coincidence_pixels = 6
        self._cut_scale = 1.0
        self._segment_start_y = 0
        self._editable_cut_index: int | None = None
        self._edit_min_y = 0
        self._edit_max_y = 0
        self._dragging_cut = False
        self._editable_cut_reference_y: int | None = None
        self._hovered_cut_index: int | None = None
        self._cut_handle: QGraphicsRectItem | None = None
        self._cut_handle_text: QGraphicsTextItem | None = None
        self._hard_ranges: list[tuple[int, int]] = []
        self._soft_ranges: list[tuple[int, int]] = []
        self._unanalyzed_ranges: list[tuple[int, int]] = []
        self._protection_regions: list[ProtectedRegion] = []
        self._soft_regions: list[SemanticRegion] = []
        self._watermark_placement: WatermarkPlacement | None = None
        self._editable_watermark_index: int | None = None
        self._watermark_output_height = 0
        self._watermark_item: QGraphicsRectItem | None = None
        self._dragging_watermark = False
        self._watermark_hovered = False
        self._watermark_handle: QGraphicsRectItem | None = None
        self._watermark_handle_text: QGraphicsTextItem | None = None
        self._watermark_selected = False
        self._watermark_snap_enabled = True
        self._watermark_snap_tolerance = 8
        self._drag_feedback: QGraphicsRectItem | None = None
        self._drag_feedback_text: QGraphicsTextItem | None = None
        self.viewport().installEventFilter(self)

    def clear_preview(self) -> None:
        self._scene.clear()
        self._marker_labels = []
        self._marker_label_items = []
        self._marker_label_text_items = []
        self._marker_layout_snapshot = []
        self._cut_handle = None
        self._cut_handle_text = None
        self._watermark_handle = None
        self._watermark_handle_text = None
        self._drag_feedback = None
        self._drag_feedback_text = None
        self._image_size = None
        self.resetTransform()
        self._zoom_percent = 100
        self.zoomChanged.emit(self._zoom_percent)

    def set_composition(
        self,
        image: Image.Image,
        cuts: list[CutCandidate],
        segment_start_y: int = 0,
        semantic_regions: list[SemanticRegion] | None = None,
        inherited_risks: list[InheritedRisk] | None = None,
        protection_regions: list[ProtectedRegion] | None = None,
        cut_indices: list[int] | None = None,
        editable_cut_index: int | None = None,
        edit_min_y: int | None = None,
        edit_max_y: int | None = None,
        maximum_height_y: int | None = None,
        unanalyzed_ranges: list[tuple[int, int]] | None = None,
        watermark_placement: WatermarkPlacement | None = None,
        show_watermark_analysis: bool = False,
        editable_watermark_index: int | None = None,
        watermark_output_height: int | None = None,
        watermark_snap_enabled: bool = True,
        watermark_snap_tolerance: int = 8,
    ) -> None:
        self._scene.clear()
        self._layer_items = {"text": [], "balloon": [], "inherited": [], "protected": [], "watermark": []}
        self._marker_labels = []
        self._marker_label_items = []
        self._marker_label_text_items = []
        self._marker_layout_snapshot = []
        self._cut_handle = None
        self._cut_handle_text = None
        self._watermark_handle = None
        self._watermark_handle_text = None
        self._drag_feedback = None
        self._drag_feedback_text = None
        self._hovered_cut_index = None
        self._watermark_hovered = False
        display = image.copy()
        display.thumbnail((2200, 12000))
        scale = display.height / image.height
        self._cut_scale = scale
        self._segment_start_y = segment_start_y
        self._editable_cut_index = editable_cut_index
        self._editable_cut_reference_y = None
        self._edit_min_y = segment_start_y if edit_min_y is None else edit_min_y
        self._edit_max_y = segment_start_y + image.height if edit_max_y is None else edit_max_y
        self._cut_lines = {}
        self._hard_ranges = [(region.y1, region.y2) for region in protection_regions or []]
        self._protection_regions = list(protection_regions or [])
        self._soft_ranges = [
            (region.y1, region.y2)
            for region in semantic_regions or []
            if region.metadata.get("protection_strength") != "hard"
        ]
        self._soft_regions = [
            region for region in semantic_regions or []
            if region.metadata.get("protection_strength") != "hard"
        ]
        self._unanalyzed_ranges = unanalyzed_ranges or []
        self._watermark_placement = watermark_placement
        self._editable_watermark_index = editable_watermark_index
        self._watermark_output_height = watermark_output_height or image.height
        self._watermark_item = None
        self._watermark_selected = False
        self._watermark_snap_enabled = watermark_snap_enabled
        self._watermark_snap_tolerance = max(0, watermark_snap_tolerance)
        pixmap = QPixmap.fromImage(toqimage(display))
        self._scene.addItem(QGraphicsPixmapItem(pixmap))
        self._image_size = image.size
        indices = cut_indices or list(range(len(cuts)))
        for cut_index, cut in zip(indices, cuts):
            local_y = cut.suggested_y - segment_start_y
            y = max(0, min(display.height - 1, local_y * scale))
            ideal_local_y = cut.ideal_y - segment_start_y
            if 0 <= ideal_local_y <= image.height:
                ideal_y = ideal_local_y * scale
                ideal = QGraphicsLineItem(0, ideal_y, display.width, ideal_y)
                ideal_pen = QPen(QColor("#c2c8d0"), 1, Qt.PenStyle.DashLine)
                ideal_pen.setCosmetic(True)
                ideal.setPen(ideal_pen)
                ideal.setZValue(18)
                ideal.setToolTip(
                    f"Ponto ideal: y={cut.ideal_y}. É a altura desejada antes da busca por uma linha mais segura."
                )
                self._scene.addItem(ideal)
                self._queue_marker_label("PONTO IDEAL", ideal_y, "#c2c8d0", priority=2)

            if y < display.height - 1:
                next_output = QGraphicsRectItem(0, y, display.width, display.height - y)
                next_fill = QColor("#4f7fb3")
                next_fill.setAlpha(42)
                next_output.setBrush(QBrush(next_fill))
                next_output.setPen(QPen(Qt.PenStyle.NoPen))
                next_output.setZValue(9)
                next_output.setToolTip(
                    "Próxima saída: este trecho aparece apenas como contexto e não pertence ao arquivo atual."
                )
                self._scene.addItem(next_output)
                self._queue_marker_label(
                    "PRÓXIMA SAÍDA", y, "#b8d8ff", priority=4,
                    kind="context", context_end_y=display.height,
                )

            safety = self._safety_at(cut.suggested_y)
            if safety == "hard_protection":
                color = "#ff4d5a"
            elif cut.status is CutStatus.HIGH_RISK:
                color = "#ff4d5a"
            elif cut.status is CutStatus.REVIEWED_ACCEPTED and cut.review_level == "high":
                color = "#ff4d5a"
            elif safety in {"risk", "not_analyzed"} or (cut.risk is not None and cut.risk > 0.18) or cut.status in {
                CutStatus.UNCERTAIN, CutStatus.NEEDS_REVIEW_NO_SAFE_LINE,
                CutStatus.NEEDS_REVIEW_LOW_CONFIDENCE,
            }:
                color = "#e6b422" if safety != "not_analyzed" else "#58a6ff"
            else:
                color = "#38d27a"
            line = QGraphicsLineItem(0, y, display.width, y)
            pen = QPen(QColor(color), 3)
            pen.setCosmetic(True)
            line.setPen(pen)
            line.setZValue(24)
            line.setToolTip(
                f"Corte real: y={cut.suggested_y} — {cut.status.user_label}. "
                "O arquivo atual termina exatamente nesta linha."
            )
            self._scene.addItem(line)
            cut_label = "CORTE REAL · Manual" if cut.status is CutStatus.MANUAL else "CORTE REAL"
            self._queue_marker_label(cut_label, y, color, priority=0, marker_id=f"cut:{cut_index}")
            self._cut_lines[cut_index] = line
            if cut_index == editable_cut_index:
                self._editable_cut_reference_y = cut.automatic_y if cut.automatic_y is not None else cut.ideal_y
        if maximum_height_y is not None and segment_start_y <= maximum_height_y <= segment_start_y + image.height:
            local_limit = (maximum_height_y - segment_start_y) * scale
            limit = QGraphicsLineItem(0, local_limit, display.width, local_limit)
            limit_pen = QPen(QColor("#ff6b6b"), 2, Qt.PenStyle.DashLine)
            limit_pen.setCosmetic(True)
            limit.setPen(limit_pen)
            limit.setZValue(17)
            limit.setToolTip(f"Limite máximo configurado para esta saída: y={maximum_height_y}")
            self._scene.addItem(limit)
            self._queue_marker_label("LIMITE MÁXIMO", local_limit, "#ff8a8a", priority=3)
        for region in semantic_regions or []:
            tooltip = f"{region.kind} · {region.confidence:.2f} · {region.detector}"
            polygons = region.metadata.get("mask_polygons") if region.kind == "balloon" else None
            if isinstance(polygons, list) and polygons:
                strength = region.metadata.get("protection_strength", "soft")
                tooltip += f" · máscara {strength} · margem {region.metadata.get('safety_margin', 0)} px"
                for polygon in polygons:
                    self._add_mask_polygon(polygon, segment_start_y, scale, tooltip, strength == "hard")
            else:
                self._add_region(region.x1, region.y1, region.x2, region.y2, segment_start_y, scale, region.kind, "#31c6ff" if region.kind == "text" else "#e05bff", tooltip)
        for risk in inherited_risks or []:
            self._add_region(0, risk.y1, image.width, risk.y2, segment_start_y, scale, "inherited", "#ff9f2f", risk.reason)
        for region in protection_regions or []:
            self._add_region(region.x1, region.y1, region.x2, region.y2, segment_start_y, scale, "protected", "#63e66f", f"Proteção: {region.kind} · {region.source}")
        if watermark_placement is not None and (show_watermark_analysis or editable_watermark_index is not None) and watermark_placement.width and watermark_placement.height:
            visible_x = watermark_placement.x + watermark_placement.visible_left
            visible_y = watermark_placement.y + watermark_placement.visible_top
            item = QGraphicsRectItem(
                visible_x * scale, visible_y * scale,
                watermark_placement.visible_width * scale, watermark_placement.visible_height * scale,
            )
            color = self._watermark_color(watermark_placement.x, watermark_placement.y)
            pen = QPen(QColor(color), 2, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            item.setPen(pen)
            item.setToolTip(f"Marca d'água: {watermark_placement.status} — {watermark_placement.reason}")
            self._scene.addItem(item)
            self._layer_items["watermark"].append(item)
            self._watermark_item = item
        self.setSceneRect(self._scene.itemsBoundingRect())
        self.reset_zoom()

    def _queue_marker_label(
        self,
        text: str,
        target_y: float,
        color: str,
        *,
        priority: int,
        kind: str = "line",
        context_end_y: float | None = None,
        marker_id: str | None = None,
    ) -> None:
        """Queue labels first so their visual layout can be solved together."""
        self._marker_labels.append(
            _MarkerLabel(text, target_y, color, priority, kind, context_end_y, marker_id)
        )

    def marker_layout_snapshot(self) -> list[dict[str, object]]:
        """Expose calculated label geometry for deterministic UI regressions."""
        return [dict(item) for item in self._marker_layout_snapshot]

    def _marker_metrics(self, text: str) -> tuple[float, float]:
        metrics = QFontMetricsF(self.font())
        lines = text.splitlines() or [text]
        width = max(metrics.horizontalAdvance(line) for line in lines)
        height = metrics.lineSpacing() * len(lines)
        return max(36.0, width + 10.0), max(18.0, height + 5.0)

    def _add_device_label(
        self,
        text: str,
        color: str,
        view_x: float,
        view_y: float,
        *,
        tooltip: str,
        z_value: float = 30,
    ) -> tuple[QGraphicsRectItem, QGraphicsTextItem, float, float]:
        width, height = self._marker_metrics(text)
        background = QGraphicsRectItem(0, 0, width, height)
        background.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        background.setZValue(z_value)
        background.setBrush(QBrush(QColor(21, 25, 31, 224)))
        border = QColor(color)
        border.setAlpha(190)
        pen = QPen(border, 1)
        pen.setCosmetic(True)
        background.setPen(pen)
        background.setToolTip(tooltip)
        text_item = QGraphicsTextItem(text)
        text_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
        text_item.document().setDocumentMargin(0)
        text_item.setDefaultTextColor(QColor(color))
        text_item.setZValue(z_value + 1)
        text_item.setToolTip(tooltip)
        background.setPos(self.mapToScene(QPoint(round(view_x), round(view_y))))
        text_item.setPos(self.mapToScene(QPoint(round(view_x + 5), round(view_y + 2))))
        self._scene.addItem(background)
        self._scene.addItem(text_item)
        return background, text_item, width, height

    @staticmethod
    def _rectangles_overlap(
        first: tuple[float, float, float, float], second: tuple[float, float, float, float]
    ) -> bool:
        return first[0] < second[0] + second[2] and first[0] + first[2] > second[0] and first[1] < second[1] + second[3] and first[1] + first[3] > second[1]

    def _normal_marker_groups(self) -> list[list[tuple[_MarkerLabel, float]]]:
        markers = [
            (marker, float(self.mapFromScene(QPointF(0, marker.target_y)).y()))
            for marker in self._marker_labels
            if marker.kind == "line"
        ]
        markers.sort(key=lambda pair: pair[1])
        groups: list[list[tuple[_MarkerLabel, float]]] = []
        for marker, view_y in markers:
            if groups and abs(view_y - groups[-1][-1][1]) <= self._marker_coincidence_pixels:
                groups[-1].append((marker, view_y))
            else:
                groups.append([(marker, view_y)])
        return groups

    def _candidate_label_tops(self, anchor_y: float, height: float, priority: int) -> list[float]:
        above = anchor_y - height - 5
        below = anchor_y + 5
        # The real cut is placed first and preferentially above its solid line.
        if priority == 0:
            return [above, below, anchor_y - 2 * height - 9, anchor_y + height + 9]
        return [below, above, anchor_y + height + 9, anchor_y - 2 * height - 9, anchor_y + 2 * height + 13]

    def _clamp_visible_label_top(self, top: float, height: float, anchor_y: float) -> float:
        viewport_height = max(180, self.viewport().height())
        if -height <= anchor_y <= viewport_height + height:
            return max(4.0, min(top, max(4.0, viewport_height - height - 4.0)))
        return top

    def _layout_marker_labels(self) -> None:
        """Lay out marker captions in view pixels without ever moving their lines."""
        for item in self._marker_label_items:
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        for item in self._marker_label_text_items:
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        self._marker_label_items = []
        self._marker_label_text_items = []
        self._marker_layout_snapshot = []
        if not self._marker_labels:
            return

        viewport_width = max(1, self.viewport().width())

        placed: list[tuple[float, float, float, float]] = []
        groups = self._normal_marker_groups()
        solved: list[tuple[list[tuple[_MarkerLabel, float]], str, str, int, float]] = []
        for group in groups:
            ordered = sorted(group, key=lambda pair: pair[0].priority)
            text = " · ".join(marker.text for marker, _view_y in ordered)
            # A combined label must still fit a narrow viewport.  Stacking its
            # own concepts is preferable to hiding the real cut or overflowing.
            if len(ordered) > 1 and self._marker_metrics(text)[0] > viewport_width - 16:
                text = "\n".join(marker.text for marker, _view_y in ordered)
            color = ordered[0][0].color
            priority = ordered[0][0].priority
            anchor_y = ordered[0][1]
            solved.append((ordered, text, color, priority, anchor_y))

        for group, text, color, priority, anchor_y in sorted(solved, key=lambda item: item[3]):
            width, height = self._marker_metrics(text)
            x = 8.0
            candidates = [
                self._clamp_visible_label_top(top, height, anchor_y)
                for top in self._candidate_label_tops(anchor_y, height, priority)
            ]
            top = candidates[-1]
            for candidate in candidates:
                rect = (x, candidate, width, height)
                if not any(self._rectangles_overlap(rect, existing) for existing in placed):
                    top = candidate
                    break
            else:
                nearby_bottom = max((existing[1] + existing[3] for existing in placed), default=anchor_y)
                top = self._clamp_visible_label_top(max(anchor_y + 5, nearby_bottom + 4), height, anchor_y)
            background, text_item, width, height = self._add_device_label(
                text, color, x, top, tooltip=text.title(), z_value=30,
            )
            self._marker_label_items.append(background)
            self._marker_label_text_items.append(text_item)
            placed.append((x, top, width, height))
            self._marker_layout_snapshot.append({
                "text": text, "anchor_y": anchor_y, "label_y": top,
                "x": x, "width": width, "height": height,
                "combined": len(group) > 1, "kind": "line",
            })

        for marker in (item for item in self._marker_labels if item.kind == "context"):
            width, height = self._marker_metrics(marker.text)
            top_edge = float(self.mapFromScene(QPointF(0, marker.target_y)).y())
            bottom_edge = float(self.mapFromScene(QPointF(0, marker.context_end_y or marker.target_y)).y())
            context_top, context_bottom = sorted((top_edge, bottom_edge))
            x = max(8.0, viewport_width - width - 8.0)
            text = marker.text
            if context_bottom - context_top < height + 12:
                text = "PRÓXIMA"
                width, height = self._marker_metrics(text)
                x = max(8.0, viewport_width - width - 8.0)
            candidates = [
                max(context_top + 8, min(context_top + 18, context_bottom - height - 4)),
                context_top + height + 12,
                context_bottom - height - 4,
            ]
            top = candidates[-1]
            for candidate in candidates:
                candidate = self._clamp_visible_label_top(candidate, height, context_top)
                rect = (x, candidate, width, height)
                if not any(self._rectangles_overlap(rect, existing) for existing in placed):
                    top = candidate
                    break
            background, text_item, width, height = self._add_device_label(
                text, marker.color, x, top, tooltip="Próxima saída: contexto não exportado.", z_value=29,
            )
            self._marker_label_items.append(background)
            self._marker_label_text_items.append(text_item)
            self._marker_layout_snapshot.append({
                "text": text, "anchor_y": top_edge, "label_y": top,
                "x": x, "width": width, "height": height,
                "combined": False, "kind": "context",
            })

    def _add_mask_polygon(self, polygon: list[list[float]], start_y: int, scale: float, tooltip: str, hard: bool) -> None:
        if not self._image_size or len(polygon) < 3:
            return
        width, height = self._image_size
        points = QPolygonF(
            [
                QPointF(max(0.0, min(width, float(point[0]))) * scale, max(0.0, min(height, float(point[1]) - start_y)) * scale)
                for point in polygon
            ]
        )
        item = QGraphicsPolygonItem(points)
        color = QColor("#e05bff")
        pen = QPen(color, 2)
        pen.setCosmetic(True)
        if not hard:
            pen.setStyle(Qt.PenStyle.DashLine)
        item.setPen(pen)
        fill = QColor(color)
        fill.setAlpha(72 if hard else 28)
        item.setBrush(QBrush(fill))
        item.setToolTip(tooltip)
        self._scene.addItem(item)
        self._layer_items["balloon"].append(item)

    def _add_region(self, x1: int, y1: int, x2: int, y2: int, start_y: int, scale: float, layer: str, color: str, tooltip: str) -> None:
        local_y1 = max(0, y1 - start_y)
        local_y2 = min(self._image_size[1] if self._image_size else y2, y2 - start_y)
        if local_y2 <= local_y1:
            return
        item = QGraphicsRectItem(x1 * scale, local_y1 * scale, max(1, (x2 - x1) * scale), max(1, (local_y2 - local_y1) * scale))
        pen = QPen(QColor(color), 2)
        pen.setCosmetic(True)
        item.setPen(pen)
        item.setToolTip(tooltip)
        self._scene.addItem(item)
        self._layer_items.setdefault(layer, []).append(item)

    def set_layer_visible(self, layer: str, visible: bool) -> None:
        for item in self._layer_items.get(layer, []):
            item.setVisible(visible)

    def zoom_in(self) -> None:
        self._set_zoom(min(800, self._zoom_percent + 25))

    def zoom_out(self) -> None:
        self._set_zoom(max(25, self._zoom_percent - 25))

    def set_zoom_percent(self, percent: int) -> None:
        self._set_zoom(max(25, min(800, percent)))

    def reset_zoom(self) -> None:
        if self.sceneRect().isNull():
            return
        self.resetTransform()
        scene_width = max(1.0, self.sceneRect().width())
        available_width = max(1, self.viewport().width() - 18)
        factor = available_width / scene_width
        self.scale(factor, factor)
        self._zoom_percent = 100
        self.zoomChanged.emit(self._zoom_percent)
        self._layout_marker_labels()

    def center_global_y(self, global_y: int) -> None:
        if self._image_size:
            local_y = (global_y - self._segment_start_y) * self._cut_scale
            self.centerOn(self.sceneRect().width() / 2, local_y)

    def scroll_to_top(self) -> None:
        self.verticalScrollBar().setValue(self.verticalScrollBar().minimum())

    def scroll_to_bottom(self) -> None:
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def wheelEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_in() if event.angleDelta().y() > 0 else self.zoom_out()
            event.accept()
            return
        direction = 1 if event.angleDelta().y() < 0 else -1
        scrollbar = self.verticalScrollBar()
        at_boundary = (direction > 0 and scrollbar.value() >= scrollbar.maximum()) or (direction < 0 and scrollbar.value() <= scrollbar.minimum())
        if at_boundary:
            self.navigateRelative.emit(direction)
            event.accept()
            return
        super().wheelEvent(event)

    def _global_y_from_event(self, event) -> int:  # type: ignore[no-untyped-def]
        scene_y = self.mapToScene(event.position().toPoint()).y()
        value = self._segment_start_y + round(scene_y / max(1e-9, self._cut_scale))
        return max(self._edit_min_y, min(self._edit_max_y, value))

    def _safety_at(self, global_y: int) -> str:
        if any(start <= global_y < end for start, end in self._unanalyzed_ranges):
            return "not_analyzed"
        if any(start <= global_y < end for start, end in self._hard_ranges):
            return "hard_protection"
        if any(start <= global_y < end for start, end in self._soft_ranges):
            return "risk"
        return "safe"

    def _remove_overlay_item(
        self, item: QGraphicsRectItem | None, text_item: QGraphicsTextItem | None = None
    ) -> None:
        if item is not None and item.scene() is self._scene:
            self._scene.removeItem(item)
        if text_item is not None and text_item.scene() is self._scene:
            self._scene.removeItem(text_item)

    def _set_cut_handle(self, cut_index: int | None) -> None:
        self._remove_overlay_item(self._cut_handle, self._cut_handle_text)
        self._cut_handle = None
        self._cut_handle_text = None
        if cut_index is None or cut_index not in self._cut_lines:
            return
        line_y = self._cut_lines[cut_index].line().y1()
        view_y = self.mapFromScene(QPointF(0, line_y)).y()
        background, text_item, width, height = self._add_device_label(
            "↕", "#f5f8fc", self.viewport().width() / 2 - 12, view_y - 11,
            tooltip="Arraste para ajustar o corte", z_value=36,
        )
        background.setRect(0, 0, max(24, width), max(22, height))
        self._cut_handle = background
        self._cut_handle_text = text_item

    def _set_watermark_handle(self, visible: bool) -> None:
        self._remove_overlay_item(self._watermark_handle, self._watermark_handle_text)
        self._watermark_handle = None
        self._watermark_handle_text = None
        if not visible or self._watermark_item is None:
            return
        center = self._watermark_item.rect().center()
        view_point = self.mapFromScene(center)
        background, text_item, width, height = self._add_device_label(
            "✥", "#f5f8fc", view_point.x() - 12, view_point.y() - 11,
            tooltip="Arraste para reposicionar", z_value=36,
        )
        background.setRect(0, 0, max(24, width), max(22, height))
        self._watermark_handle = background
        self._watermark_handle_text = text_item

    def _set_cut_hover(self, cut_index: int | None) -> None:
        if self._hovered_cut_index == cut_index:
            return
        if self._hovered_cut_index is not None and self._hovered_cut_index in self._cut_lines:
            previous = self._cut_lines[self._hovered_cut_index]
            pen = previous.pen()
            pen.setWidth(3)
            pen.setStyle(Qt.PenStyle.SolidLine)
            previous.setPen(pen)
            previous.setToolTip("Corte real: arraste para ajustar o corte")
        self._hovered_cut_index = cut_index
        self._set_cut_handle(cut_index)
        if cut_index is None:
            return
        line = self._cut_lines[cut_index]
        pen = line.pen()
        pen.setWidth(4)
        pen.setStyle(Qt.PenStyle.SolidLine)
        line.setPen(pen)
        line.setToolTip("Arraste para ajustar o corte")

    def _set_watermark_hover(self, hovered: bool) -> None:
        if self._watermark_hovered == hovered:
            return
        self._watermark_hovered = hovered
        self._set_watermark_handle(hovered)
        if self._watermark_item is None:
            return
        color = self._watermark_item.pen().color()
        pen = QPen(color, 3 if hovered else 2, Qt.PenStyle.SolidLine if hovered else Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        self._watermark_item.setPen(pen)
        self._watermark_item.setToolTip(
            "Arraste para reposicionar" if hovered else "Marca d'água: arraste para reposicionar"
        )

    def _update_hover_affordance(self, event) -> None:  # type: ignore[no-untyped-def]
        scene_point = self.mapToScene(event.position().toPoint())
        if self._editable_watermark_index is not None and self._watermark_item is not None:
            tolerance = 8 / max(1e-9, self.transform().m22())
            if self._watermark_item.rect().adjusted(-tolerance, -tolerance, tolerance, tolerance).contains(scene_point):
                self._set_cut_hover(None)
                self._set_watermark_hover(True)
                self.setCursor(Qt.CursorShape.SizeAllCursor)
                return
        if self._editable_cut_index is not None and self._editable_cut_index in self._cut_lines:
            line = self._cut_lines[self._editable_cut_index]
            tolerance = 10 / max(1e-9, self.transform().m22())
            if abs(scene_point.y() - line.line().y1()) <= tolerance:
                self._set_watermark_hover(False)
                self._set_cut_hover(self._editable_cut_index)
                self.setCursor(Qt.CursorShape.SizeVerCursor)
                return
        self._set_cut_hover(None)
        self._set_watermark_hover(False)
        self.unsetCursor()

    def _show_drag_feedback(self, text: str, color: str, scene_y: float) -> None:
        if self._drag_feedback is None or self._drag_feedback_text is None:
            background, text_item, _width, _height = self._add_device_label(
                text, color, 8, 8, tooltip=text, z_value=37,
            )
            self._drag_feedback = background
            self._drag_feedback_text = text_item
        else:
            self._drag_feedback_text.setPlainText(text)
            self._drag_feedback_text.document().setDocumentMargin(0)
            width, height = self._marker_metrics(text)
            self._drag_feedback.setRect(0, 0, width, height)
            border = QColor(color); border.setAlpha(190)
            self._drag_feedback.setPen(QPen(border, 1))
            self._drag_feedback_text.setDefaultTextColor(QColor(color))
        assert self._drag_feedback is not None
        width = self._drag_feedback.rect().width()
        height = self._drag_feedback.rect().height()
        view_y = self.mapFromScene(QPointF(0, scene_y)).y()
        x = max(8.0, self.viewport().width() - width - 8.0)
        y = max(4.0, min(view_y - height - 8.0, max(4.0, self.viewport().height() - height - 4.0)))
        self._drag_feedback.setPos(self.mapToScene(QPoint(round(x), round(y))))
        if self._drag_feedback_text is not None:
            self._drag_feedback_text.setPos(self.mapToScene(QPoint(round(x + 5), round(y + 2))))
        self._drag_feedback.setVisible(True)

    def _hide_drag_feedback(self) -> None:
        if self._drag_feedback is not None:
            self._drag_feedback.setVisible(False)

    def _watermark_color(self, x: int, y: int) -> str:
        placement = self._watermark_placement
        if placement is None:
            return "#38d27a"
        rect = (
            x + placement.visible_left, y + placement.visible_top + self._segment_start_y,
            x + placement.visible_left + placement.visible_width, y + placement.visible_top + placement.visible_height + self._segment_start_y,
        )
        if any(_rect_intersects(rect, (region.x1, region.y1, region.x2, region.y2)) for region in self._protection_regions):
            return "#ff4d5a"
        if any(start < rect[3] and end > rect[1] for start, end in self._unanalyzed_ranges):
            return "#58a6ff"
        if any(_rect_intersects(rect, (region.x1, region.y1, region.x2, region.y2)) for region in self._soft_regions):
            return "#e6b422"
        return "#38d27a"

    def _watermark_position_from_event(self, event) -> tuple[int, int]:  # type: ignore[no-untyped-def]
        placement = self._watermark_placement
        assert placement is not None
        point = self.mapToScene(event.position().toPoint())
        visible_x = round(point.x() / max(1e-9, self._cut_scale) - placement.visible_width / 2)
        visible_y = round(point.y() / max(1e-9, self._cut_scale) - placement.visible_height / 2)
        max_x = max(0, self._image_size[0] - placement.visible_width)
        max_y = max(0, self._watermark_output_height - placement.visible_height)
        visible_x, visible_y = max(0, min(max_x, visible_x)), max(0, min(max_y, visible_y))
        if self._watermark_snap_enabled:
            tolerance = self._watermark_snap_tolerance
            if visible_x <= tolerance: visible_x = 0
            elif max_x - visible_x <= tolerance: visible_x = max_x
            if visible_y <= tolerance: visible_y = 0
            elif max_y - visible_y <= tolerance: visible_y = max_y
        return visible_x - placement.visible_left, visible_y - placement.visible_top

    def _update_watermark_rect(self, x: int, y: int) -> None:
        if self._watermark_item is None or self._watermark_placement is None or self._editable_watermark_index is None:
            return
        visible_x = x + self._watermark_placement.visible_left
        visible_y = y + self._watermark_placement.visible_top
        self._watermark_item.setRect(visible_x * self._cut_scale, visible_y * self._cut_scale, self._watermark_placement.visible_width * self._cut_scale, self._watermark_placement.visible_height * self._cut_scale)
        color = self._watermark_color(x, y)
        pen = QPen(QColor(color), 3)
        pen.setCosmetic(True)
        self._watermark_item.setPen(pen)
        self._watermark_placement = WatermarkPlacement(
            **{**self._watermark_placement.__dict__, "x": x, "y": y}
        )
        if self._watermark_hovered:
            self._set_watermark_handle(True)
        safety = {"#38d27a": "safe", "#e6b422": "risk", "#ff4d5a": "hard_protection", "#58a6ff": "not_analyzed"}[color]
        self.watermarkPositionPreviewed.emit(self._editable_watermark_index, x, y, safety)
        if self._dragging_watermark:
            self._show_drag_feedback(f"X: {x:,} px · Y: {y:,} px", color, y * self._cut_scale)

    def _update_drag_line(self, global_y: int) -> None:
        if self._editable_cut_index is None or self._editable_cut_index not in self._cut_lines:
            return
        line = self._cut_lines[self._editable_cut_index]
        local_y = (global_y - self._segment_start_y) * self._cut_scale
        line.setLine(0, local_y, self.sceneRect().width(), local_y)
        safety = self._safety_at(global_y)
        color = {"safe": "#38d27a", "risk": "#e6b422", "hard_protection": "#ff4d5a", "not_analyzed": "#58a6ff"}[safety]
        pen = QPen(QColor(color), 3)
        pen.setCosmetic(True)
        line.setPen(pen)
        line.setToolTip(f"Corte global y={global_y} · {safety}")
        marker_id = f"cut:{self._editable_cut_index}"
        for marker in self._marker_labels:
            if marker.marker_id == marker_id:
                marker.target_y = local_y
                break
        self._layout_marker_labels()
        self._set_cut_handle(self._editable_cut_index)
        reference_y = self._editable_cut_reference_y if self._editable_cut_reference_y is not None else global_y
        displacement = global_y - reference_y
        sign = "+" if displacement >= 0 else "−"
        self._show_drag_feedback(
            f"Y: {global_y:,} px · Deslocamento: {sign}{abs(displacement):,} px",
            color, local_y,
        )
        self.cutPositionPreviewed.emit(self._editable_cut_index, global_y, safety)

    def mousePressEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.MouseButton.LeftButton and self._editable_watermark_index is not None and self._watermark_item is not None:
            scene_point = self.mapToScene(event.position().toPoint())
            rect = self._watermark_item.rect()
            tolerance = 8 / max(1e-9, self.transform().m22())
            if rect.adjusted(-tolerance, -tolerance, tolerance, tolerance).contains(scene_point):
                self._dragging_watermark = True
                self._watermark_selected = True
                self.setFocus()
                self.setDragMode(QGraphicsView.DragMode.NoDrag)
                self._set_cut_hover(None)
                self._set_watermark_hover(True)
                self.setCursor(Qt.CursorShape.SizeAllCursor)
                x, y = self._watermark_position_from_event(event)
                self._update_watermark_rect(x, y)
                event.accept()
                return
        if event.button() == Qt.MouseButton.LeftButton and self._editable_cut_index in self._cut_lines:
            line = self._cut_lines[self._editable_cut_index]
            scene_y = self.mapToScene(event.position().toPoint()).y()
            tolerance = 10 / max(1e-9, self.transform().m22())
            if abs(scene_y - line.line().y1()) <= tolerance:
                self._dragging_cut = True
                self.setDragMode(QGraphicsView.DragMode.NoDrag)
                self._set_watermark_hover(False)
                self._set_cut_hover(self._editable_cut_index)
                self.setCursor(Qt.CursorShape.SizeVerCursor)
                self._update_drag_line(self._global_y_from_event(event))
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._dragging_watermark:
            x, y = self._watermark_position_from_event(event)
            self._update_watermark_rect(x, y)
            event.accept()
            return
        if self._dragging_cut:
            self._update_drag_line(self._global_y_from_event(event))
            event.accept()
            return
        self._update_hover_affordance(event)
        super().mouseMoveEvent(event)

    def viewportEvent(self, event) -> bool:  # type: ignore[no-untyped-def]
        # QGraphicsView delivers pointer movement through its viewport.  Doing
        # the lightweight hover hit-test here keeps real mouse input and Qt's
        # synthetic tests on the same interaction path.
        if event.type() == QEvent.Type.MouseMove and not self._dragging_cut and not self._dragging_watermark:
            self._update_hover_affordance(event)
        return super().viewportEvent(event)

    def eventFilter(self, watched, event) -> bool:  # type: ignore[no-untyped-def]
        if watched is self.viewport() and event.type() == QEvent.Type.Resize:
            self._layout_marker_labels()
        return super().eventFilter(watched, event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._dragging_watermark and event.button() == Qt.MouseButton.LeftButton:
            self._dragging_watermark = False
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            x, y = self._watermark_position_from_event(event)
            self._update_watermark_rect(x, y)
            assert self._editable_watermark_index is not None
            self.watermarkMoveRequested.emit(self._editable_watermark_index, x, y)
            self._hide_drag_feedback()
            self._update_hover_affordance(event)
            event.accept()
            return
        if self._dragging_cut and event.button() == Qt.MouseButton.LeftButton:
            self._dragging_cut = False
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            global_y = self._global_y_from_event(event)
            assert self._editable_cut_index is not None
            self.cutMoveRequested.emit(self._editable_cut_index, global_y)
            self._hide_drag_feedback()
            self._update_hover_affordance(event)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if not self._dragging_cut and not self._dragging_watermark:
            self._set_cut_hover(None)
            self._set_watermark_hover(False)
            self.unsetCursor()
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._watermark_selected and self._watermark_placement is not None and self._editable_watermark_index is not None:
            directions = {
                Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1),
            }
            if event.key() in directions:
                step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
                dx, dy = directions[event.key()]
                placement = self._watermark_placement
                max_x = max(0, self._image_size[0] - placement.visible_width)
                max_y = max(0, self._watermark_output_height - placement.visible_height)
                x = max(0, min(max_x, placement.x + placement.visible_left + dx * step)) - placement.visible_left
                y = max(0, min(max_y, placement.y + placement.visible_top + dy * step)) - placement.visible_top
                self._update_watermark_rect(x, y)
                self.watermarkMoveRequested.emit(self._editable_watermark_index, x, y)
                event.accept()
                return
        super().keyPressEvent(event)

    def _set_zoom(self, percent: int) -> None:
        if percent == self._zoom_percent:
            return
        self.scale(percent / self._zoom_percent, percent / self._zoom_percent)
        self._zoom_percent = percent
        self.zoomChanged.emit(self._zoom_percent)
        self._layout_marker_labels()

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().resizeEvent(event)
        self._layout_marker_labels()
