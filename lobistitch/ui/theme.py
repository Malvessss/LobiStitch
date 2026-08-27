"""Central visual identity for the desktop UI.

The stylesheet deliberately uses a small palette and logical Qt sizes.  It is
kept outside the window orchestration so individual widgets do not accumulate
slightly different local styles.
"""

BACKGROUND = "#171a1f"
SURFACE = "#20242b"
SURFACE_RAISED = "#282d36"
BORDER = "#353c47"
TEXT = "#e7ebf1"
MUTED = "#9aa5b3"
ACCENT = "#4ea1ff"
ACCENT_HOVER = "#68b0ff"
SAFE = "#4cc38a"
REVIEW = "#e4b85c"
RISK = "#ef6673"
MANUAL = "#ad8cff"


def application_stylesheet() -> str:
    """Return the single application stylesheet used by the main window."""
    return f"""
        QMainWindow, QDialog {{
            background: {BACKGROUND};
            color: {TEXT};
        }}
        QMainWindow > QWidget, QStackedWidget, QTabWidget::pane {{
            background: {BACKGROUND};
        }}
        QWidget {{
            color: {TEXT};
            selection-background-color: {ACCENT};
            selection-color: #ffffff;
        }}
        QMenuBar {{
            background: {BACKGROUND};
            border-bottom: 1px solid {BORDER};
            padding: 2px 6px;
        }}
        QMenuBar::item {{ padding: 5px 9px; border-radius: 4px; }}
        QMenuBar::item:selected {{ background: {SURFACE_RAISED}; }}
        QMenu {{
            background: {SURFACE_RAISED};
            border: 1px solid {BORDER};
            padding: 5px;
        }}
        QMenu::item {{ padding: 6px 24px 6px 10px; border-radius: 4px; }}
        QMenu::item:selected {{ background: {ACCENT}; color: #ffffff; }}

        QToolBar#primaryToolbar {{
            background: {SURFACE};
            spacing: 4px;
            padding: 6px 8px;
            border: 0;
            border-bottom: 1px solid {BORDER};
        }}
        QToolBar#primaryToolbar::separator {{
            background: {BORDER};
            width: 1px;
            margin: 7px 8px;
        }}
        QToolBar#primaryToolbar QToolButton {{
            background: transparent;
            border: 1px solid transparent;
            border-radius: 6px;
            min-height: 30px;
            padding: 4px 9px;
            font-weight: 600;
        }}
        QToolBar#primaryToolbar QToolButton:hover {{
            background: {SURFACE_RAISED};
            border-color: {BORDER};
        }}
        QToolBar#primaryToolbar QToolButton:pressed {{ background: #303744; }}
        QToolBar#primaryToolbar QToolButton:disabled {{ color: #68717e; }}
        QToolBar#primaryToolbar QToolButton[actionRole="primary"] {{
            background: #214d78;
            border-color: #397dbb;
            color: #f4f9ff;
        }}
        QToolBar#primaryToolbar QToolButton[actionRole="primary"]:hover {{
            background: #286092;
            border-color: {ACCENT_HOVER};
        }}

        QGroupBox {{
            background: {SURFACE};
            border: 1px solid #2d333d;
            border-radius: 8px;
            margin-top: 16px;
            padding: 13px 10px 10px 10px;
            font-weight: 650;
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            subcontrol-position: top left;
            left: 10px;
            padding: 0 6px;
            color: #f2f5f9;
        }}
        QGroupBox[sectionLevel="primary"] {{
            border-top: 2px solid {ACCENT};
            background: #1f242c;
        }}
        QGroupBox[settingsCard="true"] {{ background: #1d2128; }}
        QGroupBox[advanced="true"] {{
            background: #1b1e24;
            border-color: #303640;
            color: #c2c9d2;
        }}
        QFrame#collapsibleSection {{
            background: transparent;
            border: 0;
        }}
        QPushButton#accordionHeader {{
            background: #20252c;
            border: 1px solid #303741;
            border-radius: 6px;
            min-height: 32px;
            padding: 4px 10px;
            text-align: left;
            font-weight: 680;
            color: #eef2f7;
        }}
        QPushButton#accordionHeader:hover {{
            background: #282e37;
            border-color: #465160;
        }}
        QPushButton#accordionHeader:checked {{
            background: #242b34;
            border-color: #3d536b;
        }}
        QGroupBox[accordionBody="true"] {{
            background: #1d2128;
            border: 1px solid #303741;
            border-top: 0;
            border-radius: 6px;
            margin-top: 0;
            padding: 9px;
        }}

        QPushButton, QComboBox, QLineEdit, QSpinBox {{
            min-height: 28px;
            border-radius: 5px;
        }}
        QPushButton {{
            background: {SURFACE_RAISED};
            border: 1px solid {BORDER};
            padding: 3px 10px;
            font-weight: 550;
        }}
        QPushButton:hover {{ background: #313844; border-color: #566171; }}
        QPushButton:pressed {{ background: #1b1f25; }}
        QPushButton:focus {{ border: 1px solid {ACCENT}; }}
        QPushButton:disabled {{
            background: #1d2026;
            border-color: #292e36;
            color: #65707d;
        }}
        QPushButton#primaryAction {{
            background: {ACCENT};
            border-color: {ACCENT};
            color: #091522;
            min-height: 32px;
            font-weight: 700;
        }}
        QPushButton#primaryAction:hover {{ background: {ACCENT_HOVER}; }}
        QPushButton#primaryAction:disabled {{
            background: #2b465f;
            border-color: #2b465f;
            color: #8293a3;
        }}
        QPushButton[actionRole="danger"] {{
            color: #ffd9dd;
            border-color: #75414a;
            background: #3c252b;
        }}
        QPushButton[actionRole="secondary"] {{ color: #cfe6ff; border-color: #3d6287; }}
        QPushButton[actionRole="quiet"] {{
            background: transparent;
            color: #cbd4df;
            border-color: #3b444f;
        }}

        QComboBox, QLineEdit, QSpinBox {{
            background: #181b20;
            border: 1px solid {BORDER};
            padding: 2px 7px;
        }}
        QComboBox:hover, QLineEdit:hover, QSpinBox:hover {{ border-color: #566171; }}
        QComboBox:focus, QLineEdit:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
        QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled {{
            background: #1b1e23;
            color: #68717e;
        }}
        QComboBox::drop-down, QSpinBox::up-button, QSpinBox::down-button {{
            border: 0;
            width: 22px;
        }}

        QCheckBox {{ spacing: 7px; min-height: 24px; }}
        QCheckBox:disabled {{ color: #68717e; }}
        QCheckBox::indicator {{ width: 16px; height: 16px; }}

        QTabWidget::pane {{
            border: 1px solid {BORDER};
            border-radius: 6px;
            top: -1px;
        }}
        QTabBar::tab {{
            background: #1c2026;
            color: {MUTED};
            border: 1px solid transparent;
            border-bottom: 2px solid transparent;
            padding: 7px 14px;
            min-height: 22px;
        }}
        QTabBar::tab:hover {{ color: {TEXT}; background: #242a32; }}
        QTabBar::tab:selected {{
            color: #ffffff;
            background: {SURFACE};
            border-bottom-color: {ACCENT};
            font-weight: 650;
        }}
        QTabBar#workflowSteps {{
            background: #191d23;
            border: 1px solid {BORDER};
            border-radius: 6px;
        }}
        QTabBar#workflowSteps::tab {{
            min-width: 58px;
            min-height: 30px;
            padding: 5px 4px;
            border: 0;
            border-right: 1px solid #303640;
            border-bottom: 2px solid transparent;
            font-size: 9pt;
        }}
        QTabBar#workflowSteps::tab:last {{ border-right: 0; }}
        QTabBar#workflowSteps::tab:selected {{
            background: #243447;
            border-bottom-color: {ACCENT};
        }}
        QStackedWidget#workflowPages {{
            background: {BACKGROUND};
            border: 0;
        }}

        QListWidget, QAbstractItemView {{
            background: #181b20;
            alternate-background-color: #1c2026;
            border: 1px solid {BORDER};
            border-radius: 6px;
            outline: 0;
            padding: 4px;
        }}
        QListWidget::item {{
            border: 1px solid transparent;
            border-radius: 5px;
            padding: 7px 8px;
            margin: 1px;
        }}
        QListWidget::item:hover {{ background: #242a33; }}
        QListWidget::item:selected {{
            background: #243e59;
            border-color: {ACCENT};
            color: #ffffff;
        }}
        QListWidget#sourcesList::item, QListWidget#outputsList::item {{
            padding: 5px 7px;
            margin: 0;
        }}
        QGraphicsView {{
            background: #181b20;
            border: 1px solid #303640;
            border-radius: 5px;
        }}

        QFrame#previewControlGroup {{
            background: {SURFACE};
            border: 1px solid #303640;
            border-radius: 6px;
        }}
        QLabel#controlGroupTitle {{ color: {MUTED}; font-size: 9pt; font-weight: 650; }}
        QLabel#markerLegend {{ color: #c7ced8; }}
        QLabel#sectionHint, QLabel#reviewSummaryDetail {{ color: {MUTED}; }}
        QLabel#sectionHeading {{ color: #f2f5f9; font-size: 10.5pt; font-weight: 700; }}
        QLabel#emptyTitle {{ color: #f4f7fb; font-size: 24pt; font-weight: 750; }}
        QLabel#emptySubtitle {{ color: {MUTED}; font-size: 10.5pt; }}
        QLabel#reviewBadge {{
            background: {SURFACE_RAISED};
            border: 1px solid {BORDER};
            border-radius: 7px;
            padding: 5px 7px;
            font-weight: 650;
        }}
        QLabel#reviewBadge[reviewState="safe"] {{ color: {SAFE}; border-color: #356b55; }}
        QLabel#reviewBadge[reviewState="review"] {{ color: {REVIEW}; border-color: #756039; }}
        QLabel#reviewBadge[reviewState="accepted"] {{ color: #7dd7ad; border-color: #356b55; }}
        QLabel#reviewBadge[reviewState="manual"] {{ color: {MANUAL}; border-color: #594a79; }}
        QLabel#reviewBadge[reviewState="risk"] {{ color: {RISK}; border-color: #78414a; }}

        QScrollArea {{ background: transparent; border: 0; }}
        QScrollArea#configurationScroll, QWidget#configurationViewport, QWidget#configurationContent,
        QScrollArea#productionPageScroll, QWidget#productionPage,
        QScrollArea#reviewPageScroll, QWidget#reviewPage {{
            background: {BACKGROUND};
        }}
        QScrollBar:vertical {{ background: #181b20; width: 11px; margin: 0; }}
        QScrollBar::handle:vertical {{ background: #46505e; min-height: 28px; border-radius: 5px; }}
        QScrollBar::handle:vertical:hover {{ background: #5a6676; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QSplitter::handle {{ background: #2b3038; }}
        QSplitter::handle:hover {{ background: {ACCENT}; }}
        QStatusBar {{ background: #14171b; border-top: 1px solid #2c323b; color: #b8c0cb; }}
        QProgressBar {{
            background: #1b1f25;
            border: 1px solid {BORDER};
            border-radius: 5px;
            text-align: center;
            min-height: 18px;
        }}
        QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
        QToolTip {{ background: #2d333d; color: {TEXT}; border: 1px solid #566171; padding: 4px; }}
    """
