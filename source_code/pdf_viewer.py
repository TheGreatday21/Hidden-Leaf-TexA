"""Right-pane native Retina QPdfView viewer, SyncTeX two-way navigation, and Build Log drawer."""

from __future__ import annotations

from dataclasses import dataclass
import os
import subprocess
import sys
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QMargins, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QImage,
    QMouseEvent,
    QNativeGestureEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtPdf import QPdfDocument, QPdfSearchModel
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from compiler import LatexError
from synctex import SyncTexTarget
from theme import get_palette, make_icon, make_mono_font, page_outline_qcolor, repolish

MIN_ZOOM = 0.35
MAX_ZOOM = 4.0
ZOOM_STEP = 1.2


@dataclass(frozen=True)
class _ScrollSnapshot:
    v_frac: float
    h_frac: float


def _image_has_transparency(image: QImage) -> bool:
    """Return True if the image carries actual translucent/transparent pixels."""
    if not image.hasAlphaChannel():
        return False
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = rgba.width(), rgba.height()
    if w == 0 or h == 0:
        return False
    step_x = max(1, w // 32)
    step_y = max(1, h // 32)
    for y in range(0, h, step_y):
        for x in range(0, w, step_x):
            if rgba.pixelColor(x, y).alpha() < 250:
                return True
    for cx, cy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        if rgba.pixelColor(cx, cy).alpha() < 250:
            return True
    return False


class _AssetPreviewWidget(QScrollArea):
    """Retina-aware image asset previewer with inset 10% black/white outline (skips alpha)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._canvas = _AssetCanvasLabel(self)
        self.setWidget(self._canvas)
        self._source_image: Optional[QImage] = None
        self._has_alpha = False
        self._zoom = 1.0
        self.apply_theme()

    def set_image_file(self, path: str) -> bool:
        img = QImage(path)
        if img.isNull():
            self._source_image = None
            self._canvas.set_render_state(None, False)
            return False
        self._source_image = img
        self._has_alpha = _image_has_transparency(img)
        self._zoom = 1.0
        self._render()
        return True

    def clear_image(self) -> None:
        self._source_image = None
        self._has_alpha = False
        self._canvas.set_render_state(None, False)

    def set_zoom(self, zoom: float) -> None:
        self._zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        self._render()

    def _render(self) -> None:
        if self._source_image is None or self._source_image.isNull():
            return
        dpr = max(1.0, self.devicePixelRatioF())
        avail_w = max(120, self.viewport().width() - 32)
        base_scale = min(1.0, avail_w / float(max(1, self._source_image.width())))
        target_w = max(16, int(round(self._source_image.width() * base_scale * self._zoom * dpr)))
        target_h = max(16, int(round(self._source_image.height() * base_scale * self._zoom * dpr)))
        scaled = self._source_image.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pix = QPixmap.fromImage(scaled)
        pix.setDevicePixelRatio(dpr)
        self._canvas.set_render_state(pix, not self._has_alpha)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._source_image is not None:
            self._render()

    def wheelEvent(self, event: QWheelEvent) -> None:
        super().wheelEvent(event)
        event.accept()

    def apply_theme(self, mode: Optional[str] = None) -> None:
        p = get_palette(mode)
        self.setStyleSheet(f"QScrollArea {{ background-color: {p['VIEWER_BG']}; border: none; }}")
        self.viewport().setStyleSheet(f"background-color: {p['VIEWER_BG']};")
        self._canvas.setStyleSheet("background: transparent;")
        self._canvas.update()


class _AssetCanvasLabel(QWidget):
    """Paints a centered Retina QPixmap with a 1px inset pure 10% black/white border if opaque."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._pixmap: Optional[QPixmap] = None
        self._draw_outline = False

    def set_render_state(self, pixmap: Optional[QPixmap], draw_outline: bool) -> None:
        self._pixmap = pixmap
        self._draw_outline = draw_outline
        if pixmap is not None:
            dpr = max(1.0, pixmap.devicePixelRatio())
            lw = int(round(pixmap.width() / dpr)) + 24
            lh = int(round(pixmap.height() / dpr)) + 24
            self.setMinimumSize(lw, lh)
        else:
            self.setMinimumSize(0, 0)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        dpr = max(1.0, self._pixmap.devicePixelRatio())
        lw = self._pixmap.width() / dpr
        lh = self._pixmap.height() / dpr
        x = (self.width() - lw) / 2.0
        y = (self.height() - lh) / 2.0
        rect = QRectF(x, y, lw, lh)
        painter.drawPixmap(rect.topLeft(), self._pixmap)
        if self._draw_outline:
            pen = QPen(page_outline_qcolor(), 1.0)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))
        painter.end()


