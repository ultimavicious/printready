"""Application stylesheet.

A single dark theme, applied explicitly rather than inherited from the platform,
so the preview panes sit on a predictable neutral ground. Judging print colour
against a background that shifts with the OS theme is worse than useless.
"""

BACKGROUND = "#161719"
SURFACE = "#1e2023"
SURFACE_HIGH = "#26292d"
BORDER = "#33373c"
TEXT = "#e8eaed"
TEXT_DIM = "#9aa0a6"
ACCENT = "#10b981"
ACCENT_HOVER = "#34d399"
ACCENT_DOWN = "#059669"
#: Neutral mid-grey behind previews -- the standard viewing surround for
#: judging colour, and the reason this theme does not follow the OS.
PREVIEW_BG = "#3c3f43"

STYLESHEET = f"""
QMainWindow, QWidget {{
    background: {BACKGROUND};
    color: {TEXT};
    font-family: -apple-system, "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}}

QMenuBar, QMenu {{ background: {SURFACE}; color: {TEXT}; }}
QMenuBar::item:selected, QMenu::item:selected {{ background: {SURFACE_HIGH}; }}

QGroupBox {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
    margin-top: 14px;
    padding: 14px 12px 12px 12px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: {TEXT_DIM};
    font-size: 11px;
    text-transform: uppercase;
}}

QLabel {{ background: transparent; }}
QLabel#hint, QLabel#paneDetail {{ color: {TEXT_DIM}; font-size: 11px; }}
QLabel#status {{ color: {TEXT_DIM}; font-size: 12px; }}
QLabel#sliderValue {{ color: {ACCENT}; font-weight: 600; }}
QLabel#calc {{
    color: {TEXT};
    background: {SURFACE_HIGH};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 8px;
    font-size: 11px;
}}

QFrame#dropZone {{
    background: {SURFACE};
    border: 1px dashed {BORDER};
    border-radius: 6px;
}}
QFrame#dropZone[dragging="true"] {{
    border: 1px dashed {ACCENT};
    background: {SURFACE_HIGH};
}}
QLabel#dropTitle {{ font-size: 14px; font-weight: 600; }}
QLabel#dropSubtitle {{ color: {TEXT_DIM}; font-size: 11px; }}

QFrame#imagePane {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
}}
QLabel#paneCaption {{
    color: {TEXT_DIM};
    font-size: 11px;
    font-weight: 600;
    padding: 8px;
    text-transform: uppercase;
}}
QLabel#paneView {{
    background: {PREVIEW_BG};
    color: {TEXT_DIM};
}}
QLabel#paneDetail {{ padding: 8px; }}

QPushButton {{
    background: {SURFACE_HIGH};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 8px 16px;
    font-weight: 500;
}}
QPushButton:hover {{ background: {BORDER}; }}
QPushButton:disabled {{ color: {TEXT_DIM}; background: {SURFACE}; }}

QPushButton#primary {{
    background: {ACCENT};
    color: #06231a;
    border: 1px solid {ACCENT};
    font-weight: 600;
    padding: 9px 22px;
}}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton#primary:pressed {{ background: {ACCENT_DOWN}; }}
QPushButton#primary:disabled {{ background: {SURFACE_HIGH}; color: {TEXT_DIM}; border-color: {BORDER}; }}

QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{
    background: {SURFACE_HIGH};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 6px 8px;
    color: {TEXT};
    min-height: 16px;
}}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE_HIGH};
    color: {TEXT};
    selection-background-color: {ACCENT};
    selection-color: #06231a;
    border: 1px solid {BORDER};
}}

QTabWidget::pane {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
    top: -1px;
    padding: 6px;
}}
QTabBar::tab {{
    background: transparent;
    color: {TEXT_DIM};
    padding: 8px 16px;
    border: 1px solid transparent;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
}}
QTabBar::tab:selected {{
    background: {SURFACE};
    color: {TEXT};
    border-color: {BORDER};
    border-bottom-color: {SURFACE};
    font-weight: 600;
}}

QSlider::groove:horizontal {{
    height: 3px;
    background: {BORDER};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {ACCENT};
    width: 13px;
    height: 13px;
    margin: -5px 0;
    border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{ background: {ACCENT_HOVER}; }}
QSlider::sub-page:horizontal {{ background: {ACCENT_DOWN}; border-radius: 2px; }}

QProgressBar {{
    background: {SURFACE_HIGH};
    border: none;
    border-radius: 3px;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{
    width: 15px; height: 15px;
    border: 1px solid {BORDER};
    border-radius: 3px;
    background: {SURFACE_HIGH};
}}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {TEXT_DIM}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar:horizontal {{ height: 0; }}
"""
