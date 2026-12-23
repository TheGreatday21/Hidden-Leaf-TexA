"""Center-pane tabbed LaTeX editor with live theme highlighting, Find & Replace, and SyncTeX."""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
from typing import Callable, Optional

from PySide6.QtCore import QRect, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QKeyEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from autocomplete import LatexAutocompleteController
from theme import get_palette, get_syntax_colors, make_icon, make_mono_font, repolish

DEFAULT_FONT_SIZE = 11
MIN_FONT_SIZE = 9
MAX_FONT_SIZE = 24

_LATEX_EXTENSIONS = {
    "",
    ".tex",
    ".sty",
    ".cls",
    ".bib",
    ".bst",
    ".ltx",
    ".def",
    ".cfg",
    ".tikz",
    ".clo",
    ".dtx",
    ".ins",
}

_RE_COMMENT = re.compile(r"(?<!\\)(?:\\\\)*(%[^\n]*)")
_RE_STRUCTURAL = re.compile(r"\\(?:begin|end|documentclass|usepackage|input|include)\b")
_RE_COMMAND = re.compile(r"\\[a-zA-Z@]+\*?")
_RE_BRACE = re.compile(r"[{}[\]]")
_RE_INLINE_MATH = re.compile(
    r"(?<!\\)(?:\\\\)*(\$(?!\$)[^$\n]+(?<!\\)(?:\\\\)*\$|\\\([^\n]*?(?<!\\)(?:\\\\)*\\\))"
)
_RE_DISPLAY_OPEN = re.compile(r"(?<!\\)(?:\\\\)*(\$\$|\\\[)")
_RE_DISPLAY_CLOSE = re.compile(r"(?<!\\)(?:\\\\)*(\$\$|\\\])")


class _LatexSyntaxHighlighter(QSyntaxHighlighter):
    """Theme-aware LaTeX syntax highlighter synced with theme.get_syntax_colors()."""

    def __init__(self, document: QTextDocument, *, enabled: bool = True) -> None:
        super().__init__(document)
        self._enabled = enabled
        self._formats: dict[str, QTextCharFormat] = {}
        self.reload_colors()

    def set_enabled(self, enabled: bool) -> None:
        if self._enabled != enabled:
            self._enabled = enabled
            self.rehighlight()

    def reload_colors(self) -> None:
        colors = get_syntax_colors()
        self._formats = {}

        cmd_fmt = QTextCharFormat()
        cmd_fmt.setForeground(QColor(colors["command"]))
        self._formats["command"] = cmd_fmt

        struct_fmt = QTextCharFormat()
        struct_fmt.setForeground(QColor(colors["structural"]))
        struct_fmt.setFontWeight(QFont.Weight.Bold)
        self._formats["structural"] = struct_fmt

        brace_fmt = QTextCharFormat()
        brace_fmt.setForeground(QColor(colors["brace"]))
        self._formats["brace"] = brace_fmt

        math_fmt = QTextCharFormat()
        math_fmt.setForeground(QColor(colors["math"]))
        self._formats["math"] = math_fmt

        cmt_fmt = QTextCharFormat()
        cmt_fmt.setForeground(QColor(colors["comment"]))
        cmt_fmt.setFontItalic(True)
        self._formats["comment"] = cmt_fmt

    def highlightBlock(self, text: str) -> None:
        if not self._enabled:
            self.setCurrentBlockState(0)
            return

        # Track multi-line display math ($$ ... $$ or \[ ... \]) via block state 1.
        prev_state = self.previousBlockState()
        self.setCurrentBlockState(0)
        comment_start = len(text)
        cmt_match = _RE_COMMENT.search(text)
        if cmt_match:
            comment_start = cmt_match.start(1)
        code_part = text[:comment_start]

        if prev_state == 1:
            close_m = _RE_DISPLAY_CLOSE.search(code_part)
            if close_m:
                self.setFormat(0, close_m.end(1), self._formats["math"])
            else:
                self.setFormat(0, len(code_part), self._formats["math"])
                self.setCurrentBlockState(1)
                if cmt_match:
                    self.setFormat(comment_start, len(text) - comment_start, self._formats["comment"])
                return
        else:
            # Handle inline $$...$$ and \[...\] inside single line, or open multi-line block.
            idx = 0
            while idx < len(code_part):
                open_m = _RE_DISPLAY_OPEN.search(code_part, idx)
                if not open_m:
                    break
                close_m = _RE_DISPLAY_CLOSE.search(code_part, open_m.end(1))
                if close_m:
                    self.setFormat(open_m.start(1), close_m.end(1) - open_m.start(1), self._formats["math"])
                    idx = close_m.end(1)
                else:
                    self.setFormat(open_m.start(1), len(code_part) - open_m.start(1), self._formats["math"])
                    self.setCurrentBlockState(1)
                    break

        for m in _RE_INLINE_MATH.finditer(code_part):
            self.setFormat(m.start(1), m.end(1) - m.start(1), self._formats["math"])
        for m in _RE_BRACE.finditer(code_part):
            self.setFormat(m.start(), m.end() - m.start(), self._formats["brace"])
        for m in _RE_COMMAND.finditer(code_part):
            self.setFormat(m.start(), m.end() - m.start(), self._formats["command"])
        for m in _RE_STRUCTURAL.finditer(code_part):
            self.setFormat(m.start(), m.end() - m.start(), self._formats["structural"])

        if cmt_match:
            self.setFormat(comment_start, len(text) - comment_start, self._formats["comment"])


