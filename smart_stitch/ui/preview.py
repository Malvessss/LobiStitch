from __future__ import annotations

from PIL import Image
from PIL.ImageQt import toqimage
from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QGraphicsItem, QGraphicsLineItem, QGraphicsPixmapItem, QGraphicsPolygonItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView

from ..models import CutCandidate, CutStatus, InheritedRisk, ProtectedRegion, SemanticRegion, WatermarkPlacement


def _rect_intersects(first: tuple[int, int, int, int], second: tuple[int, int, int, int]) -> bool:
    return first[0] < second[2] and first[2] > second[0] and first[1] < second[3] and first[3] > second[1]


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
        self._image_size: tuple[int, int] | None = None
        self._zoom_percent = 100
        self._layer_items: dict[str, list[QGraphicsItem]] = {"text": [], "balloon": [], "inherited": [], "protected": [], "watermark": []}
        self._cut_lines: dict[int, QGraphicsLineItem] = {}
        self._cut_scale = 1.0
        self._segment_start_y = 0
        self._editable_cut_index: int | None = None
        self._edit_min_y = 0
        self._edit_max_y = 0
        self._dragging_cut = False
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
        self._watermark_selected = False
        self._watermark_snap_enabled = True
        self._watermark_snap_tolerance = 8

    def clear_preview(self) -> None:
        self._scene.clear()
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
        display = image.copy()
        display.thumbnail((2200, 12000))
        scale = display.height / image.height
        self._cut_scale = scale
        self._segment_start_y = segment_start_y
        self._editable_cut_index = editable_cut_index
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
            pen = QPen(QColor(color), 2)
            pen.setCosmetic(True)
            line.setPen(pen)
            line.setToolTip(f"Corte global y={cut.suggested_y} — {cut.status.user_label}")
            self._scene.addItem(line)
            self._cut_lines[cut_index] = line
        if maximum_height_y is not None and segment_start_y <= maximum_height_y <= segment_start_y + image.height:
            local_limit = (maximum_height_y - segment_start_y) * scale
            limit = QGraphicsLineItem(0, local_limit, display.width, local_limit)
            limit_pen = QPen(QColor("#ff6b6b"), 2, Qt.PenStyle.DashLine)
            limit_pen.setCosmetic(True)
            limit.setPen(limit_pen)
            limit.setToolTip(f"Altura máxima da saída: y={maximum_height_y}")
            self._scene.addItem(limit)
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
            item = QGraphicsRectItem(
                watermark_placement.x * scale, watermark_placement.y * scale,
                watermark_placement.width * scale, watermark_placement.height * scale,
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

    def _watermark_color(self, x: int, y: int) -> str:
        placement = self._watermark_placement
        if placement is None:
            return "#38d27a"
        rect = (x, y + self._segment_start_y, x + placement.width, y + self._segment_start_y + placement.height)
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
        x = round(point.x() / max(1e-9, self._cut_scale) - placement.width / 2)
        y = round(point.y() / max(1e-9, self._cut_scale) - placement.height / 2)
        max_x = max(0, self._image_size[0] - placement.width)
        max_y = max(0, self._watermark_output_height - placement.height)
        x, y = max(0, min(max_x, x)), max(0, min(max_y, y))
        if self._watermark_snap_enabled:
            tolerance = self._watermark_snap_tolerance
            if x <= tolerance: x = 0
            elif max_x - x <= tolerance: x = max_x
            if y <= tolerance: y = 0
            elif max_y - y <= tolerance: y = max_y
        return x, y

    def _update_watermark_rect(self, x: int, y: int) -> None:
        if self._watermark_item is None or self._watermark_placement is None or self._editable_watermark_index is None:
            return
        self._watermark_item.setRect(x * self._cut_scale, y * self._cut_scale, self._watermark_placement.width * self._cut_scale, self._watermark_placement.height * self._cut_scale)
        color = self._watermark_color(x, y)
        pen = QPen(QColor(color), 3)
        pen.setCosmetic(True)
        self._watermark_item.setPen(pen)
        self._watermark_placement = WatermarkPlacement(
            **{**self._watermark_placement.__dict__, "x": x, "y": y}
        )
        self.watermarkPositionPreviewed.emit(self._editable_watermark_index, x, y, {"#38d27a": "safe", "#e6b422": "risk", "#ff4d5a": "hard_protection", "#58a6ff": "not_analyzed"}[color])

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
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._dragging_watermark and event.button() == Qt.MouseButton.LeftButton:
            self._dragging_watermark = False
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            x, y = self._watermark_position_from_event(event)
            self._update_watermark_rect(x, y)
            assert self._editable_watermark_index is not None
            self.watermarkMoveRequested.emit(self._editable_watermark_index, x, y)
            event.accept()
            return
        if self._dragging_cut and event.button() == Qt.MouseButton.LeftButton:
            self._dragging_cut = False
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            global_y = self._global_y_from_event(event)
            assert self._editable_cut_index is not None
            self.cutMoveRequested.emit(self._editable_cut_index, global_y)
            event.accept()
            return
        super().mouseReleaseEvent(event)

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
                max_x = max(0, self._image_size[0] - placement.width)
                max_y = max(0, self._watermark_output_height - placement.height)
                x = max(0, min(max_x, placement.x + dx * step))
                y = max(0, min(max_y, placement.y + dy * step))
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

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().resizeEvent(event)
