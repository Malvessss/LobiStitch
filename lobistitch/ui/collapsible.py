"""Small reusable disclosure widgets for compact desktop forms."""

from __future__ import annotations

from PySide6.QtCore import QSettings, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QPushButton, QSizePolicy, QWidget


# A portable/locked-down Windows session can report QSettings.AccessError even
# for a read of an otherwise valid per-user store.  Keep presentation state in
# process in that narrow case; normal installations still use QSettings.  The
# fallback is consumed on the next construction, preventing stale test/session
# state from becoming a new default when a caller clears its settings store.
_TRANSIENT_SETTINGS: dict[str, bool] = {}


def _transient_key(settings: QSettings, key: str) -> str:
    return f"{settings.organizationName()}::{settings.applicationName()}::{key}"


def _stored_bool(value: object, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().casefold() in {"1", "true", "yes", "sim", "on"}


class CollapsibleSection(QFrame):
    """A keyboard-accessible accordion whose closed body consumes no layout space."""

    expandedChanged = Signal(bool)

    def __init__(
        self,
        title: str,
        content: QWidget,
        *,
        expanded: bool = False,
        settings: QSettings | None = None,
        settings_key: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("collapsibleSection")
        self._title = title
        self._summary = ""
        self._settings = settings
        self._settings_key = settings_key
        if settings is not None and settings_key:
            stored = settings.value(settings_key)
            # Reading a fresh QSettings object may temporarily report
            # NoError even when its eventual write target is denied.
            if stored is None:
                stored = _TRANSIENT_SETTINGS.pop(_transient_key(settings, settings_key), None)
            expanded = _stored_bool(stored, expanded)

        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = QPushButton()
        self.header.setObjectName("accordionHeader")
        self.header.setCheckable(True)
        self.header.setChecked(expanded)
        self.header.setToolTip("Expandir ou recolher esta seção. Atalho: Enter ou Espaço.")
        self.content = content
        self.content.setObjectName(content.objectName() or "accordionContent")
        layout.addWidget(self.header, 0, 0)
        layout.addWidget(self.content, 1, 0)
        self.header.toggled.connect(self._set_expanded_from_header)
        self._apply_expanded(expanded)

    @property
    def is_expanded(self) -> bool:
        return self.header.isChecked()

    def set_expanded(self, expanded: bool) -> None:
        # Calling the public setter with the current value is still an
        # explicit preference (for example, a caller can choose to keep an
        # initially-collapsed section collapsed across the next launch).
        if self.header.isChecked() == expanded:
            self._set_expanded_from_header(expanded)
        else:
            self.header.setChecked(expanded)

    def set_summary(self, summary: str) -> None:
        self._summary = summary.strip()
        self._update_header()

    def _set_expanded_from_header(self, expanded: bool) -> None:
        self._apply_expanded(expanded)
        # QSettings has a false boolean value when it has no keys.  This
        # first-run state must still persist the user's first toggle.
        if self._settings is not None and self._settings_key:
            self._settings.setValue(self._settings_key, expanded)
            # QSettings instances are intentionally short lived in a few
            # integration paths (and in a normal Windows shutdown).  Flush
            # this presentation-only preference at the point of interaction
            # so a second window never observes a stale accordion state.
            self._settings.sync()
            if self._settings.status() == QSettings.Status.AccessError:
                _TRANSIENT_SETTINGS[_transient_key(self._settings, self._settings_key)] = expanded
        self.expandedChanged.emit(expanded)

    def _apply_expanded(self, expanded: bool) -> None:
        self.content.setVisible(expanded)
        self.content.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Preferred if expanded else QSizePolicy.Policy.Ignored,
        )
        self._update_header()

    def _update_header(self) -> None:
        expanded = self.header.isChecked()
        indicator = "▾" if expanded else "▸"
        suffix = f"  ·  {self._summary}" if self._summary and not expanded else ""
        self.header.setText(f"{indicator}  {self._title}{suffix}")
        state = "expandida" if expanded else "recolhida"
        self.header.setAccessibleName(f"{self._title}, {state}")
        self.header.setAccessibleDescription(
            f"Seção {state}. Pressione Enter ou Espaço para {'recolher' if expanded else 'expandir'}."
        )


class ResponsiveFieldGrid(QWidget):
    """Two compact field columns on wide pages, one column on narrow pages."""

    def __init__(self, *, breakpoint: int = 720, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._breakpoint = breakpoint
        self._fields: list[tuple[QLabel, QWidget]] = []
        self._columns = 1
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setHorizontalSpacing(12)
        self._layout.setVerticalSpacing(8)

    @property
    def field_columns(self) -> int:
        return self._columns

    def add_field(self, label: str, field: QWidget) -> None:
        caption = QLabel(label)
        caption.setBuddy(field)
        self._fields.append((caption, field))
        self._rebuild()

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().resizeEvent(event)
        columns = 2 if event.size().width() >= self._breakpoint else 1
        if columns != self._columns:
            self._columns = columns
            self._rebuild()

    def _rebuild(self) -> None:
        while self._layout.count():
            self._layout.takeAt(0)
        for index, (label, field) in enumerate(self._fields):
            row = index // self._columns
            column = (index % self._columns) * 2
            self._layout.addWidget(label, row, column)
            self._layout.addWidget(field, row, column + 1)
        for column in range(4):
            self._layout.setColumnStretch(column, 1 if column % 2 else 0)
