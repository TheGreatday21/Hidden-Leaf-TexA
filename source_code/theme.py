"""TẽxA WCAG AA design system, QSS stylesheet, and vector icon factory for PySide6."""

from __future__ import annotations

import os
import sys
import tempfile
from typing import Optional

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QWidget

LIGHT_PALETTE: dict[str, str] = {
    "TOOLBAR_BG": "#1E2530",
    "TOOLBAR_SURFACE": "#2B3544",
    "TOOLBAR_HOVER": "#364254",
    "TOOLBAR_ACTIVE": "#475569",
    "TOOLBAR_BORDER": "#3E4C5E",
    "TOOLBAR_CONTROL_BORDER": "#64748B",
    "TOOLBAR_FG": "#F8FAFC",
    "TOOLBAR_MUTED": "#CBD5E1",
    "TOOLBAR_DISABLED_BG": "#252E3B",
    "TOOLBAR_DISABLED_FG": "#94A3B8",
    "ACCENT_GREEN": "#138A36",
    "ACCENT_GREEN_FILL": "#118031",
    "ACCENT_GREEN_HOVER": "#0F732C",
    "ACCENT_GREEN_ACTIVE": "#0B5D23",
    "STATUS_AMBER": "#B45309",
    "STATUS_AMBER_BG": "#B45309",
    "STATUS_AMBER_HOVER": "#92400E",
    "STATUS_RED": "#DC2626",
    "STATUS_RED_BG": "#DC2626",
    "STATUS_RED_HOVER": "#B91C1C",
    "STATUS_IDLE": "#334155",
    "STATUS_IDLE_HOVER": "#3F5068",
    "SIDEBAR_BG": "#F1F5F9",
    "SIDEBAR_HEADER_BG": "#E2E8F0",
    "SIDEBAR_FG": "#0F172A",
    "SIDEBAR_MUTED": "#475569",
    "EDITOR_BG": "#FFFFFF",
    "EDITOR_FG": "#0F172A",
    "GUTTER_BG": "#F8FAFC",
    "GUTTER_FG": "#64748B",
    "ACTIVE_LINE_BG": "#F1F5F9",
    "ERROR_LINE_BG": "#FEE2E2",
    "ERROR_NUM_FG": "#991B1B",
    "VIEWER_BG": "#E2E8F0",
    "BORDER_LIGHT": "#CBD5E1",
    "CONTROL_BORDER_LIGHT": "#64748B",
    "FOCUS_RING": "#2563EB",
    "TREE_SELECT_BG": "#DBEAFE",
    "TREE_SELECT_FG": "#0F172A",
    "ROW_HOVER_BG": "#E8EEF5",
    "LINK_FG": "#1D4ED8",
    "BTN_SURFACE": "#F8FAFC",
    "BTN_HOVER": "#FFFFFF",
    "BTN_ACTIVE": "#CBD5E1",
    "BTN_ACTIVE_BG": "#DBEAFE",
    "BTN_ACTIVE_BORDER": "#2563EB",
    "BTN_ACTIVE_FG": "#1E3A8A",
    "SELECT_BG": "#BFDBFE",
    "FIND_MATCH_BG": "#FEF08A",
    "FIND_CURRENT_BG": "#FCD34D",
    "FIND_MATCH_FG": "#0F172A",
    "CLOSE_HOVER_BG": "#FEE2E2",
    "CLOSE_HOVER_FG": "#991B1B",
    "SCROLL_THUMB": "#64748B",
    "SCROLL_HOVER": "#475569",
    "SCROLL_PRESSED": "#334155",
    "TOOLTIP_BG": "#0F172A",
    "TOOLTIP_FG": "#F8FAFC",
    "TOOLTIP_BORDER": "#475569",
    "POPUP_BG": "#FFFFFF",
    "POPUP_HEADER_BG": "#F8FAFC",
}

