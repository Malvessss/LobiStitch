"""Contextual workflow navigation for the permanent right-hand workspace."""

from __future__ import annotations

from enum import StrEnum

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QStackedWidget, QTabBar, QVBoxLayout, QWidget


class WorkflowStage(StrEnum):
    PREPARE = "prepare"
    REVIEW = "review"
    PRODUCTION = "production"
    EXPORT = "export"


_STAGE_LABELS = {
    WorkflowStage.PREPARE: "1 Preparar",
    WorkflowStage.REVIEW: "2 Revisar",
    WorkflowStage.PRODUCTION: "3 Produção",
    WorkflowStage.EXPORT: "4 Exportar",
}


class WorkflowPanel(QWidget):
    """One persistent panel with four freely selectable contextual pages."""

    stageChanged = Signal(str)

    def __init__(self, pages: dict[WorkflowStage, QWidget], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workflowPanel")
        self.setMinimumWidth(360)
        self._stages = tuple(WorkflowStage)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.tabs = QTabBar()
        self.tabs.setObjectName("workflowSteps")
        self.tabs.setExpanding(True)
        self.tabs.setDrawBase(False)
        self.stack = QStackedWidget()
        self.stack.setObjectName("workflowPages")
        for stage in self._stages:
            self.tabs.addTab(_STAGE_LABELS[stage])
            self.stack.addWidget(pages[stage])
        self.tabs.currentChanged.connect(self._select_index)
        layout.addWidget(self.tabs)
        layout.addWidget(self.stack, 1)
        self.set_stage(WorkflowStage.PREPARE)

    @property
    def current_stage(self) -> WorkflowStage:
        return self._stages[max(0, self.tabs.currentIndex())]

    def page(self, stage: WorkflowStage) -> QWidget:
        return self.stack.widget(self._stages.index(stage))

    def set_stage(self, stage: WorkflowStage) -> None:
        self.tabs.setCurrentIndex(self._stages.index(stage))

    def set_review_pending(self, count: int) -> None:
        label = _STAGE_LABELS[WorkflowStage.REVIEW]
        self.tabs.setTabText(self._stages.index(WorkflowStage.REVIEW), f"{label} ({count})" if count else label)

    def _select_index(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.stageChanged.emit(self._stages[index].value)
