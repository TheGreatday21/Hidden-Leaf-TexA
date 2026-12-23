"""Standalone macOS desktop PySide6 application shell for TẽxA."""

from __future__ import annotations

import os
import site
import sys

_APP_DIR = os.path.dirname(os.path.abspath(__file__))
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

_VENV_SITE = os.path.join(
    _APP_DIR,
    ".venv",
    "lib",
    f"python{sys.version_info.major}.{sys.version_info.minor}",
    "site-packages",
)
if os.path.isdir(_VENV_SITE) and _VENV_SITE not in sys.path:
    site.addsitedir(_VENV_SITE)

import argparse
import json
import platform
import time
from typing import Any, Optional
import zipfile

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from compiler import (
    COMPILERS,
    CompileResult,
    LatexCompiler,
    detect_main_tex,
    ensure_sample_project,
    ensure_texbin_on_path,
    export_compiled_pdf,
    export_project_zip,
    import_project_zip,
)
from editor import TabbedEditorPane
from file_tree import FileTreePane
from outline import FileOutlinePane
from pdf_viewer import PDFViewerPane
from synctex import synctex_forward, synctex_inverse
from theme import get_palette, make_icon, repolish, set_theme_mode

_DEFAULT_STATE_FILE = os.path.expanduser("~/.texa_state.json")
_SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def _truncate_middle(text: str, max_len: int = 20) -> str:
    if len(text) <= max_len:
        return text
    keep = max(4, (max_len - 1) // 2)
    return f"{text[:keep]}…{text[-keep:]}"


class _CompilerBridge(QObject):
    """Thread-safe Qt signal bridge for async compiler callbacks."""

    compileFinished = Signal(int, object)
    cleanFinished = Signal(int, bool, str)


class TexAApp(QMainWindow):
    """Three-pane offline LaTeX IDE powered by MacTeX 2025, PySide6, and QPdfView."""

    AUTO_COMPILE_DELAY_MS = 1500
    LEFT_INIT_W = 230
    CENTER_INIT_W = 580
    RIGHT_INIT_W = 590
    DEFAULT_OUTLINE_HEIGHT = 136
    SINGLE_ROW_BREAKPOINT = 1220

    def __init__(
        self,
        *,
        project_dir: Optional[str] = None,
        auto_compile_on_start: bool = True,
        state_path: Optional[str] = None,
        persist_state: bool = True,
    ) -> None:
        super().__init__()
        ensure_texbin_on_path()

        self._closing = False
        self._syncing_selection = False
        self._persist_state = persist_state
        self._state_path = state_path or os.environ.get(
            "TEXA_STATE_PATH", _DEFAULT_STATE_FILE
        )
        self._state_data = self._read_state()

        self.project_dir: Optional[str] = None
        self.last_pdf_path: Optional[str] = None
        self.last_compile_result: Optional[CompileResult] = None
        self._project_generation = 0
        self._status_mode = "idle"
        self._spinner_index = 0
        self._toolbar_single_row: Optional[bool] = None
        self._sashes_initialized = False

        self.compiler = LatexCompiler()
        self._bridge = _CompilerBridge(self)
        self._bridge.compileFinished.connect(self._handle_compile_complete)
        self._bridge.cleanFinished.connect(self._handle_clean_aux_complete)

        self._auto_compile_timer = QTimer(self)
        self._auto_compile_timer.setSingleShot(True)
        self._auto_compile_timer.timeout.connect(self._trigger_auto_compile)

        self._outline_timer = QTimer(self)
        self._outline_timer.setSingleShot(True)
        self._outline_timer.setInterval(250)
        self._outline_timer.timeout.connect(self._refresh_file_outline)
        self._saved_outline_height = self.DEFAULT_OUTLINE_HEIGHT

        self._spinner_timer = QTimer(self)
        self._spinner_timer.setInterval(95)
        self._spinner_timer.timeout.connect(self._tick_spinner)

        self._theme_mode = set_theme_mode(str(self._state_data.get("theme", "light")))

        saved_compiler = self._state_data.get("compiler", COMPILERS[0])
        if saved_compiler not in COMPILERS:
            saved_compiler = COMPILERS[0]
        self._initial_compiler = saved_compiler
        self._initial_auto_compile = bool(self._state_data.get("auto_compile", False))

        self.setWindowTitle("TẽxA")
        self.resize(1400, 860)
        self.setMinimumSize(880, 560)

        self._build_ui()
        self._build_menubar()
        self.apply_theme(self._theme_mode, persist=False)

        initial_project = self._resolve_startup_project(project_dir)
        if initial_project:
            self.open_project(initial_project, compile_now=auto_compile_on_start)

    def _read_state(self) -> dict[str, Any]:
        if not self._persist_state or not os.path.isfile(self._state_path):
            return {}
        try:
            with open(self._state_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            return loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_state(self) -> None:
        if not self._persist_state:
            return
        main_map = self._state_data.get("main_files")
        if not isinstance(main_map, dict):
            main_map = {}
        cur_main = self.main_file_combo.currentText()
        if self.project_dir and cur_main:
            main_map[self.project_dir] = cur_main

        payload = {
            "last_project_dir": self.project_dir,
            "compiler": self.compiler_combo.currentText(),
            "auto_compile": self.auto_compile_check.isChecked(),
            "theme": self._theme_mode,
            "main_files": main_map,
        }
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self._state_path)), exist_ok=True)
            with open(self._state_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
            self._state_data = payload
        except OSError:
            pass

    def _resolve_startup_project(self, explicit_dir: Optional[str]) -> str:
        if explicit_dir:
            expanded = os.path.abspath(os.path.expanduser(explicit_dir))
            if os.path.isdir(expanded):
                return expanded
        saved = self._state_data.get("last_project_dir")
        if isinstance(saved, str) and os.path.isdir(saved):
            return saved
        return ensure_sample_project()

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Top Dark-Slate toolbar (44px single-row at >= 1220px, responsive 2 rows when narrower).
        self.toolbar = QWidget(central)
        self.toolbar.setObjectName("topToolbar")
        self._toolbar_grid = QGridLayout(self.toolbar)
        self._toolbar_grid.setContentsMargins(10, 7, 10, 7)
        self._toolbar_grid.setHorizontalSpacing(6)
        self._toolbar_grid.setVerticalSpacing(6)

        self._left_group = QWidget(self.toolbar)
        lg = QHBoxLayout(self._left_group)
        lg.setContentsMargins(0, 0, 0, 0)
        lg.setSpacing(6)

        self.brand_icon_lbl = QLabel(self._left_group)
        brand_wrap = QWidget(self._left_group)
        brand_wrap.setObjectName("brandPillWrap")
        bw_l = QHBoxLayout(brand_wrap)
        bw_l.setContentsMargins(7, 0, 9, 0)
        bw_l.setSpacing(5)
        bw_l.addWidget(self.brand_icon_lbl, 0)
        brand_text = QLabel("TẽxA", brand_wrap)
        brand_text.setStyleSheet("color: #F8FAFC; font-weight: 600; font-size: 12px; background: transparent;")
        bw_l.addWidget(brand_text, 0)
        brand_wrap.setFixedHeight(28)
        self._brand_wrap = brand_wrap
        lg.addWidget(brand_wrap, 0)

        self.project_badge = QLabel("No project", self._left_group)
        self.project_badge.setObjectName("projectBadge")
        lg.addWidget(self.project_badge, 0)

        self.import_zip_btn = QPushButton("Import .zip", self._left_group)
        self.import_zip_btn.setObjectName("toolbarBtn")
        self.import_zip_btn.setIconSize(QSize(13, 13))
        self.import_zip_btn.setToolTip("Import an Overleaf .zip project (⌘⇧I)")
        self.import_zip_btn.clicked.connect(self.import_zip_dialog)
        lg.addWidget(self.import_zip_btn, 0)

        self.open_folder_btn = QPushButton("Open Folder", self._left_group)
        self.open_folder_btn.setObjectName("toolbarBtn")
        self.open_folder_btn.setIconSize(QSize(13, 13))
        self.open_folder_btn.setToolTip("Open an existing local LaTeX folder (⌘O)")
        self.open_folder_btn.clicked.connect(self.open_folder_dialog)
        lg.addWidget(self.open_folder_btn, 0)

        self._center_group = QWidget(self.toolbar)
        cg = QHBoxLayout(self._center_group)
        cg.setContentsMargins(0, 0, 0, 0)
        cg.setSpacing(6)

        self.main_file_combo = QComboBox(self._center_group)
        self.main_file_combo.setObjectName("toolbarCombo")
        self.main_file_combo.setMinimumWidth(118)
        self.main_file_combo.setToolTip("Root compilation .tex file")
        self.main_file_combo.currentTextChanged.connect(self._on_main_file_changed)
        cg.addWidget(self.main_file_combo, 0)

        self.compiler_combo = QComboBox(self._center_group)
        self.compiler_combo.setObjectName("toolbarCombo")
        self.compiler_combo.addItems(list(COMPILERS))
        self.compiler_combo.setCurrentText(self._initial_compiler)
        self.compiler_combo.setMinimumWidth(96)
        self.compiler_combo.setToolTip("TeX engine via latexmk")
        self.compiler_combo.currentTextChanged.connect(self._on_compiler_changed)
        cg.addWidget(self.compiler_combo, 0)

        self.recompile_btn = QPushButton("Recompile", self._center_group)
        self.recompile_btn.setObjectName("recompileBtn")
        self.recompile_btn.setIconSize(QSize(13, 13))
        self.recompile_btn.setToolTip("Save all modified files and recompile (⌘S / ⌘↩)")
        self.recompile_btn.clicked.connect(self.save_and_recompile)
        cg.addWidget(self.recompile_btn, 0)

        self.status_badge_btn = QPushButton("Idle", self._center_group)
        self.status_badge_btn.setObjectName("statusBadgeBtn")
        self.status_badge_btn.setToolTip("Click to toggle Build Log & Issues drawer")
        cg.addWidget(self.status_badge_btn, 0)

        self._right_group = QWidget(self.toolbar)
        rg = QHBoxLayout(self._right_group)
        rg.setContentsMargins(0, 0, 0, 0)
        rg.setSpacing(6)

        self.auto_compile_check = QCheckBox("Auto-Compile", self._right_group)
        self.auto_compile_check.setObjectName("autoCompileCheck")
        self.auto_compile_check.setChecked(self._initial_auto_compile)
        self.auto_compile_check.setToolTip("Auto-recompile 1.5s after typing stops")
        self.auto_compile_check.toggled.connect(self._on_auto_compile_toggled)
        rg.addWidget(self.auto_compile_check, 0)

        self.clean_aux_btn = QPushButton("Clean Aux", self._right_group)
        self.clean_aux_btn.setObjectName("toolbarBtn")
        self.clean_aux_btn.setIconSize(QSize(13, 13))
        self.clean_aux_btn.setToolTip("Remove .aux, .log, .fls, .fdb_latexmk, .synctex.gz")
        self.clean_aux_btn.clicked.connect(self.clean_aux)
        rg.addWidget(self.clean_aux_btn, 0)

        self.export_pdf_btn = QPushButton("PDF", self._right_group)
        self.export_pdf_btn.setObjectName("toolbarBtn")
        self.export_pdf_btn.setIconSize(QSize(13, 13))
        self.export_pdf_btn.setToolTip("Export compiled PDF")
        self.export_pdf_btn.clicked.connect(self.export_pdf_dialog)
        rg.addWidget(self.export_pdf_btn, 0)

        self.export_zip_btn = QPushButton("ZIP", self._right_group)
        self.export_zip_btn.setObjectName("toolbarBtn")
        self.export_zip_btn.setIconSize(QSize(13, 13))
        self.export_zip_btn.setToolTip("Export project folder as .zip")
        self.export_zip_btn.clicked.connect(self.export_zip_dialog)
        rg.addWidget(self.export_zip_btn, 0)

        self.theme_toggle_btn = QPushButton("", self._right_group)
        self.theme_toggle_btn.setObjectName("themeToggleBtn")
        self.theme_toggle_btn.setIconSize(QSize(14, 14))
        self.theme_toggle_btn.setFixedSize(30, 28)
        self.theme_toggle_btn.setToolTip("Toggle Dark / Light mode (⌘⇧D)")
        self.theme_toggle_btn.clicked.connect(self.toggle_theme)
        rg.addWidget(self.theme_toggle_btn, 0)

        self._apply_toolbar_layout(single_row=True)
        main_layout.addWidget(self.toolbar, 0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, central)
        self.splitter.setChildrenCollapsible(False)

        self.left_splitter = QSplitter(Qt.Orientation.Vertical, self.splitter)
        self.left_splitter.setObjectName("leftSplitter")
        self.left_splitter.setChildrenCollapsible(False)
        self.left_splitter.setMinimumWidth(180)

        self.file_tree = FileTreePane(
            self.left_splitter,
            on_open_text_file=self._handle_tree_open_text,
            on_preview_asset=self._handle_tree_preview_asset,
            on_tree_mutated=self._handle_tree_mutated,
        )
        self.file_outline = FileOutlinePane(
            self.left_splitter,
            on_jump_to_line=self._handle_outline_jump,
        )
        self.file_outline.collapsedChanged.connect(self._handle_outline_collapsed_changed)
        self.left_splitter.addWidget(self.file_tree)
        self.left_splitter.addWidget(self.file_outline)
        self.left_splitter.setStretchFactor(0, 1)
        self.left_splitter.setStretchFactor(1, 0)

        self.editor = TabbedEditorPane(
            self.splitter,
            on_content_modified=self._handle_editor_modified,
            on_active_file_changed=self._handle_editor_active_changed,
            on_forward_sync=self._handle_forward_sync,
            get_project_dir=lambda: self.project_dir,
        )
        self.pdf_viewer = PDFViewerPane(
            self.splitter,
            on_jump_to_source=self._handle_jump_to_source,
            on_synctex_click=self._handle_inverse_synctex,
        )
        self.status_badge_btn.clicked.connect(lambda: self.pdf_viewer.toggle_log_drawer())

        self.splitter.addWidget(self.left_splitter)
        self.splitter.addWidget(self.editor)
        self.splitter.addWidget(self.pdf_viewer)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 1)
        main_layout.addWidget(self.splitter, 1)

    def _apply_toolbar_layout(self, *, single_row: bool) -> None:
        if self._toolbar_single_row == single_row:
            return
        self._toolbar_single_row = single_row
        grid = self._toolbar_grid
        while grid.count() > 0:
            grid.takeAt(0)
        if single_row:
            grid.addWidget(self._left_group, 0, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(self._center_group, 0, 1, Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(self._right_group, 0, 2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.setColumnStretch(0, 0)
            grid.setColumnStretch(1, 1)
            grid.setColumnStretch(2, 0)
            self.toolbar.setFixedHeight(44)
        else:
            grid.addWidget(self._left_group, 0, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(self._right_group, 0, 1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(self._center_group, 1, 0, 1, 2, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 0)
            self.toolbar.setFixedHeight(78)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_toolbar_layout(single_row=(self.width() >= self.SINGLE_ROW_BREAKPOINT))
        if not self._sashes_initialized and self.width() > 600:
            self._sashes_initialized = True
            self.splitter.setSizes([self.LEFT_INIT_W, self.CENTER_INIT_W, self.RIGHT_INIT_W])
            self._apply_initial_left_split()
            QTimer.singleShot(0, self._apply_initial_left_split)

    def _apply_initial_left_split(self) -> None:
        if self._closing or self.file_outline.is_collapsed:
            return
        total_h = self.left_splitter.height()
        if total_h <= 0:
            total_h = max(360, self.height() - 44)
        outline_h = min(self._saved_outline_height, max(80, total_h // 4))
        self.left_splitter.setSizes([max(160, total_h - outline_h), outline_h])

    def _build_menubar(self) -> None:
        mb = self.menuBar()

        file_menu = mb.addMenu("File")
        self._add_action(file_menu, "Import Overleaf .zip…", "Ctrl+Shift+I", self.import_zip_dialog)
        self._add_action(file_menu, "Open Project Folder…", "Ctrl+O", self.open_folder_dialog)
        file_menu.addSeparator()
        self._add_action(file_menu, "New File…", "Ctrl+N", lambda: self.file_tree.prompt_new_file())
        self._add_action(file_menu, "Save & Recompile", "Ctrl+S", self.save_and_recompile)
        self._add_action(file_menu, "Close Tab", "Ctrl+W", self._close_active_tab)
        file_menu.addSeparator()
        self._add_action(file_menu, "Export PDF…", None, self.export_pdf_dialog)
        self._add_action(file_menu, "Export Project .zip…", None, self.export_zip_dialog)

        edit_menu = mb.addMenu("Edit")
        self._add_action(edit_menu, "Find & Replace…", "Ctrl+F", self.editor.show_find_bar)
        self._add_action(edit_menu, "Search in PDF…", "Ctrl+Shift+F", self.pdf_viewer.toggle_pdf_search)
        edit_menu.addSeparator()
        self._add_action(edit_menu, "Toggle Comment", "Ctrl+/", self.editor.toggle_comment)
        self._add_action(edit_menu, "Autocomplete / Snippet", None, self._trigger_manual_autocomplete)

        build_menu = mb.addMenu("Build")
        self._add_action(build_menu, "Recompile Project", "Ctrl+Return", self.save_and_recompile)
        self._add_action(build_menu, "Jump to PDF (SyncTeX)", "Ctrl+Shift+J", self.editor.trigger_forward_sync)
        self._add_action(build_menu, "Clean Aux Files", None, self.clean_aux)

        view_menu = mb.addMenu("View")
        self._add_action(view_menu, "Toggle Dark / Light Mode", "Ctrl+Shift+D", self.toggle_theme)
        self._add_action(view_menu, "Open PDF in Preview", "Ctrl+Shift+P", self.pdf_viewer.open_in_external_viewer)
        self._add_action(view_menu, "Toggle Build Log Drawer", "Ctrl+L", lambda: self.pdf_viewer.toggle_log_drawer())
        self._add_action(view_menu, "Toggle File Outline", "Ctrl+Shift+O", self.file_outline.toggle_collapsed)
        view_menu.addSeparator()
        self._add_action(view_menu, "Increase Editor Font Size", "Ctrl+=", lambda: self.editor.adjust_font_size(1))
        self._add_action(view_menu, "Decrease Editor Font Size", "Ctrl+-", lambda: self.editor.adjust_font_size(-1))

    def _add_action(self, menu, title: str, shortcut: Optional[str], slot) -> QAction:
        act = QAction(title, self)
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
        act.triggered.connect(slot)
        menu.addAction(act)
        return act

    def _trigger_manual_autocomplete(self) -> None:
        ed = self.editor.get_active_editor()
        if ed is not None:
            self.editor.autocomplete.update_for_edit(
                ed,
                manual=True,
                is_latex=self.editor._is_latex_file(ed.filepath),
            )

    def _close_active_tab(self) -> None:
        active = self.editor.get_active_file()
        if active:
            self.editor.close_tab(active, confirm=True)

    def open_project(self, project_dir: str, *, compile_now: bool = True) -> None:
        abs_dir = os.path.abspath(project_dir)
        if not os.path.isdir(abs_dir):
            return
        self._project_generation += 1
        self.compiler.cancel_current()
        self.editor.close_all_tabs(confirm=False)
        self.pdf_viewer.clear()

        self.project_dir = abs_dir
        self.last_pdf_path = None
        self.last_compile_result = None
        proj_name = os.path.basename(abs_dir) or abs_dir
        self.project_badge.setText(_truncate_middle(proj_name, 20))
        self.project_badge.setToolTip(abs_dir)
        self.setWindowTitle(f"TẽxA — {proj_name}")

        self.file_tree.set_project(abs_dir)
        saved_main_map = self._state_data.get("main_files", {})
        preferred = saved_main_map.get(abs_dir) if isinstance(saved_main_map, dict) else None
        main_file = self.refresh_main_file_options(preferred=preferred)

        if main_file:
            main_abs = os.path.join(abs_dir, main_file)
            if os.path.isfile(main_abs):
                self.editor.open_file(main_abs)
                self.file_tree.select_file(main_abs)

        self._write_state()
        if compile_now and main_file:
            self.recompile()

    def refresh_main_file_options(self, preferred: Optional[str] = None) -> str:
        if not self.project_dir:
            self.main_file_combo.clear()
            return ""
        candidates, detected = detect_main_tex(self.project_dir)
        chosen = preferred if (preferred and preferred in candidates) else detected
        self.main_file_combo.blockSignals(True)
        self.main_file_combo.clear()
        self.main_file_combo.addItems(candidates)
        if chosen and chosen in candidates:
            self.main_file_combo.setCurrentText(chosen)
        self.main_file_combo.blockSignals(False)
        return self.main_file_combo.currentText()

    def import_zip_dialog(self) -> None:
        zip_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Overleaf .zip Project",
            os.path.expanduser("~"),
            "ZIP Archives (*.zip);;All Files (*)",
        )
        if not zip_path:
            return
        try:
            dest = import_project_zip(zip_path)
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            QMessageBox.critical(self, "Import Failed", str(exc))
            return
        self.open_project(dest, compile_now=True)

    def open_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            "Open LaTeX Project Folder",
            self.project_dir or os.path.expanduser("~"),
        )
        if folder:
            self.open_project(folder, compile_now=True)

    def _find_exportable_pdf(self) -> Optional[str]:
        if self.last_pdf_path and os.path.isfile(self.last_pdf_path):
            return self.last_pdf_path
        if self.project_dir and self.main_file_combo.currentText():
            stem = os.path.splitext(self.main_file_combo.currentText())[0]
            candidate = os.path.join(self.project_dir, f"{stem}.pdf")
            if os.path.isfile(candidate):
                return candidate
        return None

    def export_pdf_dialog(self) -> None:
        pdf = self._find_exportable_pdf()
        if not pdf:
            QMessageBox.information(self, "Export PDF", "Compile the project first to generate a PDF.")
            return
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Export Compiled PDF",
            os.path.join(os.path.expanduser("~"), "Desktop", os.path.basename(pdf)),
            "PDF Document (*.pdf)",
        )
        if not dest:
            return
        try:
            export_compiled_pdf(pdf, dest)
        except OSError as exc:
            QMessageBox.critical(self, "Export PDF Failed", str(exc))

    def export_zip_dialog(self) -> None:
        if not self.project_dir:
            return
        default_name = f"{os.path.basename(self.project_dir)}.zip"
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Export Project as ZIP",
            os.path.join(os.path.expanduser("~"), "Desktop", default_name),
            "ZIP Archive (*.zip)",
        )
        if not dest:
            return
        try:
            export_project_zip(self.project_dir, dest)
        except (OSError, zipfile.BadZipFile) as exc:
            QMessageBox.critical(self, "Export ZIP Failed", str(exc))

    def save_and_recompile(self) -> None:
        self._auto_compile_timer.stop()
        self.editor.save_all()
        self.recompile()

    def recompile(self) -> None:
        if not self.project_dir:
            return
        main_file = self.main_file_combo.currentText().strip()
        if not main_file:
            return
        engine = self.compiler_combo.currentText() or COMPILERS[0]
        gen = self._project_generation
        self.editor.clear_error_highlights()
        self._set_status("compiling")
        self.compiler.compile_async(
            self.project_dir,
            main_file,
            engine,
            on_complete=lambda result, g=gen: self._bridge.compileFinished.emit(g, result),
        )

    def _handle_compile_complete(self, generation: int, result: CompileResult) -> None:
        if self._closing or generation != self._project_generation:
            return
        self.last_compile_result = result
        self.pdf_viewer.update_build_log(
            result.log_output,
            result.errors,
            auto_open_on_error=(not result.success),
        )
        if result.pdf_path and os.path.isfile(result.pdf_path):
            self.last_pdf_path = result.pdf_path
            self.pdf_viewer.load_pdf(result.pdf_path, preserve_scroll=True)

        if result.success:
            self._set_status("success", f"Success ({result.duration_sec:.1f}s)")
        else:
            err_count = sum(1 for e in result.errors if e.severity == "error")
            self._set_status("error", f"Error ({err_count})" if err_count else "Error")
        self.file_tree.refresh()

    def clean_aux(self) -> None:
        if not self.project_dir:
            return
        gen = self._project_generation
        self.clean_aux_btn.setEnabled(False)
        self.clean_aux_btn.setText("Cleaning…")
        self.compiler.clean_aux_async(
            self.project_dir,
            on_complete=lambda ok, out, g=gen: self._bridge.cleanFinished.emit(g, ok, out),
        )

    def _handle_clean_aux_complete(self, generation: int, ok: bool, output: str) -> None:
        if self._closing:
            return
        self.clean_aux_btn.setEnabled(True)
        self.clean_aux_btn.setText("Clean Aux")
        if generation != self._project_generation:
            return
        self.file_tree.refresh()
        if not ok:
            QMessageBox.warning(self, "Clean Aux", f"latexmk -c reported an issue:\n{output[:600]}")

    def _set_status(self, mode: str, badge_text: Optional[str] = None) -> None:
        self._status_mode = mode
        if mode == "compiling":
            self._spinner_index = 0
            self.recompile_btn.setProperty("status", "compiling")
            self.status_badge_btn.setProperty("status", "compiling")
            self.recompile_btn.setText("Compiling…")
            self.status_badge_btn.setText(f"{_SPINNER_FRAMES[0]} Compiling…")
            self._spinner_timer.start()
        else:
            self._spinner_timer.stop()
            self.recompile_btn.setProperty("status", mode if mode == "error" else "idle")
            self.status_badge_btn.setProperty("status", mode)
            self.recompile_btn.setText("Recompile")
            self.status_badge_btn.setText(badge_text or mode.capitalize())
        repolish(self.recompile_btn)
        repolish(self.status_badge_btn)

    def _tick_spinner(self) -> None:
        self._spinner_index = (self._spinner_index + 1) % len(_SPINNER_FRAMES)
        self.status_badge_btn.setText(f"{_SPINNER_FRAMES[self._spinner_index]} Compiling…")

    def _on_auto_compile_toggled(self, checked: bool) -> None:
        if not checked:
            self._auto_compile_timer.stop()
        self._write_state()

    def _on_main_file_changed(self, _text: str) -> None:
        self._write_state()

    def _on_compiler_changed(self, _text: str) -> None:
        self._write_state()

    def _handle_editor_modified(self, _filepath: str) -> None:
        self._outline_timer.start()
        if self.auto_compile_check.isChecked():
            self._auto_compile_timer.start(self.AUTO_COMPILE_DELAY_MS)

    def _trigger_auto_compile(self) -> None:
        if self._closing or not self.auto_compile_check.isChecked():
            return
        self.save_and_recompile()

    def _handle_tree_open_text(self, abs_path: str) -> None:
        self.editor.open_file(abs_path)

    def _handle_tree_preview_asset(self, abs_path: str) -> None:
        self.pdf_viewer.preview_asset(abs_path)

    def _handle_tree_mutated(
        self,
        action: str,
        old_path: Optional[str],
        new_path: Optional[str],
    ) -> None:
        preferred = self.main_file_combo.currentText()
        if action == "rename" and old_path and new_path:
            self.editor.handle_path_renamed(old_path, new_path)
            if self.project_dir and preferred:
                old_abs = os.path.abspath(old_path)
                cur_abs = os.path.abspath(os.path.join(self.project_dir, preferred))
                if cur_abs == old_abs:
                    preferred = os.path.relpath(new_path, self.project_dir)
        elif action == "delete" and old_path:
            self.editor.handle_path_deleted(old_path)
        self.refresh_main_file_options(preferred=preferred)
        self._write_state()

    def _handle_editor_active_changed(self, abs_path: Optional[str]) -> None:
        self._refresh_file_outline()
        if not abs_path or self._syncing_selection:
            return
        self._syncing_selection = True
        try:
            self.file_tree.select_file(abs_path)
        finally:
            self._syncing_selection = False

    def _refresh_file_outline(self) -> None:
        ed = self.editor.get_active_editor()
        if ed is None:
            self.file_outline.clear()
            return
        self.file_outline.set_source(
            ed.toPlainText(),
            is_latex=self.editor._is_latex_file(ed.filepath),
        )

    def _handle_outline_jump(self, line: int) -> None:
        active = self.editor.get_active_file()
        if active:
            self.editor.jump_to_line(active, line, mark_error=False)

    def _handle_outline_collapsed_changed(self, collapsed: bool) -> None:
        total_h = max(200, self.left_splitter.height())
        if collapsed:
            cur_h = self.left_splitter.sizes()[1]
            if cur_h > FileOutlinePane.HEADER_HEIGHT + 12:
                self._saved_outline_height = cur_h
            self.left_splitter.setSizes([max(1, total_h - FileOutlinePane.HEADER_HEIGHT), FileOutlinePane.HEADER_HEIGHT])
        else:
            outline_h = min(max(96, self._saved_outline_height), max(96, total_h - 140))
            self.left_splitter.setSizes([max(1, total_h - outline_h), outline_h])

    def _handle_jump_to_source(self, filepath: str, line: int) -> None:
        resolved = filepath
        if not os.path.isabs(resolved) and self.project_dir:
            resolved = os.path.abspath(os.path.join(self.project_dir, resolved))
        if not os.path.isfile(resolved):
            QMessageBox.warning(self, "Source Not Found", f"Could not locate:\n{resolved}")
            return
        self.editor.jump_to_line(resolved, max(1, int(line)), mark_error=True)
        self.file_tree.select_file(resolved)

    def _handle_forward_sync(self, filepath: str, line: int, col: int) -> None:
        pdf = self._find_exportable_pdf()
        if not self.project_dir or not pdf:
            return
        target = synctex_forward(
            self.project_dir,
            pdf,
            filepath,
            line,
            col,
            page_hint=self.pdf_viewer.current_page(),
        )
        if target is not None:
            self.pdf_viewer.jump_to_synctex_target(target)
        else:
            self.status_badge_btn.setText("No SyncTeX")
            QTimer.singleShot(1800, self._restore_status_badge)

    def _handle_inverse_synctex(self, page_num: int, x_pt: float, y_pt: float) -> None:
        pdf = self._find_exportable_pdf()
        if not self.project_dir or not pdf:
            return
        src = synctex_inverse(self.project_dir, pdf, page_num, x_pt, y_pt)
        if src is not None and os.path.isfile(src.filepath):
            self.editor.jump_to_line(src.filepath, src.line, mark_error=False)
            self.file_tree.select_file(src.filepath)

    def _restore_status_badge(self) -> None:
        if self._status_mode == "success" and self.last_compile_result is not None:
            self.status_badge_btn.setText(f"Success ({self.last_compile_result.duration_sec:.1f}s)")
        elif self._status_mode == "idle":
            self.status_badge_btn.setText("Idle")

    def toggle_theme(self) -> None:
        next_mode = "light" if self._theme_mode == "dark" else "dark"
        self.apply_theme(next_mode, persist=True)

    def apply_theme(self, mode: str, *, persist: bool = True) -> None:
        normalized = set_theme_mode(mode)
        self._theme_mode = normalized
        p = get_palette(normalized)

        self._brand_wrap.setStyleSheet(
            f"QWidget#brandPillWrap {{"
            f"  background-color: {p['TOOLBAR_SURFACE']};"
            f"  border: 1px solid {p['TOOLBAR_BORDER']};"
            f"  border-radius: 6px;"
            f"}}"
        )
        self.brand_icon_lbl.setPixmap(make_icon("leaf", "#22C55E", 14).pixmap(14, 14))
        self.import_zip_btn.setIcon(make_icon("import_zip", p["TOOLBAR_FG"], 13))
        self.open_folder_btn.setIcon(make_icon("open_folder", p["TOOLBAR_FG"], 13))
        self.recompile_btn.setIcon(make_icon("refresh", "#FFFFFF", 13))
        self.clean_aux_btn.setIcon(make_icon("clean", p["TOOLBAR_FG"], 13))
        self.export_pdf_btn.setIcon(make_icon("export_pdf", p["TOOLBAR_FG"], 13))
        self.export_zip_btn.setIcon(make_icon("export_zip", p["TOOLBAR_FG"], 13))
        self.theme_toggle_btn.setIcon(
            make_icon("sun" if normalized == "dark" else "moon", p["TOOLBAR_FG"], 14)
        )
        self.theme_toggle_btn.setToolTip(
            "Switch to Light mode (⌘⇧D)" if normalized == "dark" else "Switch to Dark mode (⌘⇧D)"
        )

        self.file_tree.apply_theme(normalized)
        self.file_outline.apply_theme(normalized)
        self.editor.apply_theme(normalized)
        self.pdf_viewer.apply_theme(normalized)
        if persist:
            self._write_state()

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._closing and self.editor.has_unsaved_changes():
            ans = QMessageBox.question(
                self,
                "Unsaved Changes",
                "You have unsaved LaTeX changes. Save all modified tabs before quitting?",
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )
            if ans == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            if ans == QMessageBox.StandardButton.Save:
                self.editor.save_all()
        self._closing = True
        self._auto_compile_timer.stop()
        self._outline_timer.stop()
        self._spinner_timer.stop()
        self.compiler.cancel_current()
        self.editor.autocomplete.destroy()
        self._write_state()
        self.pdf_viewer.clear()
        event.accept()


def _run_smoke_test(explicit_project: Optional[str] = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    target = (
        os.path.abspath(os.path.expanduser(explicit_project))
        if explicit_project
        else ensure_sample_project()
    )
    win = TexAApp(
        project_dir=target,
        auto_compile_on_start=True,
        persist_state=False,
    )
    win.show()
    start = time.monotonic()
    outcome = {"code": 1}

    def _check() -> None:
        elapsed = time.monotonic() - start
        res = win.last_compile_result
        pages = win.pdf_viewer.page_count()
        active_ok = bool(win.editor.get_active_file())
        pdf_ok = bool(res and res.pdf_path and os.path.isfile(res.pdf_path))
        if res is not None and pages > 0 and elapsed >= 1.5:
            if res.success and pdf_ok and active_ok:
                print(
                    f"SMOKE_TEST_OK arch={platform.machine()} pages={pages} "
                    f"project={win.project_dir} main={res.main_file} "
                    f"pdf={res.pdf_path} duration={res.duration_sec:.2f}s",
                    flush=True,
                )
                outcome["code"] = 0
            else:
                print(
                    f"SMOKE_TEST_FAILED arch={platform.machine()} success={res.success} "
                    f"pdf_ok={pdf_ok} pages={pages} active_ok={active_ok}",
                    file=sys.stderr,
                    flush=True,
                )
            win._closing = True
            win.close()
            app.quit()
            return
        if elapsed > 25.0:
            print("SMOKE_TEST_TIMEOUT compilation did not finish in 25s", file=sys.stderr, flush=True)
            win._closing = True
            win.close()
            app.quit()
            return
        QTimer.singleShot(120, _check)

    QTimer.singleShot(150, _check)
    app.exec()
    return outcome["code"]


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="TẽxA",
        description="Offline macOS LaTeX IDE powered by MacTeX 2025, PySide6, and QPdfView.",
    )
    parser.add_argument("--project", type=str, default=None, help="Project folder to open on startup.")
    parser.add_argument("--smoke-test", action="store_true", help="Compile target project and verify QPdfView.")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    ensure_texbin_on_path()
    args = parse_args(argv)
    if args.smoke_test:
        return _run_smoke_test(args.project)
    app = QApplication(sys.argv)
    app.setApplicationName("TẽxA")
    win = TexAApp(project_dir=args.project, auto_compile_on_start=True)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