DARK_PALETTE: dict[str, str] = {
    "TOOLBAR_BG": "#141922",
    "TOOLBAR_SURFACE": "#1F2735",
    "TOOLBAR_HOVER": "#2B3648",
    "TOOLBAR_ACTIVE": "#38465C",
    "TOOLBAR_BORDER": "#2D3849",
    "TOOLBAR_CONTROL_BORDER": "#526277",
    "TOOLBAR_FG": "#F8FAFC",
    "TOOLBAR_MUTED": "#CBD5E1",
    "TOOLBAR_DISABLED_BG": "#1A222E",
    "TOOLBAR_DISABLED_FG": "#94A3B8",
    "ACCENT_GREEN": "#138A36",
    "ACCENT_GREEN_FILL": "#118031",
    "ACCENT_GREEN_HOVER": "#0F732C",
    "ACCENT_GREEN_ACTIVE": "#0B5D23",
    "STATUS_AMBER": "#B45309",
    "STATUS_AMBER_BG": "#B45309",
    "STATUS_AMBER_HOVER": "#92400E",
    "STATUS_RED": "#DC2626",
    "STATUS_RED_BG": "#DC2626",
    "STATUS_RED_HOVER": "#B91C1C",
    "STATUS_IDLE": "#273244",
    "STATUS_IDLE_HOVER": "#334155",
    "SIDEBAR_BG": "#1A212D",
    "SIDEBAR_HEADER_BG": "#232C3B",
    "SIDEBAR_FG": "#F1F5F9",
    "SIDEBAR_MUTED": "#94A3B8",
    "EDITOR_BG": "#0F172A",
    "EDITOR_FG": "#E2E8F0",
    "GUTTER_BG": "#151E2E",
    "GUTTER_FG": "#94A3B8",
    "ACTIVE_LINE_BG": "#1E293B",
    "ERROR_LINE_BG": "#4C1D24",
    "ERROR_NUM_FG": "#FCA5A5",
    "VIEWER_BG": "#1B2330",
    "BORDER_LIGHT": "#334155",
    "CONTROL_BORDER_LIGHT": "#64748B",
    "FOCUS_RING": "#60A5FA",
    "TREE_SELECT_BG": "#1E3A5F",
    "TREE_SELECT_FG": "#F8FAFC",
    "ROW_HOVER_BG": "#243043",
    "LINK_FG": "#60A5FA",
    "BTN_SURFACE": "#2B3544",
    "BTN_HOVER": "#364254",
    "BTN_ACTIVE": "#475569",
    "BTN_ACTIVE_BG": "#1E3A5F",
    "BTN_ACTIVE_BORDER": "#60A5FA",
    "BTN_ACTIVE_FG": "#DBEAFE",
    "SELECT_BG": "#1E3A5F",
    "FIND_MATCH_BG": "#854D0E",
    "FIND_CURRENT_BG": "#CA8A04",
    "FIND_MATCH_FG": "#FFFFFF",
    "CLOSE_HOVER_BG": "#7F1D1D",
    "CLOSE_HOVER_FG": "#FEE2E2",
    "SCROLL_THUMB": "#64748B",
    "SCROLL_HOVER": "#94A3B8",
    "SCROLL_PRESSED": "#CBD5E1",
    "TOOLTIP_BG": "#1E293B",
    "TOOLTIP_FG": "#F8FAFC",
    "TOOLTIP_BORDER": "#64748B",
    "POPUP_BG": "#1A2232",
    "POPUP_HEADER_BG": "#151E2E",
}

SYNTAX_THEMES: dict[str, dict[str, str]] = {
    "light": {
        "command": "#1D4ED8",
        "structural": "#6D28D9",
        "brace": "#9A4407",
        "math": "#0F766E",
        "comment": "#526277",
    },
    "dark": {
        "command": "#60A5FA",
        "structural": "#C084FC",
        "brace": "#FBBF24",
        "math": "#2DD4BF",
        "comment": "#94A3B8",
    },
}

PALETTE: dict[str, str] = dict(LIGHT_PALETTE)
_CURRENT_THEME_MODE: str = "light"


def _normalize_mode(mode: Optional[str]) -> str:
    if mode is None:
        return _CURRENT_THEME_MODE
    return "dark" if str(mode).lower() == "dark" else "light"


def get_theme_mode() -> str:
    """Return active theme mode ('light' or 'dark')."""
    return _CURRENT_THEME_MODE


def get_palette(mode: Optional[str] = None) -> dict[str, str]:
    """Return the palette dictionary for the requested or current mode."""
    return DARK_PALETTE if _normalize_mode(mode) == "dark" else LIGHT_PALETTE


def get_syntax_colors(mode: Optional[str] = None) -> dict[str, str]:
    """Return LaTeX syntax highlight hex colors for the requested or current mode."""
    return SYNTAX_THEMES[_normalize_mode(mode)]


def page_outline_qcolor(mode: Optional[str] = None) -> QColor:
    """Return pure 10% black (light) or pure 10% white (dark) outline QColor."""
    return QColor(255, 255, 255, 26) if _normalize_mode(mode) == "dark" else QColor(0, 0, 0, 26)


def resolve_mono_font_family() -> str:
    """Pick the best crisp monospace font family installed on macOS."""
    available = set(QFontDatabase.families())
    for candidate in ("SF Mono", "Menlo", "Monaco", "Courier New"):
        if candidate in available:
            return candidate
    return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()


def resolve_ui_font_family() -> str:
    """Pick the native macOS UI font family."""
    if sys.platform == "darwin":
        return ".AppleSystemUIFont"
    available = set(QFontDatabase.families())
    for candidate in ("SF Pro Text", "Helvetica Neue", "Inter"):
        if candidate in available:
            return candidate
    return QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family()