class _LineNumberGutter(QWidget):
    """Synchronized line-number gutter aware of soft-wrapped lines and error highlights."""

    def __init__(self, editor: _CodeEditor) -> None:
        super().__init__(editor)
        self._editor = editor
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self) -> QSize:
        return QSize(self._editor.gutter_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:
        self._editor.paint_gutter(event)

    def mousePressEvent(self, event) -> None:
        y = int(event.position().y())
        block = self._editor.firstVisibleBlock()
        top = int(round(self._editor.blockBoundingGeometry(block).translated(self._editor.contentOffset()).top()))
        bottom = top + int(round(self._editor.blockBoundingRect(block).height()))
        while block.isValid() and top <= y:
            if y < bottom:
                cur = QTextCursor(block)
                self._editor.setTextCursor(cur)
                self._editor.setFocus()
                break
            block = block.next()
            top = bottom
            bottom = top + int(round(self._editor.blockBoundingRect(block).height()))

    def wheelEvent(self, event: QWheelEvent) -> None:
        self._editor.wheelEvent(event)


class _CodeEditor(QPlainTextEdit):
    """Enhanced QPlainTextEdit with gutter, wrapped-line highlighting, and autocomplete hooks."""

    def __init__(self, owner: TabbedEditorPane, filepath: str) -> None:
        super().__init__(owner)
        self._owner = owner
        self.filepath = filepath
        self.error_line: Optional[int] = None
        self.find_ranges: list[tuple[int, int]] = []
        self.current_find_idx: int = -1

        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        self.setTabStopDistance(22.0)

        self.gutter = _LineNumberGutter(self)
        self.highlighter = _LatexSyntaxHighlighter(
            self.document(),
            enabled=self._owner._is_latex_file(filepath),
        )

        self.blockCountChanged.connect(self._update_gutter_margins)
        self.updateRequest.connect(self._update_gutter)
        self.cursorPositionChanged.connect(self._on_cursor_changed)

        self.apply_theme()
        self.setFont(make_mono_font(self._owner.font_size))
        self._update_gutter_margins(0)

    def gutter_width(self) -> int:
        digits = max(3, len(str(max(1, self.blockCount()))))
        space = 16 + self.fontMetrics().horizontalAdvance("9") * digits
        return max(44, space)

    def _update_gutter_margins(self, _count: int) -> None:
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _update_gutter(self, rect: QRect, dy: int) -> None:
        if dy:
            self.gutter.scroll(0, dy)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_gutter_margins(0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        cr = self.contentsRect()
        self.gutter.setGeometry(QRect(cr.left(), cr.top(), self.gutter_width(), cr.height()))

    def _on_cursor_changed(self) -> None:
        self.refresh_extra_selections()
        self.gutter.update()
        self._owner._update_status_bar()

    def apply_theme(self) -> None:
        p = get_palette()
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Base, QColor(p["EDITOR_BG"]))
        pal.setColor(QPalette.ColorRole.Text, QColor(p["EDITOR_FG"]))
        pal.setColor(QPalette.ColorRole.Highlight, QColor(p["SELECT_BG"]))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor(p["EDITOR_FG"]))
        self.setPalette(pal)
        self.setStyleSheet(
            f"QPlainTextEdit {{"
            f"  background-color: {p['EDITOR_BG']};"
            f"  color: {p['EDITOR_FG']};"
            f"  selection-background-color: {p['SELECT_BG']};"
            f"  selection-color: {p['EDITOR_FG']};"
            f"  border: none;"
            f"}}"
        )
        self.highlighter.reload_colors()
        self.highlighter.rehighlight()
        self.refresh_extra_selections()
        self.gutter.update()

    def paint_gutter(self, event: QPaintEvent) -> None:
        p = get_palette()
        painter = QPainter(self.gutter)
        painter.fillRect(event.rect(), QColor(p["GUTTER_BG"]))
        painter.setPen(QColor(p["BORDER_LIGHT"]))
        painter.drawLine(self.gutter.width() - 1, event.rect().top(), self.gutter.width() - 1, event.rect().bottom())

        cur_line = self.textCursor().blockNumber() + 1
        block = self.firstVisibleBlock()
        block_num = block.blockNumber() + 1
        top = int(round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top()))
        block_h = int(round(self.blockBoundingRect(block).height()))
        bottom = top + block_h
        line_h = self.fontMetrics().height()

        painter.setFont(self.font())
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                if self.error_line == block_num:
                    painter.fillRect(0, top, self.gutter.width() - 1, block_h, QColor(p["ERROR_LINE_BG"]))
                    painter.setPen(QColor(p["ERROR_NUM_FG"]))
                elif cur_line == block_num:
                    painter.fillRect(0, top, self.gutter.width() - 1, block_h, QColor(p["ACTIVE_LINE_BG"]))
                    painter.setPen(QColor(p["EDITOR_FG"]))
                else:
                    painter.setPen(QColor(p["GUTTER_FG"]))
                painter.drawText(
                    0,
                    top,
                    self.gutter.width() - 9,
                    line_h,
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    str(block_num),
                )
            block = block.next()
            block_num += 1
            top = bottom
            block_h = int(round(self.blockBoundingRect(block).height()))
            bottom = top + block_h
        painter.end()

    def refresh_extra_selections(self) -> None:
        """Rebuild active-line, error-line, and Find match highlights from the current palette."""
        p = get_palette()
        selections: list[QTextEdit.ExtraSelection] = []

        active_sel = QTextEdit.ExtraSelection()
        active_sel.format.setBackground(QColor(p["ACTIVE_LINE_BG"]))
        active_sel.format.setProperty(QTextCharFormat.Property.FullWidthSelection, True)
        active_sel.cursor = self.textCursor()
        active_sel.cursor.clearSelection()
        selections.append(active_sel)

        if self.error_line is not None and self.error_line >= 1:
            block = self.document().findBlockByLineNumber(self.error_line - 1)
            if block.isValid():
                err_sel = QTextEdit.ExtraSelection()
                err_sel.format.setBackground(QColor(p["ERROR_LINE_BG"]))
                err_sel.format.setProperty(QTextCharFormat.Property.FullWidthSelection, True)
                err_sel.cursor = QTextCursor(block)
                selections.append(err_sel)

        match_bg = QColor(p["FIND_MATCH_BG"])
        cur_match_bg = QColor(p["FIND_CURRENT_BG"])
        match_fg = QColor(p["FIND_MATCH_FG"])
        for idx, (start, end) in enumerate(self.find_ranges):
            if end <= start:
                continue
            fs = QTextEdit.ExtraSelection()
            fs.format.setBackground(cur_match_bg if idx == self.current_find_idx else match_bg)
            fs.format.setForeground(match_fg)
            cur = self.textCursor()
            cur.setPosition(start)
            cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            fs.cursor = cur
            selections.append(fs)

        self.setExtraSelections(selections)

    def wheelEvent(self, event: QWheelEvent) -> None:
        super().wheelEvent(event)
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        ac = self._owner.autocomplete
        key = event.key()
        mods = event.modifiers()

        # Manual autocomplete trigger: Ctrl+Space (Qt maps physical Control to MetaModifier on macOS).
        if key == Qt.Key.Key_Space and (mods & Qt.KeyboardModifier.MetaModifier):
            ac.update_for_edit(self, manual=True, is_latex=self._owner._is_latex_file(self.filepath))
            event.accept()
            return

        if ac.is_visible:
            if key == Qt.Key.Key_Down:
                ac.move_selection(1)
                event.accept()
                return
            if key == Qt.Key.Key_Up:
                ac.move_selection(-1)
                event.accept()
                return
            if key in (Qt.Key.Key_Tab, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if ac.accept_selected():
                    event.accept()
                    return
            if key == Qt.Key.Key_Escape:
                ac.dismiss()
                event.accept()
                return

        # Tab / Shift+Tab indentation (2 spaces).
        if key == Qt.Key.Key_Tab and not (mods & Qt.KeyboardModifier.ControlModifier):
            cursor = self.textCursor()
            if cursor.hasSelection():
                self._owner._indent_selection(self, outdent=False)
            else:
                cursor.insertText("  ")
            event.accept()
            return
        if key == Qt.Key.Key_Backtab:
            self._owner._indent_selection(self, outdent=True)
            event.accept()
            return

        # Auto-indentation on Return.
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
        ):
            cursor = self.textCursor()
            line = cursor.block().text()
            indent_m = re.match(r"^[ \t]*", line[: cursor.positionInBlock()])
            indent = indent_m.group(0) if indent_m else ""
            if line[: cursor.positionInBlock()].rstrip().endswith("{"):
                indent += "  "
            cursor.insertText("\n" + indent)
            self.setTextCursor(cursor)
            self.ensureCursorVisible()
            event.accept()
            return

        if key == Qt.Key.Key_Escape and self._owner._find_bar.isVisible():
            self._owner.hide_find_bar()
            event.accept()
            return

        super().keyPressEvent(event)

        # Trigger live autocomplete on printable/backspace keys.
        text_ch = event.text()
        if (
            self._owner._is_latex_file(self.filepath)
            and not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier))
            and (
                (text_ch and (text_ch.isalnum() or text_ch in "\\{}_-:*./"))
                or key == Qt.Key.Key_Backspace
            )
        ):
            ac.update_for_edit(self, manual=False, is_latex=True)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End):
            ac.dismiss()


