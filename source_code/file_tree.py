"""Left-pane recursive project file tree with starter .tex template option for PySide6."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Callable, Optional

from PySide6.QtCore import QModelIndex, QPoint, QSize, Qt
from PySide6.QtGui import QAction, QKeyEvent, QStandardItem, QStandardItemModel, QWheelEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from theme import get_palette, make_icon, repolish

ALWAYS_HIDDEN_NAMES: frozenset[str] = frozenset(
    {
        ".DS_Store",
        "__MACOSX",
        "__pycache__",
        ".git",
        ".svn",
        ".hg",
        ".venv",
        ".texbin_shims",
        ".mypy_cache",
        ".pytest_cache",
    }
)

AUX_COMPOUND_SUFFIXES: tuple[str, ...] = (
    ".synctex.gz",
    ".synctex(busy)",
    ".run.xml",
    ".fdb_latexmk",
)

AUX_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".aux",
        ".log",
        ".fdb_latexmk",
        ".fls",
        ".synctex",
        ".out",
        ".toc",
        ".lof",
        ".lot",
        ".bbl",
        ".blg",
        ".nav",
        ".snm",
        ".vrb",
        ".bcf",
        ".xdv",
        ".idx",
        ".ilg",
        ".ind",
        ".glo",
        ".gls",
        ".glg",
        ".acn",
        ".acr",
        ".alg",
        ".dvi",
    }
)

PREVIEW_ASSET_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".pdf"}
)

ARTICLE_PREAMBLE_TEMPLATE = (
    "\\documentclass[11pt]{article}\n"
    "\\usepackage[utf8]{inputenc}\n"
    "\\usepackage{graphicx}\n"
    "\\usepackage{amsmath, amssymb}\n"
    "\\usepackage{booktabs}\n"
    "\n"
    "\\title{Untitled Document}\n"
    "\\author{}\n"
    "\\date{\\today}\n"
    "\n"
    "\\begin{document}\n"
    "\\maketitle\n"
    "\n"
    "\\section{Introduction}\n"
    "\n"
    "\n"
    "\\end{document}\n"
)

_PATH_ROLE = Qt.ItemDataRole.UserRole + 1
_IS_DIR_ROLE = Qt.ItemDataRole.UserRole + 2


def is_aux_file(filename: str) -> bool:
    low = filename.lower()
    if any(low.endswith(sfx) for sfx in AUX_COMPOUND_SUFFIXES):
        return True
    return os.path.splitext(low)[1] in AUX_EXTENSIONS


def is_preview_asset(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in PREVIEW_ASSET_EXTENSIONS


def _file_icon_key(filename: str, is_dir: bool) -> tuple[str, str]:
    """Map entry type to unified SVG icon name and semantic accent key."""
    if is_dir:
        return ("folder", "SIDEBAR_FG")
    ext = os.path.splitext(filename)[1].lower()
    if ext in (".tex", ".ltx", ".tikz"):
        return ("file_tex", "LINK_FG")
    if ext in (".bib", ".bst"):
        return ("file_bib", "ACCENT_GREEN")
    if ext in (".sty", ".cls", ".def", ".cfg", ".clo"):
        return ("file_style", "SIDEBAR_MUTED")
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".eps"):
        return ("file_img", "STATUS_AMBER")
    if ext == ".pdf":
        return ("file_pdf", "STATUS_RED")
    return ("file_misc", "SIDEBAR_MUTED")


class NewFileDialog(QDialog):
    """Modal dialog for creating a new file with Blank vs Article preamble template."""

    def __init__(self, parent: Optional[QWidget] = None, default_name: str = "untitled.tex") -> None:
        super().__init__(parent)
        self.setWindowTitle("New File")
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        layout.addWidget(QLabel("File name (e.g. chapter2.tex, refs.bib):"))
        self.name_edit = QLineEdit(default_name)
        self.name_edit.selectAll()
        layout.addWidget(self.name_edit)

        self._template_box = QWidget(self)
        tpl_layout = QVBoxLayout(self._template_box)
        tpl_layout.setContentsMargins(0, 4, 0, 0)
        tpl_layout.setSpacing(6)
        tpl_layout.addWidget(QLabel("Starter template (.tex):"))

        self.blank_radio = QRadioButton("Blank file")
        self.article_radio = QRadioButton("Article preamble (graphicx, amsmath, booktabs)")
        self.blank_radio.setChecked(True)

        self._group = QButtonGroup(self)
        self._group.addButton(self.blank_radio)
        self._group.addButton(self.article_radio)
        tpl_layout.addWidget(self.blank_radio)
        tpl_layout.addWidget(self.article_radio)
        layout.addWidget(self._template_box)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("Create")
            ok_btn.setProperty("default", "true")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.name_edit.textChanged.connect(self._update_template_visibility)
        self._update_template_visibility(default_name)
        self.name_edit.setFocus()

    def _update_template_visibility(self, text: str) -> None:
        ext = os.path.splitext(text.strip())[1].lower()
        is_tex = ext in (".tex", ".ltx", "")
        self._template_box.setEnabled(is_tex)

    def selected_filename(self) -> str:
        return self.name_edit.text().strip()

    def selected_template(self) -> str:
        if self._template_box.isEnabled() and self.article_radio.isChecked():
            return "article"
        return "blank"


class _ContainedTreeView(QTreeView):
    """QTreeView with boundary-contained wheel scrolling and keyboard file actions."""

    def __init__(
        self,
        owner: FileTreePane,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._owner = owner

    def wheelEvent(self, event: QWheelEvent) -> None:
        super().wheelEvent(event)
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._owner._activate_selected_item()
            event.accept()
            return
        if key == Qt.Key.Key_F2:
            self._owner.prompt_rename()
            event.accept()
            return
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._owner.prompt_delete()
            event.accept()
            return
        super().keyPressEvent(event)


class FileTreePane(QWidget):
    """Recursive project file explorer with aux toggle, context menu, and starter templates."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        on_open_text_file: Callable[[str], None],
        on_preview_asset: Callable[[str], None],
        on_tree_mutated: Optional[Callable[[str, Optional[str], Optional[str]], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("fileTreePane")
        self.setMinimumWidth(180)

        self.on_open_text_file = on_open_text_file
        self.on_preview_asset = on_preview_asset
        self.on_tree_mutated = on_tree_mutated

        self.project_dir: Optional[str] = None
        self.show_aux_files = False
        self._path_to_item: dict[str, QStandardItem] = {}
        self._header_compact = False

        self._build_ui()
        self.apply_theme()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self._header = QWidget(self)
        self._header.setObjectName("paneHeader")
        hlayout = QHBoxLayout(self._header)
        hlayout.setContentsMargins(8, 0, 6, 0)
        hlayout.setSpacing(4)

        self._title_lbl = QLabel("FILES", self._header)
        self._title_lbl.setObjectName("paneTitle")
        hlayout.addWidget(self._title_lbl, 0)
        hlayout.addStretch(1)

        self.new_file_btn = self._make_header_btn("File", "New file (Blank or Article preamble)", lambda: self.prompt_new_file())
        hlayout.addWidget(self.new_file_btn, 0)

        self.new_folder_btn = self._make_header_btn("Folder", "New folder", lambda: self.prompt_new_folder())
        hlayout.addWidget(self.new_folder_btn, 0)

        self.aux_btn = self._make_header_btn(
            "Aux",
            "Show or hide LaTeX auxiliary files (.aux, .log, .fls, …)",
            self.toggle_aux_files,
            checkable=True,
        )
        hlayout.addWidget(self.aux_btn, 0)

        self.refresh_btn = self._make_header_btn(
            "",
            "Refresh project file tree",
            self.refresh,
            icon_only=True,
        )
        hlayout.addWidget(self.refresh_btn, 0)

        root_layout.addWidget(self._header, 0)

        self.model = QStandardItemModel(self)
        self.tree = _ContainedTreeView(self, self)
        self.tree.setObjectName("fileTreeView")
        self.tree.setModel(self.model)
        self.tree.setHeaderHidden(True)
        self.tree.setEditTriggers(QTreeView.EditTrigger.NoEditTriggers)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(QSize(15, 15))
        self.tree.setIndentation(16)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.tree.clicked.connect(self._on_item_clicked)
        self.tree.doubleClicked.connect(self._on_item_double_clicked)
        root_layout.addWidget(self.tree, 1)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        compact = self.width() < 265
        if compact != self._header_compact:
            self._header_compact = compact
            self._update_header_buttons()

    def _update_header_buttons(self, mode: Optional[str] = None) -> None:
        p = get_palette(mode)
        fg = p["SIDEBAR_FG"]
        icon_only_val = "true" if self._header_compact else "false"
        for btn, label in (
            (self.new_file_btn, "File"),
            (self.new_folder_btn, "Folder"),
            (self.aux_btn, "Aux"),
        ):
            btn.setText("" if self._header_compact else label)
            btn.setProperty("iconOnly", icon_only_val)
        self._title_lbl.setVisible(not self._header_compact or self.width() >= 215)

        self.new_file_btn.setIcon(make_icon("plus_file", fg, 14))
        self.new_folder_btn.setIcon(make_icon("plus_folder", fg, 14))
        aux_icon_color = p["BTN_ACTIVE_FG"] if self.show_aux_files else fg
        self.aux_btn.setIcon(make_icon("eye" if self.show_aux_files else "eye_off", aux_icon_color, 14))
        self.refresh_btn.setIcon(make_icon("refresh", fg, 14))

        for btn in (self.new_file_btn, self.new_folder_btn, self.aux_btn, self.refresh_btn):
            repolish(btn)

    def _make_header_btn(
        self,
        text: str,
        tooltip: str,
        slot: Callable[[], object],
        *,
        checkable: bool = False,
        icon_only: bool = False,
    ) -> QPushButton:
        btn = QPushButton(text, self._header)
        btn.setObjectName("paneBtn")
        if icon_only:
            btn.setProperty("iconOnly", "true")
        if checkable:
            btn.setCheckable(True)
        btn.setToolTip(tooltip)
        btn.setIconSize(QSize(13, 13))
        btn.clicked.connect(slot)
        return btn

    def apply_theme(self, mode: Optional[str] = None) -> None:
        self._update_header_buttons(mode)
        self.refresh()

    def set_project(self, project_dir: str) -> None:
        self.project_dir = os.path.abspath(project_dir)
        self.refresh()

    def refresh(self) -> None:
        expanded_paths = self._collect_expanded_paths()
        selected_path = self.get_selected_path()

        self.model.clear()
        self._path_to_item.clear()
        if not self.project_dir or not os.path.isdir(self.project_dir):
            return

        p = get_palette()
        self._populate_dir(self.model.invisibleRootItem(), self.project_dir, p)

        for path in expanded_paths:
            item = self._path_to_item.get(path)
            if item is not None:
                self.tree.expand(item.index())

        if selected_path:
            self.select_file(selected_path)

    def _collect_expanded_paths(self) -> set[str]:
        expanded: set[str] = set()
        for path, item in self._path_to_item.items():
            if self.tree.isExpanded(item.index()):
                expanded.add(path)
        return expanded

    def _populate_dir(
        self,
        parent_item: QStandardItem,
        directory: str,
        palette: dict[str, str],
        *,
        counter: Optional[list[int]] = None,
    ) -> None:
        if counter is None:
            counter = [0]
        if counter[0] > 5000:
            return
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return

        folders = sorted((e for e in entries if e.is_dir(follow_symlinks=False)), key=lambda e: e.name.lower())
        files = sorted((e for e in entries if e.is_file(follow_symlinks=False)), key=lambda e: e.name.lower())

        for entry in folders:
            if entry.name in ALWAYS_HIDDEN_NAMES or entry.name.startswith("."):
                continue
            counter[0] += 1
            if counter[0] > 5000:
                return
            abs_p = os.path.abspath(entry.path)
            item = QStandardItem(entry.name)
            item.setData(abs_p, _PATH_ROLE)
            item.setData(True, _IS_DIR_ROLE)
            item.setIcon(make_icon("folder", palette["SIDEBAR_FG"], 15))
            item.setToolTip(abs_p)
            font = item.font()
            font.setBold(True)
            item.setFont(font)
            parent_item.appendRow(item)
            self._path_to_item[abs_p] = item
            self._populate_dir(item, abs_p, palette, counter=counter)

        for entry in files:
            if entry.name in ALWAYS_HIDDEN_NAMES or entry.name.startswith("."):
                continue
            if not self.show_aux_files and is_aux_file(entry.name):
                continue
            counter[0] += 1
            if counter[0] > 5000:
                return
            abs_p = os.path.abspath(entry.path)
            icon_name, color_key = _file_icon_key(entry.name, False)
            item = QStandardItem(entry.name)
            item.setData(abs_p, _PATH_ROLE)
            item.setData(False, _IS_DIR_ROLE)
            item.setIcon(make_icon(icon_name, palette[color_key], 15))
            item.setToolTip(abs_p)
            parent_item.appendRow(item)
            self._path_to_item[abs_p] = item

    def select_file(self, abs_path: Optional[str]) -> None:
        if not abs_path:
            return
        norm = os.path.abspath(abs_path)
        item = self._path_to_item.get(norm)
        if item is None:
            return
        parent = item.parent()
        while parent is not None:
            self.tree.expand(parent.index())
            parent = parent.parent()
        self.tree.setCurrentIndex(item.index())
        self.tree.scrollTo(item.index())

    def get_selected_path(self) -> Optional[str]:
        idx = self.tree.currentIndex()
        if not idx.isValid():
            return None
        return idx.data(_PATH_ROLE)

    def _target_directory(self, explicit_dir: Optional[str] = None) -> Optional[str]:
        if explicit_dir and os.path.isdir(explicit_dir):
            return os.path.abspath(explicit_dir)
        sel = self.get_selected_path()
        if sel:
            if os.path.isdir(sel):
                return sel
            return os.path.dirname(sel)
        return self.project_dir

    def toggle_aux_files(self) -> None:
        self.show_aux_files = not self.show_aux_files
        self.aux_btn.setChecked(self.show_aux_files)
        self._update_header_buttons()
        self.refresh()

    def create_new_file(
        self,
        target_dir: str,
        filename: str,
        template: str = "blank",
    ) -> Optional[str]:
        """Create a new file on disk (optionally pre-filled with the Article preamble)."""
        cleaned = filename.strip()
        if not cleaned or "/" in cleaned or "\\" in cleaned:
            raise ValueError("Please enter a valid single filename without path separators.")
        abs_dir = os.path.abspath(target_dir)
        dest = os.path.join(abs_dir, cleaned)
        if os.path.exists(dest):
            raise FileExistsError(f"'{cleaned}' already exists.")
        ext = os.path.splitext(cleaned)[1].lower()
        content = ARTICLE_PREAMBLE_TEMPLATE if (template == "article" and ext in (".tex", ".ltx")) else ""
        os.makedirs(abs_dir, exist_ok=True)
        with open(dest, "w", encoding="utf-8") as fh:
            fh.write(content)
        self.refresh()
        self.select_file(dest)
        if self.on_tree_mutated:
            self.on_tree_mutated("create", None, dest)
        self.on_open_text_file(dest)
        return dest

    def prompt_new_file(
        self,
        target_dir: Optional[str] = None,
        *,
        filename: Optional[str] = None,
        template: Optional[str] = None,
    ) -> Optional[str]:
        dest_dir = self._target_directory(target_dir)
        if not dest_dir:
            return None
        if filename is None:
            dlg = NewFileDialog(self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return None
            filename = dlg.selected_filename()
            template = dlg.selected_template()
        if not filename:
            return None
        try:
            return self.create_new_file(dest_dir, filename, template=template or "blank")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "New File", str(exc))
            return None

    def prompt_new_folder(self, target_dir: Optional[str] = None) -> Optional[str]:
        dest_dir = self._target_directory(target_dir)
        if not dest_dir:
            return None
        name, ok = QInputDialog.getText(self, "New Folder", "Folder name:")
        if not ok or not name.strip():
            return None
        cleaned = name.strip()
        if "/" in cleaned or "\\" in cleaned:
            QMessageBox.warning(self, "New Folder", "Folder name must not contain path separators.")
            return None
        full = os.path.join(dest_dir, cleaned)
        if os.path.exists(full):
            QMessageBox.warning(self, "New Folder", f"'{cleaned}' already exists.")
            return None
        try:
            os.makedirs(full, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "New Folder", str(exc))
            return None
        self.refresh()
        self.select_file(full)
        if self.on_tree_mutated:
            self.on_tree_mutated("create", None, full)
        return full

    def prompt_import_images(self, target_dir: Optional[str] = None) -> None:
        dest_dir = self._target_directory(target_dir)
        if not dest_dir:
            return
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Import Images or Assets",
            dest_dir,
            "Images & PDF (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.pdf *.svg *.eps);;All Files (*)",
        )
        if not files:
            return
        last_dest: Optional[str] = None
        for src in files:
            target = os.path.join(dest_dir, os.path.basename(src))
            if os.path.abspath(src) == os.path.abspath(target):
                continue
            try:
                shutil.copy2(src, target)
                last_dest = target
                if self.on_tree_mutated:
                    self.on_tree_mutated("create", None, target)
            except OSError as exc:
                QMessageBox.warning(self, "Import Failed", f"{os.path.basename(src)}: {exc}")
        self.refresh()
        if last_dest:
            self.select_file(last_dest)

    def prompt_rename(self, target_path: Optional[str] = None) -> None:
        path = target_path or self.get_selected_path()
        if not path or not os.path.exists(path):
            return
        old_name = os.path.basename(path)
        new_name, ok = QInputDialog.getText(self, "Rename", "New name:", text=old_name)
        if not ok or not new_name.strip() or new_name.strip() == old_name:
            return
        cleaned = new_name.strip()
        if "/" in cleaned or "\\" in cleaned:
            QMessageBox.warning(self, "Rename", "Name must not contain path separators.")
            return
        new_path = os.path.join(os.path.dirname(path), cleaned)
        if os.path.exists(new_path):
            QMessageBox.warning(self, "Rename", f"'{cleaned}' already exists.")
            return
        try:
            os.rename(path, new_path)
        except OSError as exc:
            QMessageBox.warning(self, "Rename Failed", str(exc))
            return
        self.refresh()
        self.select_file(new_path)
        if self.on_tree_mutated:
            self.on_tree_mutated("rename", path, new_path)

    def prompt_delete(self, target_path: Optional[str] = None) -> None:
        path = target_path or self.get_selected_path()
        if not path or not os.path.exists(path):
            return
        name = os.path.basename(path)
        is_dir = os.path.isdir(path)
        kind = "folder and all of its contents" if is_dir else "file"
        reply = QMessageBox.question(
            self,
            "Delete",
            f"Permanently delete the {kind} '{name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            if is_dir:
                shutil.rmtree(path)
            else:
                os.remove(path)
        except OSError as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))
            return
        self.refresh()
        if self.on_tree_mutated:
            self.on_tree_mutated("delete", path, None)

    def _reveal_in_finder(self, path: Optional[str]) -> None:
        target = path or self.project_dir
        if not target or not os.path.exists(target):
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", target])

    def _on_item_clicked(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        path = index.data(_PATH_ROLE)
        is_dir = bool(index.data(_IS_DIR_ROLE))
        if is_dir or not path:
            return
        if is_preview_asset(path):
            self.on_preview_asset(path)
        else:
            self.on_open_text_file(path)

    def _on_item_double_clicked(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        is_dir = bool(index.data(_IS_DIR_ROLE))
        if is_dir:
            if self.tree.isExpanded(index):
                self.tree.collapse(index)
            else:
                self.tree.expand(index)
            return
        self._on_item_clicked(index)

    def _activate_selected_item(self) -> None:
        self._on_item_double_clicked(self.tree.currentIndex())

    def _show_context_menu(self, pos: QPoint) -> None:
        if not self.project_dir:
            return
        idx = self.tree.indexAt(pos)
        clicked_path = idx.data(_PATH_ROLE) if idx.isValid() else None
        if clicked_path:
            target_dir = (
                os.path.abspath(clicked_path)
                if os.path.isdir(clicked_path)
                else os.path.dirname(clicked_path)
            )
        else:
            target_dir = self._target_directory()

        menu = QMenu(self)
        act_new_file = QAction("New File…", menu)
        act_new_file.triggered.connect(lambda: self.prompt_new_file(target_dir=target_dir))
        menu.addAction(act_new_file)

        act_new_folder = QAction("New Folder…", menu)
        act_new_folder.triggered.connect(lambda: self.prompt_new_folder(target_dir=target_dir))
        menu.addAction(act_new_folder)

        act_import = QAction("Import Images / Assets…", menu)
        act_import.triggered.connect(lambda: self.prompt_import_images(target_dir=target_dir))
        menu.addAction(act_import)

        if clicked_path:
            menu.addSeparator()
            act_rename = QAction("Rename…", menu)
            act_rename.triggered.connect(lambda: self.prompt_rename(target_path=clicked_path))
            menu.addAction(act_rename)

            act_delete = QAction("Delete", menu)
            act_delete.triggered.connect(lambda: self.prompt_delete(target_path=clicked_path))
            menu.addAction(act_delete)

            menu.addSeparator()
            act_reveal = QAction("Reveal in Finder", menu)
            act_reveal.triggered.connect(lambda: self._reveal_in_finder(clicked_path))
            menu.addAction(act_reveal)

        menu.exec(self.tree.viewport().mapToGlobal(pos))