def make_mono_font(point_size: int = 11, bold: bool = False, italic: bool = False) -> QFont:
    font = QFont(resolve_mono_font_family(), point_size)
    font.setBold(bold)
    font.setItalic(italic)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def make_ui_font(point_size: int = 12, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont(resolve_ui_font_family(), point_size)
    font.setWeight(weight)
    return font


# Unified geometric SVG icon set (16x16 viewBox, consistent 1.6px rounded stroke).
_SVG_PATHS: dict[str, str] = {
    "refresh": '<path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9"/><path d="M13.5 3.2v3.3h-3.3"/>',
    "close": '<path d="M4.2 4.2l7.6 7.6M11.8 4.2l-7.6 7.6"/>',
    "sun": (
        '<circle cx="8" cy="8" r="2.8"/>'
        '<path d="M8 1.8v1.5M8 12.7v1.5M1.8 8h1.5M12.7 8h1.5'
        'M3.6 3.6l1.1 1.1M11.3 11.3l1.1 1.1M12.4 3.6l-1.1 1.1M4.7 11.3l-1.1 1.1"/>'
    ),
    "moon": '<path d="M12.8 9.8A5.2 5.2 0 1 1 6.2 3.2a4.1 4.1 0 0 0 6.6 6.6z"/>',
    "import_zip": (
        '<path d="M8 2.2v7.3M5.3 6.8L8 9.6l2.7-2.8"/>'
        '<path d="M2.6 10.6v2.1a1 1 0 0 0 1 1h8.8a1 1 0 0 0 1-1v-2.1"/>'
    ),
    "open_folder": (
        '<path d="M2 4.8a1.2 1.2 0 0 1 1.2-1.2h3.1l1.4 1.6h5.1a1.2 1.2 0 0 1 1.2 1.2v5.4'
        'a1.2 1.2 0 0 1-1.2 1.2H3.2A1.2 1.2 0 0 1 2 11.8V4.8z"/>'
    ),
    "clean": (
        '<path d="M3.2 4.5h9.6M6.2 4.5V3.1a.8.8 0 0 1 .8-.8h2a.8.8 0 0 1 .8.8v1.4"/>'
        '<path d="M4.6 4.5l.6 8.3a1 1 0 0 0 1 .9h3.6a1 1 0 0 0 1-.9l.6-8.3"/>'
        '<path d="M6.8 7.2v3.8M9.2 7.2v3.8"/>'
    ),
    "export_pdf": (
        '<path d="M4 2.2h5.2l3 3v8.6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3.2a1 1 0 0 1 1-1z"/>'
        '<path d="M9 2.2v3.2h3.2M8 7.2v4.6M5.9 9.7L8 11.8l2.1-2.1"/>'
    ),
    "export_zip": (
        '<rect x="2.2" y="3.2" width="11.6" height="9.6" rx="1.4"/>'
        '<path d="M2.2 6.5h11.6M6.5 9.6h3"/>'
    ),
    "external": (
        '<path d="M9.4 2.6h4v4M13.2 2.8L7.4 8.6"/>'
        '<path d="M12.2 9.4v3a1.1 1.1 0 0 1-1.1 1.1H3.6a1.1 1.1 0 0 1-1.1-1.1V4.9'
        'a1.1 1.1 0 0 1 1.1-1.1h3"/>'
    ),
    "synctex": (
        '<circle cx="8" cy="8" r="3.8"/>'
        '<path d="M8 1.8v2.2M8 12v2.2M1.8 8H4M12 8h2.2"/>'
        '<circle cx="8" cy="8" r="1"/>'
    ),
    "plus_file": (
        '<path d="M4 2.2h5.1l2.9 2.9v7.7a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3.2a1 1 0 0 1 1-1z"/>'
        '<path d="M8 6.9v4.2M5.9 9h4.2"/>'
    ),
    "plus_folder": (
        '<path d="M2 4.8a1.1 1.1 0 0 1 1.1-1.1h3l1.3 1.5h5.5a1.1 1.1 0 0 1 1.1 1.1v5.6'
        'a1.1 1.1 0 0 1-1.1 1.1H3.1A1.1 1.1 0 0 1 2 11.9V4.8z"/>'
        '<path d="M8 7.1v3.8M6.1 9h3.8"/>'
    ),
    "eye": (
        '<path d="M1.8 8s2.3-4.2 6.2-4.2S14.2 8 14.2 8s-2.3 4.2-6.2 4.2S1.8 8 1.8 8z"/>'
        '<circle cx="8" cy="8" r="1.9"/>'
    ),
    "eye_off": (
        '<path d="M2.4 2.4l11.2 11.2"/>'
        '<path d="M6.4 4.2A6.6 6.6 0 0 1 8 3.9c3.9 0 6.2 4.1 6.2 4.1a10.4 10.4 0 0 1-2.1 2.6"/>'
        '<path d="M9.6 11.8A6.6 6.6 0 0 1 8 12.1C4.1 12.1 1.8 8 1.8 8a10.4 10.4 0 0 1 2.3-2.8"/>'
    ),
    "chevron_left": '<path d="M10 3.5L5.5 8l4.5 4.5"/>',
    "chevron_right": '<path d="M6 3.5L10.5 8 6 12.5"/>',
    "chevron_down": '<path d="M3.5 6L8 10.5 12.5 6"/>',
    "chevron_up": '<path d="M3.5 10L8 5.5 12.5 10"/>',
    "zoom_in": '<path d="M8 3.5v9M3.5 8h9"/>',
    "zoom_out": '<path d="M3.5 8h9"/>',
    "fit_width": (
        '<path d="M2.5 3.2v9.6M13.5 3.2v9.6"/>'
        '<path d="M5.2 8h5.6M6.8 6.1L4.9 8l1.9 1.9M9.2 6.1L11.1 8l-1.9 1.9"/>'
    ),
    "search": '<circle cx="7" cy="7" r="4.1"/><path d="M10.1 10.1L13.5 13.5"/>',
    "log": (
        '<path d="M3 3.2h10a1 1 0 0 1 1 1v7.6a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V4.2a1 1 0 0 1 1-1z"/>'
        '<path d="M4.8 6.4h6.4M4.8 9.2h4.2"/>'
    ),
    "error": (
        '<circle cx="8" cy="8" r="5.6"/>'
        '<path d="M5.9 5.9l4.2 4.2M10.1 5.9l-4.2 4.2"/>'
    ),
    "warning": (
        '<path d="M8 2.4l6 10.6H2L8 2.4z"/>'
        '<path d="M8 6.4v3.1M8 11.4v.1"/>'
    ),
    "folder": (
        '<path d="M2 4.8a1.1 1.1 0 0 1 1.1-1.1h3l1.3 1.5h5.5a1.1 1.1 0 0 1 1.1 1.1v5.6'
        'a1.1 1.1 0 0 1-1.1 1.1H3.1A1.1 1.1 0 0 1 2 11.9V4.8z"/>'
    ),
    "file_tex": (
        '<path d="M4 2.2h5.2l3 3v7.6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3.2a1 1 0 0 1 1-1z"/>'
        '<path d="M9 2.2v3.1h3.1M5.6 8.3h4.8M8 8.3v3.2"/>'
    ),
    "file_bib": (
        '<path d="M3.4 2.8h8.2a1 1 0 0 1 1 1v8.4a1 1 0 0 1-1 1H3.4V2.8z"/>'
        '<path d="M5.5 2.8v10.4M7.7 6h2.8M7.7 8.8h2.8"/>'
    ),
    "file_style": (
        '<path d="M4 2.2h5.2l3 3v7.6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3.2a1 1 0 0 1 1-1z"/>'
        '<path d="M9 2.2v3.1h3.1M5.6 8.5h4.8M5.6 10.9h3.4"/>'
    ),
    "file_img": (
        '<rect x="2.2" y="3" width="11.6" height="10" rx="1.2"/>'
        '<circle cx="5.7" cy="6.2" r="1.1"/>'
        '<path d="M2.6 11.2l3.4-3.1 2.5 2.1 2.1-1.8 2.9 2.8"/>'
    ),
    "file_pdf": (
        '<path d="M4 2.2h5.2l3 3v7.6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3.2a1 1 0 0 1 1-1z"/>'
        '<path d="M9 2.2v3.1h3.1M5.4 9.9c1.2-.2 2.2-1.2 2.6-2.8.4 1.6 1.4 2.6 2.6 2.8'
        '-.9.5-1.9.7-2.6.7s-1.7-.2-2.6-.7z"/>'
    ),
    "file_misc": (
        '<path d="M4 2.2h5.2l3 3v7.6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V3.2a1 1 0 0 1 1-1z"/>'
        '<path d="M9 2.2v3.1h3.1"/>'
    ),
    "leaf": (
        '<path d="M3.2 12.8C3.2 6.8 7.5 3.1 13.1 2.9c-.2 5.6-3.9 9.9-9.9 9.9z"/>'
        '<path d="M3.2 12.8L9.6 6.4"/>'
    ),
    "arrow_left": '<path d="M12.5 8H3.5M7.2 4.3L3.5 8l3.7 3.7"/>',
}

_ICON_CACHE: dict[tuple[str, str, int, int], QIcon] = {}


def make_icon(
    name: str,
    color: str = "#F8FAFC",
    size: int = 16,
    *,
    stroke_width: float = 1.6,
    scale: int = 2,
) -> QIcon:
    """Render a crisp Retina SVG icon from the unified stroke icon family."""
    stroke_key = int(round(stroke_width * 10))
    cache_key = (name, color, size, stroke_key)
    cached = _ICON_CACHE.get(cache_key)
    if cached is not None:
        return cached

    body = _SVG_PATHS.get(name, _SVG_PATHS["file_misc"])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" '
        f'width="{size}" height="{size}" fill="none" stroke="{color}" '
        f'stroke-width="{stroke_width:.2f}" stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</svg>"
    )
    px_size = max(16, size * scale)
    pixmap = QPixmap(px_size, px_size)
    pixmap.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, px_size, px_size))
    painter.end()
    pixmap.setDevicePixelRatio(float(scale))
    icon = QIcon(pixmap)
    _ICON_CACHE[cache_key] = icon
    return icon


