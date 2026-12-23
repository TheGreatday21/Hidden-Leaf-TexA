"""Collapsible LaTeX File Outline panel for the left sidebar."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Callable, Optional

from PySide6.QtCore import QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent, QStandardItem, QStandardItemModel, QWheelEvent
from PySide6.QtWidgets import (
    QLabel,
    QPushButton,
    QStackedWidget,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from theme import get_palette, make_icon

_SECTION_LEVELS: dict[str, int] = {
    "part": 0,
    "chapter": 1,
    "section": 2,
    "subsection": 3,
    "subsubsection": 4,
    "paragraph": 5,
    "subparagraph": 6,
}

_RE_COMMENT = re.compile(r"(?<!\\)(?:\\\\)*(%[^\n]*)")
_RE_OUTLINE_CMD = re.compile(
    r"\\(?:(?P<cmd>part|chapter|section|subsection|subsubsection|paragraph|subparagraph)\*?"
    r"|begin\{(?P<env>abstract)\})"
)
_RE_SIMPLE_WRAPPER = re.compile(
    r"\\(?:textbf|textit|emph|texttt|textrm|textsf|textsc|textup|underline|mbox)\{([^{}]*)\}"
)
_RE_TEXORPDF = re.compile(r"\\texorpdfstring\{[^{}]*\}\{([^{}]*)\}")
_RE_LINEBREAK = re.compile(r"\\\\(?:\[[^\]]*\])?|\\newline\b")

_LINE_ROLE = Qt.ItemDataRole.UserRole + 1


@dataclass(frozen=True)
class OutlineEntry:
    """Single heading entry extracted from a LaTeX source buffer."""

    title: str
    level: int
    line: int


def _strip_comments_preserve_newlines(text: str) -> str:
    """Replace % comments with spaces so character offsets and line numbers stay exact."""
    return _RE_COMMENT.sub(lambda m: m.group(0)[: m.start(1) - m.start()] + " " * len(m.group(1)), text)


def _read_balanced(text: str, pos: int, open_ch: str, close_ch: str) -> tuple[Optional[str], int]:
    """Read a balanced delimited group starting at pos, returning (inner_text, end_index)."""
    if pos >= len(text) or text[pos] != open_ch:
        return None, pos
    depth = 0
    i = pos
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            i += 2
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[pos + 1 : i], i + 1
        i += 1
    return None, pos


def _clean_heading_title(raw: str) -> str:
    """Strip common inline TeX formatting so headings read cleanly in the outline."""
    s = _RE_LINEBREAK.sub(" ", raw).replace("~", " ")
    s = _RE_TEXORPDF.sub(r"\1", s)
    for _ in range(3):
        updated = _RE_SIMPLE_WRAPPER.sub(r"\1", s)
        if updated == s:
            break
        s = updated
    s = s.replace("\\LaTeX{}", "LaTeX").replace("\\LaTeX", "LaTeX").replace("\\TeX{}", "TeX")
    s = s.replace("\\&", "&").replace("\\%", "%").replace("\\_", "_")
    return " ".join(s.split())


def parse_latex_outline(text: str) -> list[OutlineEntry]:
    """Extract section headings and abstract blocks from a LaTeX buffer."""
    if not text:
        return []
    cleaned = _strip_comments_preserve_newlines(text)
    raw_entries: list[tuple[str, Optional[int], int]] = []

    for match in _RE_OUTLINE_CMD.finditer(cleaned):
        # Ignore escaped backslashes like \\section.
        backslashes = 0
        k = match.start() - 1
        while k >= 0 and cleaned[k] == "\\":
            backslashes += 1
            k -= 1
        if backslashes % 2 == 1:
            continue

        line_no = cleaned.count("\n", 0, match.start()) + 1
        if match.group("env") == "abstract":
            raw_entries.append(("Abstract", None, line_no))
            continue

        cmd = match.group("cmd")
        level = _SECTION_LEVELS[cmd]
        pos = match.end()
        while pos < len(cleaned) and cleaned[pos].isspace():
            pos += 1

        # Skip optional short title [..].
        if pos < len(cleaned) and cleaned[pos] == "[":
            _opt, next_pos = _read_balanced(cleaned, pos, "[", "]")
            if _opt is None:
                continue
            pos = next_pos
            while pos < len(cleaned) and cleaned[pos].isspace():
                pos += 1

        title_raw, _end = _read_balanced(cleaned, pos, "{", "}")
        if title_raw is None:
            continue
        title = _clean_heading_title(title_raw)
        if title:
            raw_entries.append((title, level, line_no))

    has_chapter = any(lvl == 1 for _, lvl, _ in raw_entries)
    abstract_level = 1 if has_chapter else 2
    return [
        OutlineEntry(title=title, level=(abstract_level if lvl is None else lvl), line=line_no)
        for title, lvl, line_no in raw_entries
    ]


class _ContainedOutlineTree(QTreeView):
    """QTreeView that keeps wheel scrolling contained and activates items on Return."""

    def __init__(self, on_activate: Callable[[QModelIndex], None], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._on_activate = on_activate

    def wheelEvent(self, event: QWheelEvent) -> None:
        super().wheelEvent(event)
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            idx = self.currentIndex()
            if idx.isValid():
                self._on_activate(idx)
                event.accept()
                return
        super().keyPressEvent(event)


class FileOutlinePane(QWidget):
    """Collapsible Overleaf-style File outline widget for the active LaTeX document."""

    collapsedChanged = Signal(bool)

    HEADER_HEIGHT = 32

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        on_jump_to_line: Callable[[int], None],
    ) -> None:
        super().__init__(parent)
        self.setObjectName("outlinePane")
        self.setMinimumHeight(self.HEADER_HEIGHT)

        self.on_jump_to_line = on_jump_to_line
        self._collapsed = False
        self._entries: list[OutlineEntry] = []

        self._build_ui()
        self.apply_theme()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.header_btn = QPushButton("File outline", self)
        self.header_btn.setObjectName("outlineHeaderBtn")
        self.header_btn.setFixedHeight(self.HEADER_HEIGHT)
        self.header_btn.setIconSize(QSize(13, 13))
        self.header_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_btn.setToolTip("Show or hide file outline (⌘⇧O)")
        self.header_btn.clicked.connect(self.toggle_collapsed)
        layout.addWidget(self.header_btn, 0)

        self._body = QStackedWidget(self)

        self._empty_label = QLabel("No headings in this file", self._body)
        self._empty_label.setObjectName("outlineEmptyLabel")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._body.addWidget(self._empty_label)

        self.model = QStandardItemModel(self)
        self.tree = _ContainedOutlineTree(self._activate_index, self._body)
        self.tree.setObjectName("outlineTreeView")
        self.tree.setModel(self.model)
        self.tree.setHeaderHidden(True)
        self.tree.setEditTriggers(QTreeView.EditTrigger.NoEditTriggers)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(14)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.clicked.connect(self._activate_index)
        self._body.addWidget(self.tree)

        self._body.setCurrentWidget(self._empty_label)
        layout.addWidget(self._body, 1)

    @property
    def is_collapsed(self) -> bool:
        return self._collapsed

    @property
    def entries(self) -> list[OutlineEntry]:
        return list(self._entries)

    def toggle_collapsed(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool) -> None:
        if self._collapsed == collapsed:
            return
        self._collapsed = collapsed
        self._body.setVisible(not collapsed)
        self.setMaximumHeight(self.HEADER_HEIGHT if collapsed else 16777215)
        self._update_header_icon()
        self.collapsedChanged.emit(collapsed)

    def set_source(self, text: Optional[str], *, is_latex: bool = True) -> None:
        """Repopulate the outline tree from the active editor buffer."""
        entries = parse_latex_outline(text or "") if (text and is_latex) else []
        if entries == self._entries and (bool(entries) == (self._body.currentWidget() is self.tree)):
            return
        self._entries = entries
        self.model.clear()

        if not entries:
            self._empty_label.setText("No headings in this file" if is_latex else "Outline unavailable")
            self._body.setCurrentWidget(self._empty_label)
            return

        root = self.model.invisibleRootItem()
        stack: list[tuple[int, QStandardItem]] = []
        for entry in entries:
            item = QStandardItem(entry.title)
            item.setData(entry.line, _LINE_ROLE)
            item.setToolTip(f"{entry.title} (Line {entry.line})")
            while stack and stack[-1][0] >= entry.level:
                stack.pop()
            parent = stack[-1][1] if stack else root
            parent.appendRow(item)
            stack.append((entry.level, item))

        has_nested = any(root.child(i).hasChildren() for i in range(root.rowCount()))
        self.tree.setRootIsDecorated(has_nested)
        self.tree.expandAll()
        self._body.setCurrentWidget(self.tree)

    def clear(self) -> None:
        self.set_source(None, is_latex=True)

    def apply_theme(self, mode: Optional[str] = None) -> None:
        self._update_header_icon(mode)

    def _update_header_icon(self, mode: Optional[str] = None) -> None:
        p = get_palette(mode)
        icon_name = "chevron_right" if self._collapsed else "chevron_down"
        self.header_btn.setIcon(make_icon(icon_name, p["SIDEBAR_FG"], 13))

    def _activate_index(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        line = index.data(_LINE_ROLE)
        if isinstance(line, int) and line >= 1:
            self.on_jump_to_line(line)