class _RetinaPdfView(QPdfView):
    """Native Retina QPdfView supporting Cmd+Click inverse SyncTeX, pinch zoom & highlight pulse."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        on_synctex_click: Optional[Callable[[int, float, float], None]] = None,
        on_pinch_zoom: Optional[Callable[[float], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._on_synctex_click = on_synctex_click
        self._on_pinch_zoom = on_pinch_zoom
        self._highlight_target: Optional[SyncTexTarget] = None
        self._highlight_alpha: float = 0.0
        self._fade_timer = QTimer(self)
        self._fade_timer.setInterval(40)
        self._fade_timer.timeout.connect(self._tick_highlight_fade)

        self.setPageMode(QPdfView.PageMode.MultiPage)
        self.setZoomMode(QPdfView.ZoomMode.Custom)
        self.setDocumentMargins(QMargins(10, 10, 10, 10))
        self.setPageSpacing(8)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)
        self.viewport().installEventFilter(self)

    def _px_per_pt(self) -> tuple[float, float]:
        zf = max(0.05, float(self.zoomFactor()))
        return (self.logicalDpiX() / 72.0) * zf, (self.logicalDpiY() / 72.0) * zf

    def page_rects_in_viewport(self) -> list[tuple[int, QRectF, float, float]]:
        """Compute exact viewport QRectF for every page (1-based page number)."""
        doc = self.document()
        if doc is None or doc.pageCount() <= 0:
            return []
        sx, sy = self._px_per_pt()
        margins = self.documentMargins()
        spacing = self.pageSpacing()
        vp_w = self.viewport().width()
        vp_h = self.viewport().height()
        h_val = self.horizontalScrollBar().value()
        v_val = self.verticalScrollBar().value()
        h_max = self.horizontalScrollBar().maximum()
        v_max = self.verticalScrollBar().maximum()

        sizes: list[tuple[float, float]] = []
        max_w = 0.0
        total_h = float(margins.top() + margins.bottom())
        count = doc.pageCount()
        for i in range(count):
            pt = doc.pagePointSize(i)
            pw = pt.width() * sx
            ph = pt.height() * sy
            sizes.append((pw, ph))
            max_w = max(max_w, pw)
            total_h += ph
        if count > 1:
            total_h += spacing * (count - 1)

        if h_max <= 0:
            content_left = (vp_w - max_w) / 2.0
        else:
            content_left = float(margins.left()) - h_val

        if v_max <= 0:
            cur_y = (vp_h - total_h) / 2.0 + float(margins.top())
        else:
            cur_y = float(margins.top()) - v_val

        rects: list[tuple[int, QRectF, float, float]] = []
        for i, (pw, ph) in enumerate(sizes):
            px = content_left + (max_w - pw) / 2.0
            rects.append((i + 1, QRectF(px, cur_y, pw, ph), sx, sy))
            cur_y += ph + spacing
        return rects

    def map_viewport_pos_to_pdf(self, pos: QPointF) -> Optional[tuple[int, float, float]]:
        """Map a click position on viewport() to (1-based page, x_pt, y_pt)."""
        for page_num, rect, sx, sy in self.page_rects_in_viewport():
            if rect.contains(pos):
                x_pt = (pos.x() - rect.left()) / max(0.01, sx)
                y_pt = (pos.y() - rect.top()) / max(0.01, sy)
                return (page_num, x_pt, y_pt)
        return None

    def current_page_1based(self) -> int:
        doc = self.document()
        if doc is None or doc.pageCount() <= 0:
            return 0
        mid_y = self.viewport().height() * 0.4
        rects = self.page_rects_in_viewport()
        for page_num, rect, _sx, _sy in rects:
            if rect.top() <= mid_y <= rect.bottom():
                return page_num
        return max(1, min(doc.pageCount(), self.pageNavigator().currentPage() + 1))

    def scroll_to_synctex_target(self, target: SyncTexTarget) -> None:
        """Scroll PDF view to the target page/line box and pulse a translucent highlight."""
        rects = self.page_rects_in_viewport()
        for page_num, rect, _sx, sy in rects:
            if page_num == target.page:
                vbar = self.verticalScrollBar()
                target_y_doc = (rect.top() + vbar.value()) + target.box_top * sy
                desired_scroll = int(round(target_y_doc - self.viewport().height() * 0.35))
                vbar.setValue(max(vbar.minimum(), min(vbar.maximum(), desired_scroll)))
                break
        self._highlight_target = target
        self._highlight_alpha = 1.0
        self._fade_timer.start()
        self.viewport().update()

    def _tick_highlight_fade(self) -> None:
        self._highlight_alpha -= 0.04
        if self._highlight_alpha <= 0.0:
            self._highlight_alpha = 0.0
            self._highlight_target = None
            self._fade_timer.stop()
        self.viewport().update()

    def eventFilter(self, obj, event) -> bool:
        if obj is not self.viewport():
            return super().eventFilter(obj, event)
        etype = event.type()
        if (
            etype == QEvent.Type.MouseButtonPress
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.LeftButton
            and (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        ):
            hit = self.map_viewport_pos_to_pdf(event.position())
            if hit is not None and self._on_synctex_click:
                self._on_synctex_click(*hit)
                return True
        elif (
            etype == QEvent.Type.NativeGesture
            and isinstance(event, QNativeGestureEvent)
            and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture
        ):
            factor = 1.0 + float(event.value())
            if self._on_pinch_zoom and 0.5 < factor < 2.0:
                self._on_pinch_zoom(factor)
            return True
        elif (
            etype == QEvent.Type.Wheel
            and isinstance(event, QWheelEvent)
            and (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        ):
            delta = event.angleDelta().y()
            if delta != 0 and self._on_pinch_zoom:
                self._on_pinch_zoom(1.08 if delta > 0 else 1.0 / 1.08)
            event.accept()
            return True
        return super().eventFilter(obj, event)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        doc = self.document()
        if doc is None or doc.pageCount() <= 0:
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        outline_pen = QPen(page_outline_qcolor(), 1.0)
        painter.setPen(outline_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        vp_rect = QRectF(self.viewport().rect())
        p = get_palette()

        for page_num, rect, sx, sy in self.page_rects_in_viewport():
            if not rect.intersects(vp_rect):
                continue
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

            if (
                self._highlight_target is not None
                and page_num == self._highlight_target.page
                and self._highlight_alpha > 0.0
            ):
                t = self._highlight_target
                box_w = max(80.0, t.width * sx) if t.width > 0 else rect.width() * 0.65
                box_h = max(14.0, (t.height + 6.0) * sy)
                hx = rect.left() + t.h * sx - 3.0
                hy = rect.top() + t.box_top * sy - 3.0
                accent = QColor(p["ACCENT_GREEN"])
                accent.setAlpha(int(round(62 * self._highlight_alpha)))
                border = QColor(p["ACCENT_GREEN_FILL"])
                border.setAlpha(int(round(215 * self._highlight_alpha)))
                painter.setBrush(accent)
                painter.setPen(QPen(border, 1.5))
                painter.drawRoundedRect(QRectF(hx, hy, box_w + 6.0, box_h), 3.0, 3.0)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(outline_pen)

        painter.end()


class _ContainedIssuesList(QListWidget):
    def wheelEvent(self, event: QWheelEvent) -> None:
        super().wheelEvent(event)
        event.accept()


class _ContainedLogView(QPlainTextEdit):
    def wheelEvent(self, event: QWheelEvent) -> None:
        super().wheelEvent(event)
        event.accept()


class PDFViewerPane(QWidget):
    """Right-pane native Retina PDF viewer, image asset previewer, SyncTeX, and Build Log drawer."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        on_jump_to_source: Optional[Callable[[str, int], None]] = None,
        on_synctex_click: Optional[Callable[[int, float, float], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("pdfViewerPane")
        self.setMinimumWidth(320)

        self.on_jump_to_source = on_jump_to_source
        self.on_synctex_click = on_synctex_click

        self._pdf_path: Optional[str] = None
        self._asset_path: Optional[str] = None
        self._viewing_asset = False
        self._fit_width_mode = True
        self._last_fit_width = 0
        self._pending_snapshot: Optional[_ScrollSnapshot] = None
        self._errors: list[LatexError] = []
        self._log_has_errors = False
        self._drawer_open = False

        self._refit_timer = QTimer(self)
        self._refit_timer.setSingleShot(True)
        self._refit_timer.setInterval(50)
        self._refit_timer.timeout.connect(self._apply_fit_width)

        self.document = QPdfDocument(self)
        self.document.statusChanged.connect(self._on_doc_status_changed)
        self.search_model = QPdfSearchModel(self)
        self.search_model.setDocument(self.document)

        self._build_ui()
        self.apply_theme()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self._header = QWidget(self)
        self._header.setObjectName("paneHeader")
        hlayout = QHBoxLayout(self._header)
        hlayout.setContentsMargins(8, 0, 8, 0)
        hlayout.setSpacing(4)

        self.prev_page_btn = self._make_pane_btn(self._header, "", "Previous page", self.prev_page, icon_only=True)
        hlayout.addWidget(self.prev_page_btn, 0)

        self.page_label = QLabel("0 / 0", self._header)
        self.page_label.setObjectName("paneTitle")
        self.page_label.setMinimumWidth(46)
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hlayout.addWidget(self.page_label, 0)

        self.next_page_btn = self._make_pane_btn(self._header, "", "Next page", self.next_page, icon_only=True)
        hlayout.addWidget(self.next_page_btn, 0)

        hlayout.addStretch(1)

        self.zoom_out_btn = self._make_pane_btn(self._header, "", "Zoom out", self.zoom_out, icon_only=True)
        hlayout.addWidget(self.zoom_out_btn, 0)

        self.zoom_label = QLabel("Fit", self._header)
        self.zoom_label.setObjectName("statusMetaLabel")
        self.zoom_label.setMinimumWidth(38)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hlayout.addWidget(self.zoom_label, 0)

        self.zoom_in_btn = self._make_pane_btn(self._header, "", "Zoom in", self.zoom_in, icon_only=True)
        hlayout.addWidget(self.zoom_in_btn, 0)

        self.fit_width_btn = self._make_pane_btn(
            self._header, "", "Fit PDF to pane width", self.fit_to_width, icon_only=True, checkable=True
        )
        self.fit_width_btn.setChecked(True)
        hlayout.addWidget(self.fit_width_btn, 0)

        self.pdf_search_btn = self._make_pane_btn(
            self._header, "", "Search PDF text (⌘⇧F)", self.toggle_pdf_search, icon_only=True, checkable=True
        )
        hlayout.addWidget(self.pdf_search_btn, 0)

        self.preview_ext_btn = self._make_pane_btn(
            self._header, "Preview", "Open compiled PDF in macOS Preview (⌘⇧P)", self.open_in_external_viewer, icon_px=12
        )
        hlayout.addWidget(self.preview_ext_btn, 0)

        self.logs_btn = self._make_pane_btn(
            self._header,
            "Logs",
            "Toggle Build Log & Issues drawer (⌘L)",
            lambda: self.toggle_log_drawer(),
            checkable=True,
            icon_px=12,
        )
        hlayout.addWidget(self.logs_btn, 0)

        root_layout.addWidget(self._header, 0)

        self._search_bar = QWidget(self)
        self._search_bar.setObjectName("findBar")
        sbl = QHBoxLayout(self._search_bar)
        sbl.setContentsMargins(8, 4, 8, 4)
        sbl.setSpacing(4)
        self.pdf_search_input = QLineEdit(self._search_bar)
        self.pdf_search_input.setObjectName("findInput")
        self.pdf_search_input.setPlaceholderText("Search in PDF…")
        self.pdf_search_input.textChanged.connect(self._on_pdf_search_changed)
        self.pdf_search_input.returnPressed.connect(self.pdf_search_next)
        sbl.addWidget(self.pdf_search_input, 1)
        self.pdf_search_count = QLabel("0 / 0", self._search_bar)
        self.pdf_search_count.setObjectName("statusMetaLabel")
        self.pdf_search_count.setMinimumWidth(42)
        self.pdf_search_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sbl.addWidget(self.pdf_search_count, 0)
        self.pdf_search_prev_btn = self._make_pane_btn(
            self._search_bar, "", "Previous PDF match", self.pdf_search_prev, icon_only=True, icon_px=12
        )
        sbl.addWidget(self.pdf_search_prev_btn, 0)
        self.pdf_search_next_btn = self._make_pane_btn(
            self._search_bar, "", "Next PDF match", self.pdf_search_next, icon_only=True, icon_px=12
        )
        sbl.addWidget(self.pdf_search_next_btn, 0)
        self.pdf_search_close_btn = QPushButton("", self._search_bar)
        self.pdf_search_close_btn.setObjectName("paneBtnDanger")
        self.pdf_search_close_btn.setIconSize(QSize(11, 11))
        self.pdf_search_close_btn.clicked.connect(self.hide_pdf_search)
        sbl.addWidget(self.pdf_search_close_btn, 0)
        self._search_bar.hide()
        root_layout.addWidget(self._search_bar, 0)

        self._asset_banner = QWidget(self)
        self._asset_banner.setObjectName("assetBanner")
        abl = QHBoxLayout(self._asset_banner)
        abl.setContentsMargins(10, 0, 8, 0)
        abl.setSpacing(6)
        self.back_to_pdf_btn = QPushButton("Back to PDF", self._asset_banner)
        self.back_to_pdf_btn.setObjectName("paneBtn")
        self.back_to_pdf_btn.setIconSize(QSize(12, 12))
        self.back_to_pdf_btn.clicked.connect(self.show_compiled_pdf)
        abl.addWidget(self.back_to_pdf_btn, 0)
        self._asset_name_lbl = QLabel("", self._asset_banner)
        self._asset_name_lbl.setObjectName("statusMetaLabel")
        abl.addWidget(self._asset_name_lbl, 1)
        self._asset_banner.hide()
        root_layout.addWidget(self._asset_banner, 0)

        self._splitter = QSplitter(Qt.Orientation.Vertical, self)
        self._stack = QStackedWidget(self._splitter)

        self._empty_page = QWidget(self._stack)
        el = QVBoxLayout(self._empty_page)
        el.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_lbl = QLabel("Compile your project (⌘S) to preview the PDF here.")
        self._empty_lbl.setObjectName("statusMetaLabel")
        el.addWidget(self._empty_lbl)
        self._stack.addWidget(self._empty_page)

        self.pdf_view = _RetinaPdfView(
            self._stack,
            on_synctex_click=self._handle_synctex_click,
            on_pinch_zoom=self._handle_pinch_zoom,
        )
        self.pdf_view.setDocument(self.document)
        self.pdf_view.setSearchModel(self.search_model)
        self.pdf_view.verticalScrollBar().valueChanged.connect(self._update_page_indicator)
        self.pdf_view.installEventFilter(self)
        self._stack.addWidget(self.pdf_view)

        self._asset_view = _AssetPreviewWidget(self._stack)
        self._stack.addWidget(self._asset_view)
        self._stack.setCurrentWidget(self._empty_page)
        self._splitter.addWidget(self._stack)

        self._drawer = QWidget(self._splitter)
        self._drawer.setObjectName("logDrawer")
        dl = QVBoxLayout(self._drawer)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(0)

        dh = QWidget(self._drawer)
        dh.setObjectName("logDrawerHeader")
        dhl = QHBoxLayout(dh)
        dhl.setContentsMargins(8, 0, 8, 0)
        dhl.setSpacing(4)

        self.issues_tab_btn = QPushButton("Issues (0)", dh)
        self.issues_tab_btn.setObjectName("paneBtn")
        self.issues_tab_btn.setProperty("hasIcon", "false")
        self.issues_tab_btn.setCheckable(True)
        self.issues_tab_btn.setChecked(True)
        self.issues_tab_btn.clicked.connect(lambda: self._switch_drawer_tab("issues"))
        dhl.addWidget(self.issues_tab_btn, 0)

        self.raw_log_tab_btn = QPushButton("Raw Log", dh)
        self.raw_log_tab_btn.setObjectName("paneBtn")
        self.raw_log_tab_btn.setProperty("hasIcon", "false")
        self.raw_log_tab_btn.setCheckable(True)
        self.raw_log_tab_btn.clicked.connect(lambda: self._switch_drawer_tab("raw"))
        dhl.addWidget(self.raw_log_tab_btn, 0)

        dhl.addStretch(1)

        self.drawer_close_btn = QPushButton("", dh)
        self.drawer_close_btn.setObjectName("paneBtnDanger")
        self.drawer_close_btn.setIconSize(QSize(11, 11))
        self.drawer_close_btn.setToolTip("Close Build Log drawer")
        self.drawer_close_btn.clicked.connect(lambda: self.toggle_log_drawer(force_open=False))
        dhl.addWidget(self.drawer_close_btn, 0)
        dl.addWidget(dh, 0)

        self._drawer_stack = QStackedWidget(self._drawer)
        self.issues_list = _ContainedIssuesList(self._drawer_stack)
        self.issues_list.setObjectName("issuesList")
        self.issues_list.setIconSize(QSize(14, 14))
        self.issues_list.itemClicked.connect(self._on_issue_clicked)
        self._drawer_stack.addWidget(self.issues_list)

        self.raw_log_view = _ContainedLogView(self._drawer_stack)
        self.raw_log_view.setObjectName("rawLogView")
        self.raw_log_view.setReadOnly(True)
        self.raw_log_view.setFont(make_mono_font(11))
        self._drawer_stack.addWidget(self.raw_log_view)
        dl.addWidget(self._drawer_stack, 1)

        self._drawer.hide()
        self._splitter.addWidget(self._drawer)
        self._splitter.setStretchFactor(0, 4)
        self._splitter.setStretchFactor(1, 1)
        root_layout.addWidget(self._splitter, 1)

    def _make_pane_btn(
        self,
        parent: QWidget,
        text: str,
        tooltip: str,
        slot: Callable[[], object],
        *,
        icon_only: bool = False,
        checkable: bool = False,
        icon_px: int = 13,
    ) -> QPushButton:
        btn = QPushButton(text, parent)
        btn.setObjectName("paneBtn")
        if icon_only:
            btn.setProperty("iconOnly", "true")
        if checkable:
            btn.setCheckable(True)
        btn.setToolTip(tooltip)
        btn.setIconSize(QSize(icon_px, icon_px))
        btn.clicked.connect(slot)
        return btn

    def _capture_scroll(self) -> _ScrollSnapshot:
        vb = self.pdf_view.verticalScrollBar()
        hb = self.pdf_view.horizontalScrollBar()
        v_max = max(0, vb.maximum())
        h_max = max(0, hb.maximum())
        return _ScrollSnapshot(
            v_frac=(vb.value() / v_max) if v_max > 0 else 0.0,
            h_frac=(hb.value() / h_max) if h_max > 0 else 0.0,
        )

    def _restore_scroll(self, snap: _ScrollSnapshot) -> None:
        vb = self.pdf_view.verticalScrollBar()
        hb = self.pdf_view.horizontalScrollBar()
        v_max = max(0, vb.maximum())
        h_max = max(0, hb.maximum())
        vb.setValue(int(round(snap.v_frac * v_max)) if v_max > 0 else 0)
        hb.setValue(int(round(snap.h_frac * h_max)) if h_max > 0 else 0)
        self._update_page_indicator()

    def load_pdf(self, pdf_path: str, preserve_scroll: bool = True) -> None:
        norm = os.path.abspath(pdf_path)
        if not os.path.isfile(norm):
            return
        if preserve_scroll and self.document.pageCount() > 0:
            self._pending_snapshot = self._capture_scroll()
        else:
            self._pending_snapshot = None

        self._pdf_path = norm
        self._viewing_asset = False
        self._asset_banner.hide()
        self.document.load(norm)
        self._stack.setCurrentWidget(self.pdf_view)

    def _on_doc_status_changed(self, status: QPdfDocument.Status) -> None:
        if status == QPdfDocument.Status.Error:
            self.page_label.setText("0 / 0")
            self._stack.setCurrentWidget(self._empty_page)
            return
        if status != QPdfDocument.Status.Ready:
            return
        if self._fit_width_mode:
            self._apply_fit_width(force=True)
        self._update_page_indicator()
        if self._pending_snapshot is not None:
            snap = self._pending_snapshot
            self._pending_snapshot = None
            QTimer.singleShot(0, lambda s=snap: self._restore_scroll(s))
        self.pdf_view.viewport().update()

    def preview_asset(self, asset_path: str) -> None:
        norm = os.path.abspath(asset_path)
        if not os.path.isfile(norm):
            return
        if norm.lower().endswith(".pdf"):
            self._asset_path = norm
            self._viewing_asset = True
            self._asset_name_lbl.setText(f"Previewing PDF asset: {os.path.basename(norm)}")
            self._asset_banner.show()
            self.document.load(norm)
            self._stack.setCurrentWidget(self.pdf_view)
            return

        if self._asset_view.set_image_file(norm):
            self._asset_path = norm
            self._viewing_asset = True
            self._asset_name_lbl.setText(f"Previewing image: {os.path.basename(norm)}")
            self._asset_banner.show()
            self._stack.setCurrentWidget(self._asset_view)
            self.zoom_label.setText("100%")

    def show_compiled_pdf(self) -> None:
        self._viewing_asset = False
        self._asset_banner.hide()
        if self._pdf_path and os.path.isfile(self._pdf_path):
            self.document.load(self._pdf_path)
            self._stack.setCurrentWidget(self.pdf_view)
        else:
            self._stack.setCurrentWidget(self._empty_page)

    def _apply_fit_width(self, *, force: bool = False) -> None:
        if not self._fit_width_mode or self.document.pageCount() <= 0:
            return
        outer_w = self.pdf_view.width()
        if not force and outer_w == self._last_fit_width:
            return
        max_pt_w = max(self.document.pagePointSize(i).width() for i in range(self.document.pageCount()))
        if max_pt_w <= 0:
            return
        self._last_fit_width = outer_w
        margins = self.pdf_view.documentMargins()
        sb_reserve = max(15, self.pdf_view.verticalScrollBar().sizeHint().width())
        avail_w = max(120, outer_w - margins.left() - margins.right() - sb_reserve - 16)
        dpi_scale = self.pdf_view.logicalDpiX() / 72.0
        target_zoom = max(MIN_ZOOM, min(MAX_ZOOM, avail_w / (max_pt_w * dpi_scale)))
        if abs(target_zoom - self.pdf_view.zoomFactor()) >= 0.01:
            self.pdf_view.setZoomFactor(target_zoom)
        self.zoom_label.setText(f"{int(round(self.pdf_view.zoomFactor() * 100))}%")

    def eventFilter(self, obj, event) -> bool:
        if (
            obj is self.pdf_view
            and event.type() == QEvent.Type.Resize
            and self._fit_width_mode
            and self.document.pageCount() > 0
            and self.pdf_view.width() != self._last_fit_width
        ):
            self._refit_timer.start()
        return super().eventFilter(obj, event)

    def zoom_in(self) -> None:
        self._set_zoom(self.pdf_view.zoomFactor() * ZOOM_STEP)

    def zoom_out(self) -> None:
        self._set_zoom(self.pdf_view.zoomFactor() / ZOOM_STEP)

    def _handle_pinch_zoom(self, factor: float) -> None:
        snap = self._capture_scroll()
        self._set_zoom(self.pdf_view.zoomFactor() * factor)
        QTimer.singleShot(0, lambda s=snap: self._restore_scroll(s))

    def _set_zoom(self, zoom: float) -> None:
        clamped = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        self._fit_width_mode = False
        self._refit_timer.stop()
        self.fit_width_btn.setChecked(False)
        if self._viewing_asset and self._stack.currentWidget() is self._asset_view:
            self._asset_view.set_zoom(clamped)
        else:
            self.pdf_view.setZoomFactor(clamped)
        self.zoom_label.setText(f"{int(round(clamped * 100))}%")
        self._update_page_indicator()

    def fit_to_width(self) -> None:
        self._fit_width_mode = True
        self.fit_width_btn.setChecked(True)
        if self._viewing_asset and self._stack.currentWidget() is self._asset_view:
            self._asset_view.set_zoom(1.0)
            self.zoom_label.setText("Fit")
        else:
            self._apply_fit_width(force=True)

    def page_count(self) -> int:
        return self.document.pageCount()

    def current_page(self) -> int:
        return self.pdf_view.current_page_1based()

    def prev_page(self) -> None:
        cur = self.current_page()
        if cur > 1:
            self.go_to_page(cur - 1)

    def next_page(self) -> None:
        cur = self.current_page()
        if 0 < cur < self.page_count():
            self.go_to_page(cur + 1)

    def go_to_page(self, page_number: int) -> None:
        if self.page_count() <= 0:
            return
        clamped = max(1, min(self.page_count(), int(page_number)))
        rects = self.pdf_view.page_rects_in_viewport()
        for pn, rect, _sx, _sy in rects:
            if pn == clamped:
                vbar = self.pdf_view.verticalScrollBar()
                target = int(round(rect.top() + vbar.value() - 8))
                vbar.setValue(max(vbar.minimum(), min(vbar.maximum(), target)))
                break
        self._update_page_indicator()

    def _update_page_indicator(self) -> None:
        total = self.page_count()
        cur = self.current_page() if total > 0 else 0
        self.page_label.setText(f"{cur} / {total}")

    def jump_to_synctex_target(self, target: SyncTexTarget) -> None:
        if self._viewing_asset:
            self.show_compiled_pdf()
        self.pdf_view.scroll_to_synctex_target(target)
        self._update_page_indicator()

    def _handle_synctex_click(self, page_num: int, x_pt: float, y_pt: float) -> None:
        if self.on_synctex_click:
            self.on_synctex_click(page_num, x_pt, y_pt)

    def open_in_external_viewer(self) -> None:
        target = self._asset_path if self._viewing_asset else self._pdf_path
        if target and os.path.isfile(target) and sys.platform == "darwin":
            subprocess.Popen(["open", "-a", "Preview", target])

    def toggle_pdf_search(self) -> None:
        if self._search_bar.isVisible():
            self.hide_pdf_search()
        else:
            self._search_bar.show()
            self.pdf_search_btn.setChecked(True)
            self.pdf_search_input.setFocus()
            self.pdf_search_input.selectAll()

    def hide_pdf_search(self) -> None:
        self._search_bar.hide()
        self.pdf_search_btn.setChecked(False)
        self.search_model.setSearchString("")
        self.pdf_view.setCurrentSearchResultIndex(-1)
        self.pdf_search_count.setText("0 / 0")

    def _on_pdf_search_changed(self, text: str) -> None:
        self.search_model.setSearchString(text)
        QTimer.singleShot(40, self._refresh_pdf_search_count)

    def _refresh_pdf_search_count(self) -> None:
        count = self.search_model.rowCount()
        if count <= 0:
            self.pdf_search_count.setText("0 / 0")
            self.pdf_view.setCurrentSearchResultIndex(-1)
            return
        idx = self.pdf_view.currentSearchResultIndex()
        if idx < 0 or idx >= count:
            idx = 0
            self.pdf_view.setCurrentSearchResultIndex(0)
        self.pdf_search_count.setText(f"{idx + 1} / {count}")

    def _step_pdf_search(self, delta: int) -> None:
        count = self.search_model.rowCount()
        if count <= 0:
            return
        idx = (self.pdf_view.currentSearchResultIndex() + delta) % count
        self.pdf_view.setCurrentSearchResultIndex(idx)
        self.pdf_search_count.setText(f"{idx + 1} / {count}")

    def pdf_search_next(self) -> None:
        self._step_pdf_search(1)

    def pdf_search_prev(self) -> None:
        self._step_pdf_search(-1)

    def _style_logs_button(self, palette: dict[str, str]) -> None:
        self.logs_btn.setIcon(
            make_icon("log", "#FFFFFF" if self._log_has_errors else palette["SIDEBAR_FG"], 12)
        )
        if self._log_has_errors:
            self.logs_btn.setStyleSheet(
                f"background-color: {palette['STATUS_RED_BG']}; color: #FFFFFF; border-color: {palette['STATUS_RED_BG']};"
            )
        else:
            self.logs_btn.setStyleSheet("")
        repolish(self.logs_btn)

    def update_build_log(
        self,
        log_output: str,
        errors: list[LatexError],
        *,
        auto_open_on_error: bool = False,
    ) -> None:
        self._errors = list(errors)
        self.raw_log_view.setPlainText(log_output or "")

        p = get_palette()
        self.issues_list.clear()
        err_count = 0
        warn_count = 0
        for err in self._errors:
            is_err = err.severity == "error"
            if is_err:
                err_count += 1
            else:
                warn_count += 1
            label = f"{err.relpath}:{err.line} — {err.message}"
            item = QListWidgetItem(label)
            item.setIcon(
                make_icon(
                    "error" if is_err else "warning",
                    p["STATUS_RED"] if is_err else p["STATUS_AMBER"],
                    14,
                )
            )
            item.setData(Qt.ItemDataRole.UserRole, err)
            item.setToolTip(err.context or label)
            self.issues_list.addItem(item)

        total_issues = err_count + warn_count
        self._log_has_errors = err_count > 0
        self.issues_tab_btn.setText(f"Issues ({total_issues})")
        self.logs_btn.setText(f"Logs ({err_count})" if err_count > 0 else "Logs")
        self._style_logs_button(p)

        if auto_open_on_error and err_count > 0:
            self._switch_drawer_tab("issues")
            self.toggle_log_drawer(force_open=True)

    def _on_issue_clicked(self, item: QListWidgetItem) -> None:
        err = item.data(Qt.ItemDataRole.UserRole)
        if err is not None and self.on_jump_to_source:
            self.on_jump_to_source(err.filepath, err.line)

    def _switch_drawer_tab(self, tab_name: str) -> None:
        is_issues = tab_name == "issues"
        self.issues_tab_btn.setChecked(is_issues)
        self.raw_log_tab_btn.setChecked(not is_issues)
        self._drawer_stack.setCurrentWidget(self.issues_list if is_issues else self.raw_log_view)

    def toggle_log_drawer(self, force_open: Optional[bool] = None) -> None:
        want = (not self._drawer_open) if force_open is None else bool(force_open)
        self._drawer_open = want
        self._drawer.setVisible(want)
        self.logs_btn.setChecked(want)
        if want:
            h = max(300, self.height())
            self._splitter.setSizes([int(h * 0.72), int(h * 0.28)])

    def clear(self) -> None:
        self._pdf_path = None
        self._asset_path = None
        self._viewing_asset = False
        self._asset_banner.hide()
        self.document.close()
        self._asset_view.clear_image()
        self._stack.setCurrentWidget(self._empty_page)
        self.page_label.setText("0 / 0")

    def apply_theme(self, mode: Optional[str] = None) -> None:
        p = get_palette(mode)
        fg = p["SIDEBAR_FG"]
        self.prev_page_btn.setIcon(make_icon("chevron_left", fg, 13))
        self.next_page_btn.setIcon(make_icon("chevron_right", fg, 13))
        self.zoom_out_btn.setIcon(make_icon("zoom_out", fg, 13))
        self.zoom_in_btn.setIcon(make_icon("zoom_in", fg, 13))
        self.fit_width_btn.setIcon(make_icon("fit_width", fg, 13))
        self.pdf_search_btn.setIcon(make_icon("search", fg, 13))
        self.preview_ext_btn.setIcon(make_icon("external", fg, 12))
        self.back_to_pdf_btn.setIcon(make_icon("arrow_left", fg, 12))
        self.pdf_search_prev_btn.setIcon(make_icon("chevron_up", fg, 12))
        self.pdf_search_next_btn.setIcon(make_icon("chevron_down", fg, 12))
        self.pdf_search_close_btn.setIcon(make_icon("close", fg, 12, stroke_width=1.7))
        self.drawer_close_btn.setIcon(make_icon("close", fg, 12, stroke_width=1.7))

        pal = self.pdf_view.palette()
        pal.setColor(QPalette.ColorRole.Dark, QColor(p["VIEWER_BG"]))
        pal.setColor(QPalette.ColorRole.Window, QColor(p["VIEWER_BG"]))
        self.pdf_view.setPalette(pal)
        self.pdf_view.viewport().update()
        self._asset_view.apply_theme(mode)
        self._empty_page.setStyleSheet(f"background-color: {p['VIEWER_BG']};")
        self._style_logs_button(p)