def _ensure_qss_icon_assets() -> tuple[str, str]:
    """Write crisp 2x SVG chevron and checkmark assets for QSS subcontrols."""
    asset_dir = os.path.join(tempfile.gettempdir(), "texa_qss_icons")
    os.makedirs(asset_dir, exist_ok=True)
    chevron_path = os.path.join(asset_dir, "chevron_down_light.svg")
    check_path = os.path.join(asset_dir, "check_white.svg")
    if not os.path.isfile(chevron_path):
        with open(chevron_path, "w", encoding="utf-8") as fh:
            fh.write(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" '
                'stroke="#CBD5E1" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
                '<path d="M4 6.2L8 10.2l4-4"/></svg>'
            )
    if not os.path.isfile(check_path):
        with open(check_path, "w", encoding="utf-8") as fh:
            fh.write(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" '
                'stroke="#FFFFFF" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'
                '<path d="M3.2 8.4l3.1 3.1 6.5-6.6"/></svg>'
            )
    return chevron_path, check_path


def build_stylesheet(mode: str = "light") -> str:
    """Generate the complete application QSS stylesheet using unified radii and WCAG AA tokens."""
    p = get_palette(mode)
    chevron_path, check_path = _ensure_qss_icon_assets()
    return f"""
QMainWindow, QDialog {{
    background-color: {p['VIEWER_BG']};
    color: {p['SIDEBAR_FG']};
}}

QWidget {{
    font-family: ".AppleSystemUIFont", "Helvetica Neue";
    font-size: 12px;
    color: {p['SIDEBAR_FG']};
}}

/* Tooltips */
QToolTip {{
    background-color: {p['TOOLTIP_BG']};
    color: {p['TOOLTIP_FG']};
    border: 1px solid {p['TOOLTIP_BORDER']};
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 11px;
}}

/* Top Toolbar */
QWidget#topToolbar {{
    background-color: {p['TOOLBAR_BG']};
    border-bottom: 1px solid {p['TOOLBAR_BORDER']};
}}

QLabel#projectBadge {{
    background-color: {p['TOOLBAR_SURFACE']};
    color: {p['TOOLBAR_MUTED']};
    border: 1px solid {p['TOOLBAR_BORDER']};
    border-radius: 6px;
    padding: 0px 8px;
    font-size: 11px;
    min-height: 28px;
    max-height: 28px;
}}

QPushButton#toolbarBtn {{
    background-color: {p['TOOLBAR_SURFACE']};
    color: {p['TOOLBAR_FG']};
    border: 1px solid {p['TOOLBAR_CONTROL_BORDER']};
    border-radius: 6px;
    padding: 0px 9px 0px 7px;
    min-height: 28px;
    max-height: 28px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#toolbarBtn:hover {{
    background-color: {p['TOOLBAR_HOVER']};
}}
QPushButton#toolbarBtn:pressed {{
    background-color: {p['TOOLBAR_ACTIVE']};
}}
QPushButton#toolbarBtn:disabled {{
    background-color: {p['TOOLBAR_DISABLED_BG']};
    color: {p['TOOLBAR_DISABLED_FG']};
    border-color: {p['TOOLBAR_BORDER']};
}}
QPushButton#toolbarBtn:focus {{
    border: 2px solid {p['FOCUS_RING']};
    padding: 0px 8px 0px 6px;
}}

QPushButton#themeToggleBtn {{
    background-color: {p['TOOLBAR_SURFACE']};
    color: {p['TOOLBAR_FG']};
    border: 1px solid {p['TOOLBAR_CONTROL_BORDER']};
    border-radius: 6px;
    padding: 0px;
    min-width: 30px;
    max-width: 30px;
    min-height: 28px;
    max-height: 28px;
}}
QPushButton#themeToggleBtn:hover {{
    background-color: {p['TOOLBAR_HOVER']};
}}
QPushButton#themeToggleBtn:pressed {{
    background-color: {p['TOOLBAR_ACTIVE']};
}}
QPushButton#themeToggleBtn:focus {{
    border: 2px solid {p['FOCUS_RING']};
}}

QPushButton#recompileBtn {{
    background-color: {p['ACCENT_GREEN_FILL']};
    color: #FFFFFF;
    border: 1px solid {p['ACCENT_GREEN_FILL']};
    border-radius: 6px;
    padding: 0px 11px 0px 9px;
    min-height: 28px;
    max-height: 28px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#recompileBtn:hover {{
    background-color: {p['ACCENT_GREEN_HOVER']};
    border-color: {p['ACCENT_GREEN_HOVER']};
}}
QPushButton#recompileBtn:pressed {{
    background-color: {p['ACCENT_GREEN_ACTIVE']};
}}
QPushButton#recompileBtn:focus {{
    border: 2px solid {p['FOCUS_RING']};
}}
QPushButton#recompileBtn[status="compiling"] {{
    background-color: {p['STATUS_AMBER_BG']};
    border-color: {p['STATUS_AMBER_BG']};
}}
QPushButton#recompileBtn[status="compiling"]:hover {{
    background-color: {p['STATUS_AMBER_HOVER']};
}}
QPushButton#recompileBtn[status="error"] {{
    background-color: {p['STATUS_RED_BG']};
    border-color: {p['STATUS_RED_BG']};
}}
QPushButton#recompileBtn[status="error"]:hover {{
    background-color: {p['STATUS_RED_HOVER']};
}}

QPushButton#statusBadgeBtn {{
    background-color: {p['STATUS_IDLE']};
    color: #FFFFFF;
    border: 1px solid {p['TOOLBAR_BORDER']};
    border-radius: 6px;
    padding: 0px 8px;
    min-height: 28px;
    max-height: 28px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#statusBadgeBtn:hover {{
    background-color: {p['STATUS_IDLE_HOVER']};
}}
QPushButton#statusBadgeBtn[status="success"] {{
    background-color: {p['ACCENT_GREEN_FILL']};
    border-color: {p['ACCENT_GREEN_FILL']};
}}
QPushButton#statusBadgeBtn[status="compiling"] {{
    background-color: {p['STATUS_AMBER_BG']};
    border-color: {p['STATUS_AMBER_BG']};
}}
QPushButton#statusBadgeBtn[status="error"] {{
    background-color: {p['STATUS_RED_BG']};
    border-color: {p['STATUS_RED_BG']};
}}

QComboBox#toolbarCombo {{
    background-color: {p['TOOLBAR_SURFACE']};
    color: {p['TOOLBAR_FG']};
    border: 1px solid {p['TOOLBAR_CONTROL_BORDER']};
    border-radius: 6px;
    padding: 0px 22px 0px 8px;
    min-height: 28px;
    max-height: 28px;
    font-size: 12px;
}}
QComboBox#toolbarCombo:hover {{
    background-color: {p['TOOLBAR_HOVER']};
}}
QComboBox#toolbarCombo:focus {{
    border: 2px solid {p['FOCUS_RING']};
}}
QComboBox#toolbarCombo::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 22px;
    border: none;
}}
QComboBox#toolbarCombo::down-arrow {{
    image: url("{chevron_path}");
    width: 12px;
    height: 12px;
}}
QComboBox#toolbarCombo QAbstractItemView {{
    background-color: {p['POPUP_BG']};
    color: {p['EDITOR_FG']};
    border: 1px solid {p['BORDER_LIGHT']};
    border-radius: 6px;
    selection-background-color: {p['TREE_SELECT_BG']};
    selection-color: {p['TREE_SELECT_FG']};
    outline: none;
    padding: 3px;
}}

QCheckBox#autoCompileCheck {{
    color: {p['TOOLBAR_FG']};
    spacing: 5px;
    font-size: 11px;
    font-weight: 500;
    padding: 0px 4px;
    min-height: 28px;
}}
QCheckBox#autoCompileCheck::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 4px;
    border: 1px solid {p['TOOLBAR_CONTROL_BORDER']};
    background-color: {p['TOOLBAR_SURFACE']};
}}
QCheckBox#autoCompileCheck::indicator:checked {{
    background-color: {p['ACCENT_GREEN_FILL']};
    border-color: {p['ACCENT_GREEN_FILL']};
    image: url("{check_path}");
}}
QCheckBox#autoCompileCheck::indicator:focus {{
    border: 2px solid {p['FOCUS_RING']};
}}

/* Splitters */
QSplitter::handle {{
    background-color: {p['BORDER_LIGHT']};
}}
QSplitter::handle:horizontal {{
    width: 1px;
}}
QSplitter::handle:vertical {{
    height: 1px;
}}
QSplitter#leftSplitter::handle:vertical {{
    height: 4px;
    background-color: {p['SIDEBAR_HEADER_BG']};
    border-top: 1px solid {p['BORDER_LIGHT']};
    border-bottom: 1px solid {p['BORDER_LIGHT']};
}}
QSplitter#leftSplitter::handle:vertical:hover {{
    background-color: {p['FOCUS_RING']};
}}
QSplitter::handle:hover {{
    background-color: {p['FOCUS_RING']};
}}

/* Shared 36px Pane Headers */
QWidget#paneHeader {{
    background-color: {p['SIDEBAR_HEADER_BG']};
    border-bottom: 1px solid {p['BORDER_LIGHT']};
    min-height: 36px;
    max-height: 36px;
}}

QLabel#paneTitle {{
    color: {p['SIDEBAR_FG']};
    font-size: 11px;
    font-weight: 700;
}}

QPushButton#paneBtn {{
    background-color: {p['BTN_SURFACE']};
    color: {p['SIDEBAR_FG']};
    border: 1px solid {p['CONTROL_BORDER_LIGHT']};
    border-radius: 5px;
    padding: 0px 8px 0px 6px;
    min-height: 24px;
    max-height: 24px;
    font-size: 11px;
    font-weight: 500;
}}
QPushButton#paneBtn[iconOnly="true"] {{
    padding: 0px;
    min-width: 24px;
    max-width: 24px;
}}
QPushButton#paneBtn:hover {{
    background-color: {p['BTN_HOVER']};
}}
QPushButton#paneBtn:pressed {{
    background-color: {p['BTN_ACTIVE']};
}}
QPushButton#paneBtn:checked {{
    background-color: {p['BTN_ACTIVE_BG']};
    color: {p['BTN_ACTIVE_FG']};
    border-color: {p['BTN_ACTIVE_BORDER']};
}}
QPushButton#paneBtn:focus {{
    border: 2px solid {p['FOCUS_RING']};
}}

QPushButton#paneBtn[hasIcon="false"] {{
    padding: 0px 8px;
}}

QPushButton#paneBtnDanger {{
    background-color: {p['BTN_SURFACE']};
    color: {p['SIDEBAR_FG']};
    border: 1px solid {p['CONTROL_BORDER_LIGHT']};
    border-radius: 5px;
    padding: 0px;
    min-width: 22px;
    max-width: 22px;
    min-height: 22px;
    max-height: 22px;
}}
QPushButton#paneBtnDanger:hover {{
    background-color: {p['CLOSE_HOVER_BG']};
    color: {p['CLOSE_HOVER_FG']};
    border-color: {p['CLOSE_HOVER_FG']};
}}

/* Left File Tree */
QWidget#fileTreePane {{
    background-color: {p['SIDEBAR_BG']};
}}
QTreeView#fileTreeView {{
    background-color: {p['SIDEBAR_BG']};
    color: {p['SIDEBAR_FG']};
    border: none;
    outline: none;
    show-decoration-selected: 1;
    font-size: 12px;
}}
QTreeView#fileTreeView::item {{
    height: 24px;
    padding: 0px 4px;
    border-radius: 4px;
}}
QTreeView#fileTreeView::item:hover {{
    background-color: {p['ROW_HOVER_BG']};
}}
QTreeView#fileTreeView::item:selected {{
    background-color: {p['TREE_SELECT_BG']};
    color: {p['TREE_SELECT_FG']};
}}

/* Left File Outline */
QWidget#outlinePane {{
    background-color: {p['SIDEBAR_BG']};
}}
QPushButton#outlineHeaderBtn {{
    background-color: {p['SIDEBAR_BG']};
    color: {p['SIDEBAR_FG']};
    border: none;
    padding: 0px 10px;
    text-align: left;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#outlineHeaderBtn:hover {{
    background-color: {p['ROW_HOVER_BG']};
}}
QTreeView#outlineTreeView {{
    background-color: {p['SIDEBAR_BG']};
    color: {p['SIDEBAR_FG']};
    border: none;
    outline: none;
    show-decoration-selected: 1;
    padding: 2px 6px 6px 10px;
    font-size: 12px;
}}
QTreeView#outlineTreeView::item {{
    height: 24px;
    padding: 0px 6px;
    border-radius: 4px;
}}
QTreeView#outlineTreeView::item:hover {{
    background-color: {p['ROW_HOVER_BG']};
}}
QTreeView#outlineTreeView::item:selected {{
    background-color: {p['TREE_SELECT_BG']};
    color: {p['TREE_SELECT_FG']};
}}
QLabel#outlineEmptyLabel {{
    background-color: {p['SIDEBAR_BG']};
    color: {p['SIDEBAR_MUTED']};
    padding: 8px 14px;
    font-size: 11px;
}}

/* Center Editor */
QWidget#editorPane {{
    background-color: {p['EDITOR_BG']};
}}
QWidget#tabBarHost {{
    background-color: {p['SIDEBAR_HEADER_BG']};
    border-bottom: 1px solid {p['BORDER_LIGHT']};
    min-height: 36px;
    max-height: 36px;
}}
QWidget#findBar {{
    background-color: {p['GUTTER_BG']};
    border-bottom: 1px solid {p['BORDER_LIGHT']};
}}
QLineEdit#findInput {{
    background-color: {p['EDITOR_BG']};
    color: {p['EDITOR_FG']};
    border: 1px solid {p['CONTROL_BORDER_LIGHT']};
    border-radius: 5px;
    padding: 2px 6px;
    min-height: 22px;
    font-size: 12px;
}}
QLineEdit#findInput:focus {{
    border: 2px solid {p['FOCUS_RING']};
}}
QWidget#editorStatusBar {{
    background-color: {p['GUTTER_BG']};
    border-top: 1px solid {p['BORDER_LIGHT']};
    min-height: 28px;
    max-height: 28px;
}}
QLabel#statusMetaLabel {{
    color: {p['SIDEBAR_MUTED']};
    font-size: 11px;
}}

/* Right PDF Viewer & Collapsible Drawer */
QWidget#pdfViewerPane {{
    background-color: {p['VIEWER_BG']};
}}
QWidget#assetBanner {{
    background-color: {p['GUTTER_BG']};
    border-bottom: 1px solid {p['BORDER_LIGHT']};
    min-height: 30px;
}}
QWidget#logDrawer {{
    background-color: {p['EDITOR_BG']};
    border-top: 1px solid {p['BORDER_LIGHT']};
}}
QWidget#logDrawerHeader {{
    background-color: {p['SIDEBAR_HEADER_BG']};
    border-bottom: 1px solid {p['BORDER_LIGHT']};
    min-height: 30px;
    max-height: 30px;
}}
QPlainTextEdit#rawLogView {{
    background-color: {p['EDITOR_BG']};
    color: {p['EDITOR_FG']};
    border: none;
    selection-background-color: {p['SELECT_BG']};
    selection-color: {p['EDITOR_FG']};
}}
QListWidget#issuesList {{
    background-color: {p['EDITOR_BG']};
    color: {p['EDITOR_FG']};
    border: none;
    outline: none;
}}
QListWidget#issuesList::item {{
    border-bottom: 1px solid {p['BORDER_LIGHT']};
    padding: 5px 8px;
}}
QListWidget#issuesList::item:hover {{
    background-color: {p['ROW_HOVER_BG']};
}}
QListWidget#issuesList::item:selected {{
    background-color: {p['TREE_SELECT_BG']};
    color: {p['TREE_SELECT_FG']};
}}

/* Context Menus */
QMenu {{
    background-color: {p['POPUP_BG']};
    color: {p['EDITOR_FG']};
    border: 1px solid {p['BORDER_LIGHT']};
    border-radius: 8px;
    padding: 4px;
}}
QMenu::item {{
    padding: 5px 18px 5px 10px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: {p['TREE_SELECT_BG']};
    color: {p['TREE_SELECT_FG']};
}}
QMenu::separator {{
    height: 1px;
    background-color: {p['BORDER_LIGHT']};
    margin: 4px 6px;
}}

/* Scrollbars */
QScrollBar:vertical {{
    background: transparent;
    width: 11px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background-color: {p['SCROLL_THUMB']};
    min-height: 28px;
    border-radius: 3px;
}}
QScrollBar::handle:vertical:hover {{
    background-color: {p['SCROLL_HOVER']};
}}
QScrollBar::handle:vertical:pressed {{
    background-color: {p['SCROLL_PRESSED']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 11px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background-color: {p['SCROLL_THUMB']};
    min-width: 28px;
    border-radius: 3px;
}}
QScrollBar::handle:horizontal:hover {{
    background-color: {p['SCROLL_HOVER']};
}}
QScrollBar::handle:horizontal:pressed {{
    background-color: {p['SCROLL_PRESSED']};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
    width: 0px;
}}

/* Dialogs */
QDialog QLabel {{
    color: {p['SIDEBAR_FG']};
}}
QDialog QLineEdit {{
    background-color: {p['EDITOR_BG']};
    color: {p['EDITOR_FG']};
    border: 1px solid {p['CONTROL_BORDER_LIGHT']};
    border-radius: 5px;
    padding: 4px 8px;
}}
QDialog QLineEdit:focus {{
    border: 2px solid {p['FOCUS_RING']};
}}
QDialog QRadioButton {{
    color: {p['SIDEBAR_FG']};
    spacing: 6px;
}}
QDialog QPushButton {{
    background-color: {p['BTN_SURFACE']};
    color: {p['SIDEBAR_FG']};
    border: 1px solid {p['CONTROL_BORDER_LIGHT']};
    border-radius: 6px;
    padding: 5px 14px;
    font-weight: 500;
}}
QDialog QPushButton:hover {{
    background-color: {p['BTN_HOVER']};
}}
QDialog QPushButton[default="true"] {{
    background-color: {p['ACCENT_GREEN_FILL']};
    color: #FFFFFF;
    border-color: {p['ACCENT_GREEN_FILL']};
}}
QDialog QPushButton[default="true"]:hover {{
    background-color: {p['ACCENT_GREEN_HOVER']};
}}
"""


def set_theme_mode(mode: str, app: Optional[QApplication] = None) -> str:
    """Switch active palette tokens and apply the QSS stylesheet to the QApplication."""
    global _CURRENT_THEME_MODE
    normalized = _normalize_mode(mode)
    _CURRENT_THEME_MODE = normalized
    PALETTE.clear()
    PALETTE.update(DARK_PALETTE if normalized == "dark" else LIGHT_PALETTE)
    inst = app if app is not None else QApplication.instance()
    if isinstance(inst, QApplication):
        inst.setStyleSheet(build_stylesheet(normalized))
    return normalized


def repolish(widget: QWidget) -> None:
    """Force Qt to reapply dynamic-property QSS selectors on a widget."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()