@dataclass
class _EditorTab:
    filepath: str
    editor: _CodeEditor
    dirty: bool = False
    loading: bool = False


class _TabItemWidget(QWidget):
    """Individual tab header pill with active green top bar, dirty dot, and unified close X."""

    def __init__(
        self,
        filepath: str,
        display_name: str,
        *,
        active: bool,
        dirty: bool,
        on_select: Callable[[str], None],
        on_close: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.filepath = filepath
        self._active = active
        self._dirty = dirty
        self._on_select = on_select
        self._on_close = on_close

        p = get_palette()
        self.setToolTip(filepath)
        self.setFixedHeight(35)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        bg = p["EDITOR_BG"] if active else p["SIDEBAR_HEADER_BG"]
        fg = p["EDITOR_FG"] if active else p["SIDEBAR_MUTED"]
        border_top = f"2px solid {p['ACCENT_GREEN']}" if active else "2px solid transparent"
        self.setStyleSheet(
            f"QWidget#tabPill {{"
            f"  background-color: {bg};"
            f"  border-top: {border_top};"
            f"  border-right: 1px solid {p['BORDER_LIGHT']};"
            f"}}"
        )
        self.setObjectName("tabPill")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 5, 0)
        layout.setSpacing(6)

        label_text = f"{display_name} *" if dirty else display_name
        lbl = QLabel(label_text, self)
        lbl.setStyleSheet(
            f"color: {fg}; font-size: 11px; font-weight: {'600' if active else '500'};"
            f" background: transparent; border: none;"
        )
        layout.addWidget(lbl, 0)

        close_btn = QPushButton("", self)
        close_btn.setIcon(make_icon("close", fg, 12, stroke_width=1.7))
        close_btn.setIconSize(QSize(11, 11))
        close_btn.setFixedSize(18, 18)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setToolTip("Close tab (⌘W)")
        close_btn.setStyleSheet(
            f"QPushButton {{"
            f"  background: transparent; border: none; border-radius: 4px; padding: 0px;"
            f"}}"
            f"QPushButton:hover {{"
            f"  background-color: {p['CLOSE_HOVER_BG']};"
            f"}}"
        )
        close_btn.clicked.connect(lambda: self._on_close(self.filepath))
        layout.addWidget(close_btn, 0)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_select(self.filepath)
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self._on_close(self.filepath)
            event.accept()
            return
        super().mousePressEvent(event)


