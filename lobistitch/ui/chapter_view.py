from __future__ import annotations

from dataclasses import dataclass

from PIL.ImageQt import toqimage
from PySide6.QtCore import QObject, QPointF, QRunnable, QRectF, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPen, QPixmap, QPolygonF, QTransform
from PySide6.QtWidgets import QGraphicsItem, QGraphicsLineItem, QGraphicsPixmapItem, QGraphicsPolygonItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView

from ..models import CutStatus
from ..stitcher import ChapterPlan


class _TileSignals(QObject):
    ready = Signal(int, int, int, object)


class _TileTask(QRunnable):
    def __init__(self, chapter: ChapterPlan, start_y: int, end_y: int, generation: int, signals: _TileSignals) -> None:
        super().__init__()
        self.chapter = chapter
        self.start_y = start_y
        self.end_y = end_y
        self.generation = generation
        self.signals = signals

    def run(self) -> None:
        image = self.chapter.render_region(self.start_y, self.end_y)
        image.thumbnail((1800, 2400))
        self.signals.ready.emit(self.start_y, self.end_y, self.generation, image)


class VirtualChapterView(QGraphicsView):
    """Scrollable virtual chapter made of a small rolling set of rendered tiles."""

    zoomChanged = Signal(int)
    visibleSourceChanged = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setBackgroundBrush(QColor("#252525"))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self._chapter: ChapterPlan | None = None
        self._tiles: dict[tuple[int, int], QGraphicsPixmapItem] = {}
        self._pending: set[tuple[int, int]] = set()
        self._generation = 0
        self._tile_height = 1600
        self._zoom_percent = 100
        self._layers: dict[str, list[QGraphicsItem]] = {"text": [], "balloon": [], "inherited": [], "protected": []}
        self._signals = _TileSignals()
        self._signals.ready.connect(self._tile_ready)
        self.verticalScrollBar().valueChanged.connect(self._schedule_refresh)
        self.horizontalScrollBar().valueChanged.connect(self._schedule_refresh)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self._refresh_visible_tiles)

    @property
    def loaded_tile_count(self) -> int:
        return len(self._tiles)

    def set_max_threads(self, count: int) -> None:
        QThreadPool.globalInstance().setMaxThreadCount(max(1, count))

    def set_chapter(self, chapter: ChapterPlan | None) -> None:
        self._generation += 1
        self._chapter = chapter
        self._scene.clear()
        self._tiles.clear()
        self._pending.clear()
        self._layers = {"text": [], "balloon": [], "inherited": [], "protected": []}
        if chapter is None:
            self.setSceneRect(QRectF())
            return
        self.setSceneRect(0, 0, chapter.width, chapter.total_height)
        self._add_structure_overlays()
        self.reset_zoom()
        self._schedule_refresh()

    def _add_structure_overlays(self) -> None:
        assert self._chapter is not None
        boundary_pen = QPen(QColor("#79808c"), 1, Qt.PenStyle.DotLine)
        boundary_pen.setCosmetic(True)
        for layout in self._chapter.layouts[1:]:
            line = QGraphicsLineItem(0, layout.start_y, self._chapter.width, layout.start_y)
            line.setPen(boundary_pen)
            line.setToolTip(f"Início de {layout.item.name} · y={layout.start_y}")
            line.setZValue(5)
            self._scene.addItem(line)
        for index, cut in enumerate(self._chapter.cuts, start=1):
            line = QGraphicsLineItem(0, cut.suggested_y, self._chapter.width, cut.suggested_y)
            color = {
                CutStatus.HIGH_RISK: "#ff4d5a",
                CutStatus.UNCERTAIN: "#e6b422",
                CutStatus.MANUAL: "#58a6ff",
                CutStatus.REVIEWED_ACCEPTED: "#38d27a",
            }.get(cut.status, "#38d27a" if cut.status.value.startswith("SAFE") else "#e6b422")
            if cut.status is CutStatus.REVIEWED_ACCEPTED and cut.review_level == "high":
                color = "#ff4d5a"
            pen = QPen(QColor(color), 2)
            pen.setCosmetic(True)
            line.setPen(pen)
            line.setToolTip(f"Corte {index} · y={cut.suggested_y} · {cut.status.user_label}")
            line.setZValue(8)
            self._scene.addItem(line)
        for region in self._chapter.semantic_regions:
            color = QColor("#31c6ff" if region.kind == "text" else "#e05bff")
            polygons = region.metadata.get("mask_polygons") if region.kind == "balloon" else None
            if isinstance(polygons, list) and polygons:
                for polygon in polygons:
                    if len(polygon) < 3:
                        continue
                    item = QGraphicsPolygonItem(QPolygonF([QPointF(float(point[0]), float(point[1])) for point in polygon]))
                    pen = QPen(color, 2)
                    pen.setCosmetic(True)
                    item.setPen(pen)
                    fill = QColor(color)
                    fill.setAlpha(55 if region.metadata.get("protection_strength") == "hard" else 22)
                    item.setBrush(QBrush(fill))
                    item.setZValue(6)
                    item.setToolTip(f"balão · {region.confidence:.2f}")
                    self._scene.addItem(item)
                    self._layers["balloon"].append(item)
            else:
                item = QGraphicsRectItem(region.x1, region.y1, region.x2 - region.x1, region.y2 - region.y1)
                pen = QPen(color, 2)
                pen.setCosmetic(True)
                item.setPen(pen)
                item.setZValue(6)
                item.setToolTip(f"{region.kind} · {region.confidence:.2f}")
                self._scene.addItem(item)
                self._layers[region.kind if region.kind in self._layers else "text"].append(item)
        for risk in self._chapter.inherited_risks:
            item = QGraphicsRectItem(0, risk.y1, self._chapter.width, risk.y2 - risk.y1)
            pen = QPen(QColor("#ff9f2f"), 2)
            pen.setCosmetic(True)
            item.setPen(pen)
            item.setZValue(6)
            item.setToolTip(risk.reason)
            self._scene.addItem(item)
            self._layers["inherited"].append(item)
        for region in self._chapter.protection_regions:
            item = QGraphicsRectItem(region.x1, region.y1, region.x2 - region.x1, region.y2 - region.y1)
            pen = QPen(QColor("#63e66f"), 1, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            item.setPen(pen)
            item.setZValue(7)
            self._scene.addItem(item)
            self._layers["protected"].append(item)

    def set_layer_visible(self, layer: str, visible: bool) -> None:
        for item in self._layers.get(layer, []):
            item.setVisible(visible)

    def scroll_to_layout(self, index: int) -> None:
        if not self._chapter or not 0 <= index < len(self._chapter.layouts):
            return
        self.scroll_to_global_y(self._chapter.layouts[index].start_y)

    def scroll_to_global_y(self, global_y: int) -> None:
        if not self._chapter:
            return
        value = max(0, min(self._chapter.total_height - 1, global_y))
        self.verticalScrollBar().setValue(round(value * self.transform().m22()))
        self._schedule_refresh()

    def center_global_y(self, global_y: int) -> None:
        if self._chapter:
            self.centerOn(self._chapter.width / 2, global_y)
            self._schedule_refresh()

    def _visible_global_range(self) -> tuple[int, int]:
        if not self._chapter:
            return 0, 0
        top = self.mapToScene(0, 0).y()
        bottom = self.mapToScene(0, self.viewport().height()).y()
        buffer = max(self._tile_height, round(bottom - top))
        return max(0, round(top - buffer)), min(self._chapter.total_height, round(bottom + buffer))

    def _schedule_refresh(self, *_args) -> None:
        self._refresh_timer.start(15)

    def _refresh_visible_tiles(self) -> None:
        if not self._chapter:
            return
        minimum_y, maximum_y = self._visible_global_range()
        first = minimum_y // self._tile_height
        last = max(first, (max(minimum_y + 1, maximum_y) - 1) // self._tile_height)
        wanted = {
            (index * self._tile_height, min(self._chapter.total_height, (index + 1) * self._tile_height))
            for index in range(first, last + 1)
        }
        for key, item in list(self._tiles.items()):
            if key not in wanted:
                self._scene.removeItem(item)
                del self._tiles[key]
        for start_y, end_y in wanted:
            key = (start_y, end_y)
            if key in self._tiles or key in self._pending or start_y >= end_y:
                continue
            self._pending.add(key)
            QThreadPool.globalInstance().start(_TileTask(self._chapter, start_y, end_y, self._generation, self._signals))
        center = (minimum_y + maximum_y) // 2
        self.visibleSourceChanged.emit(self._chapter.layout_at(center))

    def _tile_ready(self, start_y: int, end_y: int, generation: int, image) -> None:
        key = (start_y, end_y)
        self._pending.discard(key)
        if not self._chapter or generation != self._generation:
            image.close()
            return
        pixmap = QPixmap.fromImage(toqimage(image))
        image.close()
        item = QGraphicsPixmapItem(pixmap)
        item.setTransform(QTransform.fromScale(self._chapter.width / pixmap.width(), (end_y - start_y) / pixmap.height()))
        item.setPos(0, start_y)
        item.setZValue(-1)
        self._scene.addItem(item)
        self._tiles[key] = item

    def reset_zoom(self) -> None:
        if not self._chapter:
            return
        self.resetTransform()
        factor = max(0.01, (self.viewport().width() - 18) / max(1, self._chapter.width))
        self.scale(factor, factor)
        self._zoom_percent = 100
        self.zoomChanged.emit(100)
        self._schedule_refresh()

    def zoom_in(self) -> None:
        self._set_zoom(min(800, self._zoom_percent + 25))

    def zoom_out(self) -> None:
        self._set_zoom(max(25, self._zoom_percent - 25))

    def set_zoom_percent(self, percent: int) -> None:
        self._set_zoom(max(25, min(800, percent)))

    def _set_zoom(self, percent: int) -> None:
        self.scale(percent / self._zoom_percent, percent / self._zoom_percent)
        self._zoom_percent = percent
        self.zoomChanged.emit(percent)
        self._schedule_refresh()

    def wheelEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_in() if event.angleDelta().y() > 0 else self.zoom_out()
            event.accept()
            return
        super().wheelEvent(event)
        self._schedule_refresh()