class _ContainedTabScrollArea(QScrollArea):
    """Horizontal tab strip that keeps mousewheel scrolling strictly contained."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        hb = self.horizontalScrollBar()
        delta = event.angleDelta().y() or event.angleDelta().x()
        if hb is not None and hb.maximum() > hb.minimum() and delta != 0:
            hb.setValue(max(hb.minimum(), min(hb.maximum(), hb.value() - int(delta))))
        event.accept()


class TabbedEditorPane(QWidget):
    """Center-pane tabbed LaTeX editor with syntax highlighting, autocomplete, Find & SyncTeX."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        on_content_modified: Optional[Callable[[str], None]] = None,
        on_active_file_changed: Optional[Callable[[Optional[str]], None]] = None,
        on_forward_sync: Optional[Callable[[str, int, int], None]] = None,
        get_project_dir: Optional[Callable[[], Optional[str]]] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("editorPane")
        self.setMinimumWidth(320)

        self.on_content_modified = on_content_modified
        self.on_active_file_changed = on_active_file_changed
        self.on_forward_sync = on_forward_sync
        self._get_project_dir = get_project_dir or (lambda: None)

        self.font_size = DEFAULT_FONT_SIZE
        self._tabs: dict[str, _EditorTab] = {}
        self._tab_order: list[str] = []
        self._active_path: Optional[str] = None
        self._case_sensitive = False

        self.autocomplete = LatexAutocompleteController(
            self,
            get_project_dir=self._get_project_dir,
            get_open_buffers=self.get_open_buffers,
            on_after_insert=self._handle_autocomplete_inserted,
        )

        self._build_ui()
        self.apply_theme()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self._tab_host = QWidget(self)
        self._tab_host.setObjectName("tabBarHost")
        tab_host_layout = QHBoxLayout(self._tab_host)
        tab_host_layout.setContentsMargins(0, 0, 0, 0)
        tab_host_layout.setSpacing(0)

        self._tab_scroll = _ContainedTabScrollArea(self._tab_host)
        self._tab_scroll.setWidgetResizable(True)
        self._tab_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._tab_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._tab_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._tab_scroll.setStyleSheet("background: transparent; border: none;")

        self._tab_strip = QWidget()
        self._tab_strip.setStyleSheet("background: transparent;")
        self._tab_layout = QHBoxLayout(self._tab_strip)
        self._tab_layout.setContentsMargins(0, 0, 0, 0)
        self._tab_layout.setSpacing(0)
        self._tab_layout.addStretch(1)
        self._tab_scroll.setWidget(self._tab_strip)
        tab_host_layout.addWidget(self._tab_scroll, 1)
        root_layout.addWidget(self._tab_host, 0)

        self._find_bar = QWidget(self)
        self._find_bar.setObjectName("findBar")
        fb_layout = QVBoxLayout(self._find_bar)
        fb_layout.setContentsMargins(8, 5, 8, 5)
        fb_layout.setSpacing(4)

        row1 = QHBoxLayout()
        row1.setSpacing(4)
        self.find_input = QLineEdit(self._find_bar)
        self.find_input.setObjectName("findInput")
        self.find_input.setPlaceholderText("Find…")
        self.find_input.textChanged.connect(self._refresh_find_matches)
        self.find_input.returnPressed.connect(self.find_next)
        row1.addWidget(self.find_input, 1)

        self.match_count_lbl = QLabel("0 / 0", self._find_bar)
        self.match_count_lbl.setObjectName("statusMetaLabel")
        self.match_count_lbl.setMinimumWidth(46)
        self.match_count_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row1.addWidget(self.match_count_lbl, 0)

        self.case_btn = QPushButton("Aa", self._find_bar)
        self.case_btn.setObjectName("paneBtn")
        self.case_btn.setProperty("hasIcon", "false")
        self.case_btn.setCheckable(True)
        self.case_btn.setToolTip("Match case")
        self.case_btn.clicked.connect(self._toggle_case_sensitive)
        row1.addWidget(self.case_btn, 0)

        self.find_prev_btn = QPushButton("", self._find_bar)
        self.find_prev_btn.setObjectName("paneBtn")
        self.find_prev_btn.setProperty("iconOnly", "true")
        self.find_prev_btn.setToolTip("Previous match")
        self.find_prev_btn.setIconSize(QSize(12, 12))
        self.find_prev_btn.clicked.connect(self.find_prev)
        row1.addWidget(self.find_prev_btn, 0)

        self.find_next_btn = QPushButton("", self._find_bar)
        self.find_next_btn.setObjectName("paneBtn")
        self.find_next_btn.setProperty("iconOnly", "true")
        self.find_next_btn.setToolTip("Next match")
        self.find_next_btn.setIconSize(QSize(12, 12))
        self.find_next_btn.clicked.connect(self.find_next)
        row1.addWidget(self.find_next_btn, 0)

        self.find_close_btn = QPushButton("", self._find_bar)
        self.find_close_btn.setObjectName("paneBtnDanger")
        self.find_close_btn.setToolTip("Close Find (Esc)")
        self.find_close_btn.setIconSize(QSize(11, 11))
        self.find_close_btn.clicked.connect(self.hide_find_bar)
        row1.addWidget(self.find_close_btn, 0)
        fb_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(4)
        self.replace_input = QLineEdit(self._find_bar)
        self.replace_input.setObjectName("findInput")
        self.replace_input.setPlaceholderText("Replace…")
        self.replace_input.returnPressed.connect(self.replace_current)
        row2.addWidget(self.replace_input, 1)

        self.replace_btn = QPushButton("Replace", self._find_bar)
        self.replace_btn.setObjectName("paneBtn")
        self.replace_btn.setProperty("hasIcon", "false")
        self.replace_btn.clicked.connect(self.replace_current)
        row2.addWidget(self.replace_btn, 0)

        self.replace_all_btn = QPushButton("Replace All", self._find_bar)
        self.replace_all_btn.setObjectName("paneBtn")
        self.replace_all_btn.setProperty("hasIcon", "false")
        self.replace_all_btn.clicked.connect(self.replace_all)
        row2.addWidget(self.replace_all_btn, 0)
        fb_layout.addLayout(row2)

        self._find_bar.hide()
        root_layout.addWidget(self._find_bar, 0)

        self._stack = QStackedWidget(self)
        self._empty_widget = QWidget(self._stack)
        empty_layout = QVBoxLayout(self._empty_widget)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label = QLabel("Select a .tex, .bib, .sty, or .cls file from the left pane to begin editing.")
        self._empty_label.setObjectName("statusMetaLabel")
        empty_layout.addWidget(self._empty_label)
        self._stack.addWidget(self._empty_widget)
        root_layout.addWidget(self._stack, 1)

        self._status_bar = QWidget(self)
        self._status_bar.setObjectName("editorStatusBar")
        sb_layout = QHBoxLayout(self._status_bar)
        sb_layout.setContentsMargins(10, 0, 8, 0)
        sb_layout.setSpacing(10)

        self._pos_lbl = QLabel("Ln 1, Col 1", self._status_bar)
        self._pos_lbl.setObjectName("statusMetaLabel")
        sb_layout.addWidget(self._pos_lbl, 0)

        self._file_lbl = QLabel("", self._status_bar)
        self._file_lbl.setObjectName("statusMetaLabel")
        sb_layout.addWidget(self._file_lbl, 1)

        self.synctex_btn = QPushButton("PDF", self._status_bar)
        self.synctex_btn.setObjectName("paneBtn")
        self.synctex_btn.setIconSize(QSize(12, 12))
        self.synctex_btn.setFixedHeight(21)
        self.synctex_btn.setToolTip("Jump to PDF location via SyncTeX (⌘⇧J)")
        self.synctex_btn.clicked.connect(self.trigger_forward_sync)
        sb_layout.addWidget(self.synctex_btn, 0)

        self._enc_lbl = QLabel("UTF-8", self._status_bar)
        self._enc_lbl.setObjectName("statusMetaLabel")
        sb_layout.addWidget(self._enc_lbl, 0)

        root_layout.addWidget(self._status_bar, 0)

    def _is_latex_file(self, path: str) -> bool:
        return os.path.splitext(path)[1].lower() in _LATEX_EXTENSIONS

    def open_file(self, filepath: str) -> bool:
        norm = os.path.abspath(filepath)
        if norm in self._tabs:
            self._activate_tab(norm)
            return True
        if not os.path.isfile(norm):
            return False
        try:
            with open(norm, "r", encoding="utf-8", errors="replace") as fh:
                content = fh.read()
        except OSError as exc:
            QMessageBox.warning(self, "Open File", f"Could not open file:\n{exc}")
            return False

        editor = _CodeEditor(self, norm)
        tab = _EditorTab(filepath=norm, editor=editor, dirty=False, loading=True)
        editor.setPlainText(content)
        editor.document().setModified(False)
        tab.loading = False
        editor.textChanged.connect(lambda t=tab: self._on_tab_text_changed(t))

        self._tabs[norm] = tab
        self._tab_order.append(norm)
        self._stack.addWidget(editor)
        self._activate_tab(norm)
        return True

    def _on_tab_text_changed(self, tab: _EditorTab) -> None:
        if tab.loading:
            return
        if not tab.dirty:
            tab.dirty = True
            self._rebuild_tab_bar()
        if self._find_bar.isVisible() and tab.filepath == self._active_path:
            self._refresh_find_matches()
        if self.on_content_modified:
            self.on_content_modified(tab.filepath)

    def _handle_autocomplete_inserted(self) -> None:
        tab = self._active_tab()
        if tab is not None and not tab.dirty:
            tab.dirty = True
            self._rebuild_tab_bar()
        if tab is not None and self.on_content_modified:
            self.on_content_modified(tab.filepath)

    def _active_tab(self) -> Optional[_EditorTab]:
        if self._active_path is None:
            return None
        return self._tabs.get(self._active_path)

    def get_active_file(self) -> Optional[str]:
        return self._active_path

    def get_active_editor(self) -> Optional[_CodeEditor]:
        tab = self._active_tab()
        return tab.editor if tab is not None else None

    def get_open_buffers(self) -> dict[str, str]:
        return {path: tab.editor.toPlainText() for path, tab in self._tabs.items()}

    def has_unsaved_changes(self) -> bool:
        return any(tab.dirty for tab in self._tabs.values())

    def save_current(self) -> bool:
        tab = self._active_tab()
        if tab is None:
            return False
        return self._save_tab(tab)

    def save_all(self) -> list[str]:
        saved: list[str] = []
        for path in list(self._tab_order):
            tab = self._tabs.get(path)
            if tab is not None and tab.dirty and self._save_tab(tab):
                saved.append(path)
        return saved

    def _save_tab(self, tab: _EditorTab) -> bool:
        try:
            with open(tab.filepath, "w", encoding="utf-8") as fh:
                fh.write(tab.editor.toPlainText())
        except OSError as exc:
            QMessageBox.warning(self, "Save Failed", f"Could not save {tab.filepath}:\n{exc}")
            return False
        tab.dirty = False
        tab.editor.document().setModified(False)
        self._rebuild_tab_bar()
        return True

    def close_tab(self, filepath: str, *, confirm: bool = True) -> bool:
        norm = os.path.abspath(filepath)
        tab = self._tabs.get(norm)
        if tab is None:
            return True
        if confirm and tab.dirty:
            name = os.path.basename(norm)
            ans = QMessageBox.question(
                self,
                "Unsaved Changes",
                f"Save changes to '{name}' before closing?",
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )
            if ans == QMessageBox.StandardButton.Cancel:
                return False
            if ans == QMessageBox.StandardButton.Save and not self._save_tab(tab):
                return False

        self.autocomplete.dismiss()
        idx = self._tab_order.index(norm)
        self._tab_order.pop(idx)
        self._tabs.pop(norm)
        self._stack.removeWidget(tab.editor)
        tab.editor.deleteLater()

        if self._active_path != norm:
            self._rebuild_tab_bar()
            return True

        if self._tab_order:
            next_path = self._tab_order[min(idx, len(self._tab_order) - 1)]
            self._activate_tab(next_path)
            return True

        self._active_path = None
        self._stack.setCurrentWidget(self._empty_widget)
        self._rebuild_tab_bar()
        self._update_status_bar()
        if self.on_active_file_changed:
            self.on_active_file_changed(None)
        return True

    def close_all_tabs(self, *, confirm: bool = True) -> bool:
        for path in list(self._tab_order):
            if not self.close_tab(path, confirm=confirm):
                return False
        return True

    def jump_to_line(self, filepath: str, line: int, *, mark_error: bool = False) -> None:
        norm = os.path.abspath(filepath)
        if not self.open_file(norm):
            return
        tab = self._tabs.get(norm)
        if tab is None:
            return
        ed = tab.editor
        line_idx = max(0, min(ed.document().blockCount() - 1, int(line) - 1))
        block = ed.document().findBlockByLineNumber(line_idx)
        cur = QTextCursor(block)
        ed.setTextCursor(cur)
        ed.centerCursor()
        if mark_error:
            ed.error_line = line_idx + 1
            ed.refresh_extra_selections()
            ed.gutter.update()
        ed.setFocus()

    def clear_error_highlights(self) -> None:
        for tab in self._tabs.values():
            if tab.editor.error_line is not None:
                tab.editor.error_line = None
                tab.editor.refresh_extra_selections()
                tab.editor.gutter.update()

    def trigger_forward_sync(self) -> None:
        tab = self._active_tab()
        if tab is None or not self.on_forward_sync:
            return
        cur = tab.editor.textCursor()
        line = cur.blockNumber() + 1
        col = max(1, cur.positionInBlock() + 1)
        self.on_forward_sync(tab.filepath, line, col)

    def toggle_comment(self) -> None:
        tab = self._active_tab()
        if tab is None:
            return
        ed = tab.editor
        cursor = ed.textCursor()
        start_pos = cursor.selectionStart()
        end_pos = cursor.selectionEnd()

        start_block = ed.document().findBlock(start_pos)
        end_block = ed.document().findBlock(end_pos)
        if cursor.hasSelection() and end_pos == end_block.position() and end_block.blockNumber() > start_block.blockNumber():
            end_block = end_block.previous()

        blocks = []
        b = start_block
        while b.isValid():
            blocks.append(b)
            if b == end_block:
                break
            b = b.next()
        if not blocks:
            return

        non_empty = [blk.text() for blk in blocks if blk.text().strip()]
        should_uncomment = bool(non_empty) and all(t.lstrip().startswith("%") for t in non_empty)

        cursor.beginEditBlock()
        for blk in blocks:
            txt = blk.text()
            bc = QTextCursor(blk)
            if should_uncomment:
                m = re.match(r"^([ \t]*)%[ ]?", txt)
                if m:
                    bc.setPosition(blk.position() + len(m.group(1)))
                    bc.setPosition(blk.position() + m.end(), QTextCursor.MoveMode.KeepAnchor)
                    bc.removeSelectedText()
            else:
                bc.setPosition(blk.position())
                bc.insertText("% ")
        cursor.endEditBlock()

    def _indent_selection(self, ed: _CodeEditor, *, outdent: bool) -> None:
        cursor = ed.textCursor()
        start_block = ed.document().findBlock(cursor.selectionStart())
        end_block = ed.document().findBlock(cursor.selectionEnd())
        cursor.beginEditBlock()
        b = start_block
        while b.isValid():
            bc = QTextCursor(b)
            if outdent:
                txt = b.text()
                remove = 2 if txt.startswith("  ") else (1 if txt.startswith((" ", "\t")) else 0)
                if remove:
                    bc.setPosition(b.position())
                    bc.setPosition(b.position() + remove, QTextCursor.MoveMode.KeepAnchor)
                    bc.removeSelectedText()
            else:
                bc.setPosition(b.position())
                bc.insertText("  ")
            if b == end_block:
                break
            b = b.next()
        cursor.endEditBlock()

    def adjust_font_size(self, delta: int) -> None:
        new_size = max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, self.font_size + delta))
        if new_size == self.font_size:
            return
        self.font_size = new_size
        font = make_mono_font(self.font_size)
        for tab in self._tabs.values():
            tab.editor.setFont(font)
            tab.editor._update_gutter_margins(0)
            tab.editor.gutter.update()

    def handle_path_renamed(self, old_path: str, new_path: str) -> None:
        old_abs = os.path.abspath(old_path)
        new_abs = os.path.abspath(new_path)
        updated: dict[str, str] = {}
        for p in list(self._tab_order):
            if p == old_abs:
                updated[p] = new_abs
            elif p.startswith(old_abs + os.sep):
                updated[p] = os.path.join(new_abs, os.path.relpath(p, old_abs))
        for old_k, new_k in updated.items():
            tab = self._tabs.pop(old_k)
            tab.filepath = new_k
            tab.editor.filepath = new_k
            tab.editor.highlighter.set_enabled(self._is_latex_file(new_k))
            self._tabs[new_k] = tab
            idx = self._tab_order.index(old_k)
            self._tab_order[idx] = new_k
            if self._active_path == old_k:
                self._active_path = new_k
        if updated:
            self._rebuild_tab_bar()
            self._update_status_bar()

    def handle_path_deleted(self, deleted_path: str) -> None:
        del_abs = os.path.abspath(deleted_path)
        for p in list(self._tab_order):
            if p == del_abs or p.startswith(del_abs + os.sep):
                self.close_tab(p, confirm=False)

    def show_find_bar(self) -> None:
        self._find_bar.show()
        tab = self._active_tab()
        if tab is not None:
            sel = tab.editor.textCursor().selectedText()
            if sel and "\u2029" not in sel:
                self.find_input.setText(sel)
        self.find_input.setFocus()
        self.find_input.selectAll()
        self._refresh_find_matches()

    def hide_find_bar(self) -> None:
        self._find_bar.hide()
        for tab in self._tabs.values():
            tab.editor.find_ranges = []
            tab.editor.current_find_idx = -1
            tab.editor.refresh_extra_selections()
        tab = self._active_tab()
        if tab is not None:
            tab.editor.setFocus()

    def _toggle_case_sensitive(self) -> None:
        self._case_sensitive = self.case_btn.isChecked()
        self._refresh_find_matches()

    def _refresh_find_matches(self) -> None:
        tab = self._active_tab()
        if tab is None:
            self.match_count_lbl.setText("0 / 0")
            return
        ed = tab.editor
        query = self.find_input.text()
        ranges: list[tuple[int, int]] = []
        if query:
            text = ed.toPlainText()
            flags = 0 if self._case_sensitive else re.IGNORECASE
            for m in re.finditer(re.escape(query), text, flags):
                ranges.append((m.start(), m.end()))
        ed.find_ranges = ranges
        if not ranges:
            ed.current_find_idx = -1
            self.match_count_lbl.setText("0 / 0")
        else:
            if ed.current_find_idx < 0 or ed.current_find_idx >= len(ranges):
                ed.current_find_idx = 0
            self.match_count_lbl.setText(f"{ed.current_find_idx + 1} / {len(ranges)}")
        ed.refresh_extra_selections()

    def _step_find(self, delta: int) -> None:
        tab = self._active_tab()
        if tab is None or not tab.editor.find_ranges:
            self._refresh_find_matches()
            return
        ed = tab.editor
        ed.current_find_idx = (ed.current_find_idx + delta) % len(ed.find_ranges)
        self._scroll_to_current_match(ed)

    def find_next(self) -> None:
        self._step_find(1)

    def find_prev(self) -> None:
        self._step_find(-1)

    def _scroll_to_current_match(self, ed: _CodeEditor) -> None:
        if not (0 <= ed.current_find_idx < len(ed.find_ranges)):
            return
        start, end = ed.find_ranges[ed.current_find_idx]
        cur = ed.textCursor()
        cur.setPosition(start)
        cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        ed.setTextCursor(cur)
        ed.ensureCursorVisible()
        self.match_count_lbl.setText(f"{ed.current_find_idx + 1} / {len(ed.find_ranges)}")
        ed.refresh_extra_selections()

    def replace_current(self) -> None:
        tab = self._active_tab()
        if tab is None or not tab.editor.find_ranges:
            return
        ed = tab.editor
        if not (0 <= ed.current_find_idx < len(ed.find_ranges)):
            return
        start, end = ed.find_ranges[ed.current_find_idx]
        cur = ed.textCursor()
        cur.setPosition(start)
        cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        cur.insertText(self.replace_input.text())
        self._refresh_find_matches()

    def replace_all(self) -> None:
        tab = self._active_tab()
        if tab is None:
            return
        query = self.find_input.text()
        if not query:
            return
        ed = tab.editor
        replacement = self.replace_input.text()
        flags = 0 if self._case_sensitive else re.IGNORECASE
        matches = list(re.finditer(re.escape(query), ed.toPlainText(), flags))
        if not matches:
            return
        cur = ed.textCursor()
        cur.beginEditBlock()
        for m in reversed(matches):
            cur.setPosition(m.start())
            cur.setPosition(m.end(), QTextCursor.MoveMode.KeepAnchor)
            cur.insertText(replacement)
        cur.endEditBlock()
        self._refresh_find_matches()

    def apply_theme(self, mode: Optional[str] = None) -> None:
        p = get_palette(mode)
        fg = p["SIDEBAR_FG"]
        self.find_prev_btn.setIcon(make_icon("chevron_up", fg, 12))
        self.find_next_btn.setIcon(make_icon("chevron_down", fg, 12))
        self.find_close_btn.setIcon(make_icon("close", fg, 12, stroke_width=1.7))
        self.synctex_btn.setIcon(make_icon("synctex", fg, 12))
        self.case_btn.setChecked(self._case_sensitive)
        repolish(self.case_btn)

        for tab in self._tabs.values():
            tab.editor.apply_theme()
        self._rebuild_tab_bar()
        self.autocomplete.apply_theme(mode)

    def _activate_tab(self, path: str) -> None:
        self.autocomplete.dismiss()
        self._active_path = path
        tab = self._tabs[path]
        self._stack.setCurrentWidget(tab.editor)
        self._rebuild_tab_bar()
        self._update_status_bar()
        if self._find_bar.isVisible():
            self._refresh_find_matches()
        if self.on_active_file_changed:
            self.on_active_file_changed(path)

    def _compute_disambiguated_names(self) -> dict[str, str]:
        counts: dict[str, int] = {}
        for p in self._tab_order:
            base = os.path.basename(p)
            counts[base] = counts.get(base, 0) + 1
        out: dict[str, str] = {}
        for p in self._tab_order:
            base = os.path.basename(p)
            if counts[base] > 1:
                parent = os.path.basename(os.path.dirname(p))
                out[p] = f"{parent}/{base}" if parent else base
            else:
                out[p] = base
        return out

    def _rebuild_tab_bar(self) -> None:
        while self._tab_layout.count() > 0:
            item = self._tab_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        names = self._compute_disambiguated_names()
        active_widget: Optional[QWidget] = None
        for p in self._tab_order:
            tab = self._tabs[p]
            pill = _TabItemWidget(
                p,
                names[p],
                active=(p == self._active_path),
                dirty=tab.dirty,
                on_select=self._activate_tab,
                on_close=lambda fp: self.close_tab(fp, confirm=True),
            )
            self._tab_layout.addWidget(pill, 0)
            if p == self._active_path:
                active_widget = pill
        self._tab_layout.addStretch(1)
        if active_widget is not None:
            QTimer.singleShot(0, lambda w=active_widget: self._tab_scroll.ensureWidgetVisible(w, 12, 0))

    def _update_status_bar(self) -> None:
        tab = self._active_tab()
        if tab is None:
            self._pos_lbl.setText("Ln –, Col –")
            self._file_lbl.setText("")
            self.synctex_btn.setEnabled(False)
            return
        cur = tab.editor.textCursor()
        self._pos_lbl.setText(f"Ln {cur.blockNumber() + 1}, Col {cur.positionInBlock() + 1}")
        proj = self._get_project_dir()
        if proj:
            try:
                rel = os.path.relpath(tab.filepath, proj).replace(os.sep, "/")
            except ValueError:
                rel = os.path.basename(tab.filepath)
        else:
            rel = os.path.basename(tab.filepath)
        self._file_lbl.setText(rel)
        self.synctex_btn.setEnabled(self._is_latex_file(tab.filepath))
