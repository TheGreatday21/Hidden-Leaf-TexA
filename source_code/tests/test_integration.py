"""Automated end-to-end and PySide6 regression tests for TẽxA."""

from __future__ import annotations

import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile
import zlib
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QWheelEvent
from PySide6.QtWidgets import QApplication

SOURCE_DIR = Path(__file__).resolve().parent.parent
APP_ROOT = SOURCE_DIR.parent
APP_BUNDLE_DIR = APP_ROOT / "TexA.app"
VENV_PYTHON = SOURCE_DIR / ".venv" / "bin" / "python"

if str(SOURCE_DIR) not in sys.path:
    sys.path.insert(0, str(SOURCE_DIR))


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication(sys.argv[:1])


def pump_qt(app: QApplication, duration_ms: int = 120) -> None:
    deadline = time.monotonic() + (duration_ms / 1000.0)
    while True:
        app.processEvents()
        if time.monotonic() >= deadline:
            break
        time.sleep(0.015)


def make_test_png(width: int = 32, height: int = 32, *, alpha: bool = False) -> bytes:
    """Build a valid RGB or RGBA PNG using only stdlib."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw_rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            rgb = (19, 138, 54) if (x + y) % 2 == 0 else (241, 245, 249)
            if alpha:
                row.extend((*rgb, 0 if (x < 6 and y < 6) else 255))
            else:
                row.extend(rgb)
        raw_rows.append(bytes(row))

    color_type = 6 if alpha else 2
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    idat = zlib.compress(b"".join(raw_rows), level=9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def build_multifolder_project(project_dir: Path, extra_pages: int = 4) -> Path:
    (project_dir / "chapters").mkdir(parents=True, exist_ok=True)
    (project_dir / "appendices").mkdir(parents=True, exist_ok=True)
    (project_dir / "figures").mkdir(parents=True, exist_ok=True)

    (project_dir / "figures" / "img.png").write_bytes(make_test_png(alpha=False))
    (project_dir / "figures" / "logo_alpha.png").write_bytes(make_test_png(alpha=True))

    (project_dir / "main.tex").write_text(
        "\\documentclass[11pt]{article}\n"
        "\\usepackage{graphicx}\n"
        "\\title{T\\~exA Integration Suite}\n"
        "\\author{QA Verifier}\n"
        "\\date{2026}\n"
        "\\begin{document}\n"
        "\\maketitle\n"
        "\\input{chapters/chapter1}\n"
        "\\appendix\n"
        "\\input{appendices/appendixA}\n"
        "\\end{document}\n",
        encoding="utf-8",
    )

    page_blocks = [
        "\\section{Introduction}\n"
        "\\label{sec:intro}\n"
        "Nested chapter compilation verification paragraph.\n"
        "\\begin{figure}[h]\n"
        "\\centering\n"
        "\\includegraphics[width=2cm]{figures/img.png}\n"
        "\\caption{Embedded verification graphic}\n"
        "\\label{fig:verify}\n"
        "\\end{figure}\n"
    ]
    for idx in range(2, extra_pages + 2):
        page_blocks.append(
            f"\\newpage\n\\section{{Section Page {idx}}}\n"
            f"Distinct content marker PageMarker{idx} for scroll preservation checks.\n"
        )

    (project_dir / "chapters" / "chapter1.tex").write_text("\n".join(page_blocks), encoding="utf-8")
    (project_dir / "appendices" / "appendixA.tex").write_text(
        "\\newpage\n"
        "\\section{Supplementary Derivations}\n"
        "Appendix verification token: AppendixAlphaVerified.\n"
        "\\[ \\sum_{k=1}^{n} k = \\frac{n(n+1)}{2} \\]\n",
        encoding="utf-8",
    )
    return project_dir


class TestTexbinPathSetup(unittest.TestCase):
    def test_compiler_prepends_texbin_when_stripped(self) -> None:
        import compiler

        original_path = os.environ.get("PATH", "")
        self.addCleanup(os.environ.__setitem__, "PATH", original_path)
        os.environ["PATH"] = "/usr/bin:/bin"
        self.assertIsNone(shutil.which("latexmk"))
        self.assertTrue(compiler.ensure_texbin_on_path())
        self.assertEqual(os.environ["PATH"].split(os.pathsep)[0], "/Library/TeX/texbin")
        self.assertEqual(shutil.which("latexmk"), "/Library/TeX/texbin/latexmk")

    def test_main_module_prepends_texbin_at_import_when_stripped(self) -> None:
        python_exe = str(VENV_PYTHON if VENV_PYTHON.exists() else sys.executable)
        env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp"), "LANG": "en_US.UTF-8"}
        code = (
            "import os, sys; "
            f"sys.path.insert(0, {str(SOURCE_DIR)!r}); "
            "import main; "
            "print(os.environ['PATH'].split(os.pathsep)[0])"
        )
        proc = subprocess.run([python_exe, "-c", code], env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertEqual(proc.stdout.strip().splitlines()[-1], "/Library/TeX/texbin")


class TestArchiveImportExportAndRootDetection(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="lo_qa_archive_")
        self.tmp_path = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_detect_main_tex_ignores_comments_and_prefers_main_tex(self) -> None:
        import compiler

        proj = self.tmp_path / "detect_proj"
        (proj / "chapters").mkdir(parents=True)
        (proj / "preamble.tex").write_text("\\usepackage{amsmath}\n", encoding="utf-8")
        (proj / "commented.tex").write_text("  % \\documentclass{article}\n", encoding="utf-8")
        (proj / "paper.tex").write_text("\\documentclass{article}\\begin{document}Hi\\end{document}\n", encoding="utf-8")
        candidates, default_main = compiler.detect_main_tex(str(proj))
        self.assertEqual(default_main, "paper.tex")
        self.assertIn("paper.tex", candidates)

        (proj / "main.tex").write_text("\\documentclass{report}\\begin{document}Main\\end{document}\n", encoding="utf-8")
        candidates2, preferred = compiler.detect_main_tex(str(proj))
        self.assertEqual(preferred, "main.tex")
        self.assertIn("main.tex", candidates2)

    def test_import_zip_collision_and_zip_slip_safety(self) -> None:
        import compiler

        unique_name = f"_qa_overleaf_{os.getpid()}_{int(time.time())}"
        zip_path = self.tmp_path / f"{unique_name}.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("Wrap/main.tex", "\\documentclass{article}\\begin{document}Z\\end{document}\n")
            zf.writestr("Wrap/chapters/ch1.tex", "\\section{One}\n")
            zf.writestr("__MACOSX/._main.tex", b"\x00\x05\x16\x07")

        mock_home = self.tmp_path / "mock_home"
        mock_home.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(mock_home)}, clear=False):
            os.environ.pop("TEXA_PROJECTS_DIR", None)
            imported = Path(compiler.import_project_zip(str(zip_path)))
        self.assertTrue((imported / "main.tex").is_file())
        self.assertFalse((imported / "__MACOSX").exists())

        dest_root = self.tmp_path / "dest"
        first = Path(compiler.import_project_zip(str(zip_path), dest_root=str(dest_root)))
        second = Path(compiler.import_project_zip(str(zip_path), dest_root=str(dest_root)))
        self.assertEqual(first.name, unique_name)
        self.assertEqual(second.name, f"{unique_name}_2")

        evil_zip = self.tmp_path / "evil.zip"
        escape_target = self.tmp_path / "escaped.tex"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("../../escaped.tex", "bad")
            zf.writestr("main.tex", "\\documentclass{article}\\begin{document}x\\end{document}")
        safe_dest = self.tmp_path / "safe" / "nested"
        safe_dest.mkdir(parents=True)
        with self.assertRaises(ValueError):
            compiler.import_project_zip(str(evil_zip), dest_root=str(safe_dest))
        self.assertFalse(escape_target.exists())

    def test_export_pdf_and_zip(self) -> None:
        import compiler

        proj = build_multifolder_project(self.tmp_path / "src_proj", extra_pages=1)
        pdf = proj / "main.pdf"
        pdf.write_bytes(b"%PDF-1.5\n%%EOF\n")
        out_pdf = self.tmp_path / "exp" / "out.pdf"
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        compiler.export_compiled_pdf(str(pdf), str(out_pdf))
        self.assertEqual(out_pdf.read_bytes(), pdf.read_bytes())

        out_zip = self.tmp_path / "exp" / "out.zip"
        compiler.export_project_zip(str(proj), str(out_zip))
        with zipfile.ZipFile(out_zip, "r") as zf:
            names = set(zf.namelist())
        self.assertTrue(any(n.endswith("chapters/chapter1.tex") for n in names))
        self.assertFalse(any(".texbin_shims" in n for n in names))


class TestMacTeXCompilerRecoveryAndSyncTeX(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="lo_qa_compile_")
        self.tmp_path = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _compile_sync(self, lc, project_dir: Path, main_file: str, engine: str, timeout: float = 90.0):
        done = threading.Event()
        holder: dict = {}
        lc.compile_async(
            str(project_dir),
            main_file,
            engine,
            on_complete=lambda r: (holder.setdefault("r", r), done.set()),
        )
        self.assertTrue(done.wait(timeout=timeout), f"{engine} timed out")
        return holder["r"]

    def test_async_compile_all_three_engines_and_clean_aux(self) -> None:
        import compiler

        proj = build_multifolder_project(self.tmp_path / "paper", extra_pages=2)
        orig_cwd = os.getcwd()
        self.addCleanup(os.chdir, orig_cwd)
        os.chdir(proj / "chapters")

        lc = compiler.LatexCompiler()
        for engine in ("pdflatex", "xelatex", "lualatex"):
            with self.subTest(engine=engine):
                pdf_file = proj / "main.pdf"
                if pdf_file.exists():
                    pdf_file.unlink()
                res = self._compile_sync(lc, proj, "main.tex", engine)
                self.assertTrue(res.success, msg=f"{engine} failed:\n{res.log_output[-1200:]}")
                self.assertTrue(Path(res.pdf_path).is_file())
                self.assertTrue((proj / "main.synctex.gz").is_file())

        done = threading.Event()
        clean_ok: dict = {}
        lc.clean_aux_async(str(proj), on_complete=lambda ok, out: (clean_ok.update(ok=ok, out=out), done.set()))
        self.assertTrue(done.wait(timeout=30.0))
        self.assertTrue(clean_ok.get("ok"), msg=clean_ok.get("out"))
        for ext in (".aux", ".fdb_latexmk", ".fls", ".log", ".synctex.gz"):
            self.assertFalse((proj / f"main{ext}").exists(), f"main{ext} should be removed")
        self.assertTrue((proj / "main.pdf").is_file())

    def test_deliberate_nested_error_parses_exact_file_and_line(self) -> None:
        import compiler

        proj = build_multifolder_project(self.tmp_path / "err_paper", extra_pages=1)
        ch1 = proj / "chapters" / "chapter1.tex"
        ch1.write_text("\\section{Broken}\nL2\nL3\nL4\n\\nonexistentmacroxyz\nL6\n", encoding="utf-8")
        res = self._compile_sync(compiler.LatexCompiler(), proj, "main.tex", "pdflatex")
        self.assertFalse(res.success)
        matches = [
            e for e in res.errors
            if Path(e.relpath).as_posix() == "chapters/chapter1.tex" and e.line == 5 and e.severity == "error"
        ]
        self.assertTrue(matches, msg=f"Got errors: {res.errors}")

    def test_biber_arm64_shim_and_stale_recovery(self) -> None:
        import compiler

        proj = self.tmp_path / "biber_proj"
        proj.mkdir()
        (proj / "refs.bib").write_text(
            "@article{knuth1984,\n"
            "  author = {Knuth, Donald E.},\n"
            "  title = {Literate Programming},\n"
            "  journal = {The Computer Journal},\n"
            "  year = {1984}\n"
            "}\n",
            encoding="utf-8",
        )
        (proj / "main.tex").write_text(
            "\\documentclass{article}\n"
            "\\usepackage[backend=biber]{biblatex}\n"
            "\\addbibresource{refs.bib}\n"
            "\\begin{document}\n"
            "See \\cite{knuth1984}.\n"
            "\\printbibliography\n"
            "\\end{document}\n",
            encoding="utf-8",
        )
        res = self._compile_sync(compiler.LatexCompiler(), proj, "main.tex", "pdflatex", timeout=90.0)
        self.assertTrue(res.success, msg=f"biber compile failed:\n{res.log_output[-1800:]}")
        self.assertTrue((proj / "main.bbl").is_file())
        self.assertIn("Literate Programming", (proj / "main.bbl").read_text(encoding="utf-8"))

    def test_corrupt_truncated_aux_and_out_auto_recovery(self) -> None:
        import compiler

        proj = self.tmp_path / "corrupt_aux"
        proj.mkdir()
        (proj / "main.tex").write_text(
            "\\documentclass{article}\n"
            "\\usepackage{hyperref}\n"
            "\\begin{document}\n"
            "\\section{Recovery Test}\\label{sec:rec}\n"
            "Reference \\ref{sec:rec}.\n"
            "\\end{document}\n",
            encoding="utf-8",
        )
        # Seed truncated/corrupt .aux and .out files like an interrupted TeX run.
        (proj / "main.aux").write_text("\\newlabel{sec:rec}{{1}{1}{Recovery Test}{section.1", encoding="utf-8")
        (proj / "main.out").write_text("\\BOOKMARK [1][-]{section.1}{\\376\\377\\000R", encoding="utf-8")

        res = self._compile_sync(compiler.LatexCompiler(), proj, "main.tex", "pdflatex", timeout=60.0)
        self.assertTrue(res.success, msg=f"corrupt aux recovery failed:\n{res.log_output[-1500:]}")
        self.assertEqual(res.return_code, 0)
        self.assertEqual([e for e in res.errors if e.severity == "error"], [])

    def test_synctex_forward_and_inverse_roundtrip(self) -> None:
        import compiler
        import synctex

        proj = build_multifolder_project(self.tmp_path / "st_proj", extra_pages=2)
        res = self._compile_sync(compiler.LatexCompiler(), proj, "main.tex", "pdflatex")
        self.assertTrue(res.success)

        ch1 = proj / "chapters" / "chapter1.tex"
        target = synctex.synctex_forward(str(proj), res.pdf_path, str(ch1), 3, 1)
        self.assertIsNotNone(target, "Expected SyncTeX forward target for chapters/chapter1.tex:3")
        self.assertGreaterEqual(target.page, 1)

        src = synctex.synctex_inverse(str(proj), res.pdf_path, target.page, target.x, target.y)
        self.assertIsNotNone(src, "Expected SyncTeX inverse source")
        self.assertEqual(Path(src.relpath).as_posix(), "chapters/chapter1.tex")
        self.assertEqual(src.line, 3)


class TestPySide6PanesThemeAutocompleteAndTemplates(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _ensure_qapp()
        self._tmp = tempfile.TemporaryDirectory(prefix="lo_qt_ui_")
        self.tmp_path = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.proj = build_multifolder_project(self.tmp_path / "ui_proj", extra_pages=4)
        (self.proj / "refs.bib").write_text(
            "@article{turing1950, title={Computing Machinery}, year={1950}}\n", encoding="utf-8"
        )

    def tearDown(self) -> None:
        from theme import set_theme_mode

        set_theme_mode("light", self.app)

    def test_file_tree_starter_template_and_aux_toggle(self) -> None:
        from file_tree import FileTreePane, NewFileDialog

        opened: list[str] = []
        pane = FileTreePane(
            on_open_text_file=opened.append,
            on_preview_asset=lambda _p: None,
        )
        pane.resize(260, 500)
        pane.set_project(str(self.proj))
        (self.proj / "main.aux").write_text("\\relax\n", encoding="utf-8")
        pane.refresh()

        self.assertNotIn(os.path.abspath(self.proj / "main.aux"), pane._path_to_item)
        pane.toggle_aux_files()
        self.assertIn(os.path.abspath(self.proj / "main.aux"), pane._path_to_item)

        # Starter preamble option in NewFileDialog & create_new_file
        dlg = NewFileDialog(pane, default_name="draft.tex")
        self.assertEqual(dlg.selected_template(), "blank")
        dlg.article_radio.setChecked(True)
        self.assertEqual(dlg.selected_template(), "article")
        dlg.deleteLater()

        blank_p = Path(pane.create_new_file(str(self.proj / "chapters"), "blank_note.tex", template="blank"))
        self.assertEqual(blank_p.read_text(encoding="utf-8"), "")

        art_p = Path(pane.create_new_file(str(self.proj), "starter.tex", template="article"))
        art_txt = art_p.read_text(encoding="utf-8")
        self.assertIn("\\usepackage{graphicx}", art_txt)
        self.assertIn("\\usepackage{amsmath, amssymb}", art_txt)
        self.assertIn("\\usepackage{booktabs}", art_txt)
        self.assertIn(str(art_p.resolve()), [str(Path(x).resolve()) for x in opened])
        pane.deleteLater()

    def test_autocomplete_snippets_chaining_comments_and_wheel_containment(self) -> None:
        from editor import TabbedEditorPane

        editor = TabbedEditorPane(get_project_dir=lambda: str(self.proj))
        editor.resize(700, 500)
        editor.show()
        target_tex = self.proj / "chapters" / "chapter1.tex"
        editor.open_file(str(target_tex))
        ed = editor.get_active_editor()
        assert ed is not None

        # Indented \begin{figure} expands and chains into project images popup.
        ed.setPlainText("  \\begin{fig")
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)
        self.assertTrue(editor.autocomplete.update_for_edit(ed, manual=True, is_latex=True))
        self.assertTrue(editor.autocomplete.is_visible)
        self.assertEqual(editor.autocomplete.items[0].label, "figure")

        # Wheel scroll on autocomplete popup stays strictly contained and keeps popup visible.
        lw = editor.autocomplete.list_widget
        assert lw is not None
        wheel_ev = QWheelEvent(
            QPointF(10, 10),
            QPointF(10, 10),
            lw.pos(),
            lw.pos(),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        lw.wheelEvent(wheel_ev)
        self.assertTrue(editor.autocomplete.is_visible)

        self.assertTrue(editor.autocomplete.accept_selected())
        txt = ed.toPlainText()
        self.assertIn("  \\begin{figure}[htbp]", txt)
        self.assertIn("    \\includegraphics[width=0.8\\linewidth]{}", txt)
        self.assertIn("  \\end{figure}", txt)
        # Chained retrigger should surface figures/img.png!
        self.assertTrue(editor.autocomplete.is_visible)
        self.assertTrue(any("figures/img.png" in it.label for it in editor.autocomplete.items))

        # Single-step undo reverts the snippet cleanly.
        editor.autocomplete.dismiss()
        ed.undo()
        self.assertEqual(ed.toPlainText(), "  \\begin{fig")

        # Comment suppression
        ed.setPlainText("% \\begin{fig")
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)
        self.assertFalse(editor.autocomplete.update_for_edit(ed, manual=True, is_latex=True))

        # Project-aware \cite{} and \ref{}
        ed.setPlainText("\\cite{tur")
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)
        self.assertTrue(editor.autocomplete.update_for_edit(ed, manual=True, is_latex=True))
        self.assertTrue(any(it.label == "turing1950" for it in editor.autocomplete.items))

        # Restore chapter1.tex buffer before testing \ref{} lookup from main.tex.
        editor.open_file(str(self.proj / "main.tex"))
        ed_main = editor.get_active_editor()
        assert ed_main is not None
        ed_main.setPlainText("\\ref{fig:")
        cur = ed_main.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed_main.setTextCursor(cur)
        editor.autocomplete._index._last_scan = 0.0
        ed.setPlainText(target_tex.read_text(encoding="utf-8"))
        self.assertTrue(editor.autocomplete.update_for_edit(ed_main, manual=True, is_latex=True))
        self.assertTrue(any(it.label == "fig:verify" for it in editor.autocomplete.items))

        editor.autocomplete.destroy()
        editor.close()
        editor.deleteLater()

    def test_dark_mode_new_tab_find_highlights_and_aa_preservation(self) -> None:
        from editor import TabbedEditorPane
        from theme import DARK_PALETTE, get_palette, page_outline_qcolor, set_theme_mode

        set_theme_mode("dark", self.app)
        editor = TabbedEditorPane(get_project_dir=lambda: str(self.proj))
        editor.resize(720, 480)
        editor.show()

        # Open a brand-new tab while already in Dark Mode.
        editor.open_file(str(self.proj / "chapters" / "chapter1.tex"))
        editor.show_find_bar()
        editor.case_btn.setChecked(True)
        editor._toggle_case_sensitive()
        editor.find_input.setText("PageMarker")
        pump_qt(self.app, 50)

        ed = editor.get_active_editor()
        assert ed is not None
        extras = ed.extraSelections()
        bg_colors = {es.format.background().color().name().lower() for es in extras}
        self.assertIn(DARK_PALETTE["FIND_CURRENT_BG"].lower(), bg_colors)
        self.assertIn(DARK_PALETTE["FIND_MATCH_BG"].lower(), bg_colors)
        self.assertNotIn("#fef08a", bg_colors)

        # Toggle theme and verify Aa case-sensitivity stays checked.
        set_theme_mode("light", self.app)
        editor.apply_theme("light")
        self.assertTrue(editor.case_btn.isChecked())
        self.assertTrue(editor._case_sensitive)

        # Pure neutral 10% black / 10% white outline colors.
        self.assertEqual(page_outline_qcolor("light"), QColor(0, 0, 0, 26))
        self.assertEqual(page_outline_qcolor("dark"), QColor(255, 255, 255, 26))
        self.assertNotEqual(get_palette("dark")["TOOLTIP_BG"], get_palette("dark")["EDITOR_BG"])

        editor.close()
        editor.deleteLater()

    def test_line_break_optional_spacing_does_not_trigger_math_highlight(self) -> None:
        from editor import TabbedEditorPane
        from theme import get_syntax_colors, set_theme_mode

        set_theme_mode("light", self.app)
        sample = self.tmp_path / "spacing_test.tex"
        sample.write_text(
            "\\begin{titlepage}\n"
            "  \\Large\\textbf{Heading} \\\\[1.2cm]\n"
            "  \\large\\textbf{Next line} \\\\[0.5cm]\n"
            "  \\[\n"
            "    E = mc^2\n"
            "  \\]\n"
            "  \\end{titlepage}\n",
            encoding="utf-8",
        )
        editor = TabbedEditorPane(get_project_dir=lambda: str(self.tmp_path))
        editor.open_file(str(sample))
        pump_qt(self.app, 50)
        ed = editor.get_active_editor()
        assert ed is not None

        doc = ed.document()
        self.assertEqual(doc.findBlockByLineNumber(1).userState(), 0)
        self.assertEqual(doc.findBlockByLineNumber(2).userState(), 0)
        self.assertEqual(doc.findBlockByLineNumber(3).userState(), 1)
        self.assertEqual(doc.findBlockByLineNumber(5).userState(), 0)

        math_hex = get_syntax_colors("light")["math"].lower()
        for rng in doc.findBlockByLineNumber(2).layout().formats():
            self.assertNotEqual(rng.format.foreground().color().name().lower(), math_hex)

        editor.close()
        editor.deleteLater()

    def test_file_outline_parses_headings_jumps_to_line_and_collapses(self) -> None:
        import main
        from outline import parse_latex_outline

        sample_tex = (
            "% \\section{Commented Out}\n"
            "\\chapter*{Declaration}\n"
            "\\chapter*{Ethical Generative AI Usage Declaration}\n"
            "\\begin{abstract}\n"
            "Summary text.\n"
            "\\end{abstract}\n"
            "\\chapter{Introduction}\n"
            "\\section[Short]{Background and \\textbf{Scope}}\n"
            "\\subsection{Problem Statement}\n"
            "Not a heading: \\\\section{Escaped}\n"
        )
        entries = parse_latex_outline(sample_tex)
        self.assertEqual(
            [(e.title, e.level, e.line) for e in entries],
            [
                ("Declaration", 1, 2),
                ("Ethical Generative AI Usage Declaration", 1, 3),
                ("Abstract", 1, 4),
                ("Introduction", 1, 7),
                ("Background and Scope", 2, 8),
                ("Problem Statement", 3, 9),
            ],
        )

        report_tex = self.proj / "report_outline.tex"
        report_tex.write_text(sample_tex, encoding="utf-8")

        win = main.TexAApp(
            project_dir=str(self.proj),
            auto_compile_on_start=False,
            persist_state=False,
        )
        win.resize(1400, 860)
        win.show()
        pump_qt(self.app, 100)
        self.assertLessEqual(win.file_outline.height(), 160)

        win.editor.open_file(str(report_tex))
        pump_qt(self.app, 80)
        self.assertEqual(len(win.file_outline.entries), 6)

        # Clicking "Problem Statement" jumps active editor cursor to line 9.
        intro_item = win.file_outline.model.item(3)
        bg_item = intro_item.child(0)
        prob_item = bg_item.child(0)
        self.assertEqual(prob_item.text(), "Problem Statement")
        win.file_outline._activate_index(prob_item.index())
        pump_qt(self.app, 50)
        ed = win.editor.get_active_editor()
        assert ed is not None
        self.assertEqual(ed.textCursor().blockNumber() + 1, 9)

        # Live editing refreshes the outline after the debounce timer.
        ed.appendPlainText("\\section{Conclusion}\n")
        pump_qt(self.app, 350)
        self.assertTrue(any(e.title == "Conclusion" for e in win.file_outline.entries))

        # Collapsing shrinks outline to header bar; expanding restores body.
        win.file_outline.toggle_collapsed()
        pump_qt(self.app, 50)
        self.assertTrue(win.file_outline.is_collapsed)
        self.assertEqual(win.file_outline.maximumHeight(), win.file_outline.HEADER_HEIGHT)
        win.file_outline.toggle_collapsed()
        pump_qt(self.app, 50)
        self.assertFalse(win.file_outline.is_collapsed)

        win._closing = True
        win.close()
        win.deleteLater()

    def test_pdf_viewer_scroll_preservation_asset_alpha_and_app_theme_toggle_width(self) -> None:
        import main
        from pdf_viewer import _image_has_transparency

        # Alpha detection check (outline skipped for transparent logos, kept for opaque images).
        opaque_img = QImage(str(self.proj / "figures" / "img.png"))
        alpha_img = QImage(str(self.proj / "figures" / "logo_alpha.png"))
        self.assertFalse(_image_has_transparency(opaque_img))
        self.assertTrue(_image_has_transparency(alpha_img))

        win = main.TexAApp(
            project_dir=str(self.proj),
            auto_compile_on_start=False,
            persist_state=False,
        )
        win.resize(1400, 860)
        win.show()
        pump_qt(self.app, 120)

        # Fixed theme toggle button width across Light and Dark modes (zero 1px shift).
        w_light = win.theme_toggle_btn.width()
        win.toggle_theme()
        pump_qt(self.app, 60)
        w_dark = win.theme_toggle_btn.width()
        self.assertEqual(w_light, w_dark)
        win.toggle_theme()
        pump_qt(self.app, 60)

        # Compile and verify scroll preservation across recompilation.
        win.recompile()
        deadline = time.monotonic() + 45.0
        while win.last_compile_result is None and time.monotonic() < deadline:
            pump_qt(self.app, 80)
        self.assertIsNotNone(win.last_compile_result)
        self.assertTrue(win.last_compile_result.success)
        pump_qt(self.app, 200)
        self.assertGreaterEqual(win.pdf_viewer.page_count(), 4)

        vb = win.pdf_viewer.pdf_view.verticalScrollBar()
        vb.setValue(int(vb.maximum() * 0.65))
        pump_qt(self.app, 120)
        frac_before = vb.value() / max(1, vb.maximum())
        self.assertGreater(frac_before, 0.50)

        win.last_compile_result = None
        win.recompile()
        deadline = time.monotonic() + 45.0
        while win.last_compile_result is None and time.monotonic() < deadline:
            pump_qt(self.app, 80)
        pump_qt(self.app, 240)
        frac_after = vb.value() / max(1, vb.maximum())
        self.assertAlmostEqual(frac_before, frac_after, delta=0.10)

        # Asset preview & return to PDF
        win.pdf_viewer.preview_asset(str(self.proj / "figures" / "img.png"))
        pump_qt(self.app, 80)
        win.pdf_viewer.show_compiled_pdf()
        pump_qt(self.app, 120)

        with mock.patch.object(
            win.pdf_viewer.pdf_view,
            "setZoomFactor",
            wraps=win.pdf_viewer.pdf_view.setZoomFactor,
        ) as set_zoom:
            win.pdf_viewer.fit_to_width()
            pump_qt(self.app, 100)
            initial_calls = set_zoom.call_count
            win.pdf_viewer.pdf_view.viewport().resize(
                max(120, win.pdf_viewer.pdf_view.viewport().width() - 15),
                win.pdf_viewer.pdf_view.viewport().height(),
            )
            pump_qt(self.app, 120)
            self.assertEqual(set_zoom.call_count, initial_calls)

        win._closing = True
        win.close()
        win.deleteLater()


class TestRepoLayoutAndAppBundle(unittest.TestCase):
    def test_repo_root_contains_source_code_and_app_bundle(self) -> None:
        self.assertEqual(SOURCE_DIR.name, "source_code")
        self.assertTrue((SOURCE_DIR / "main.py").is_file())
        self.assertTrue(APP_BUNDLE_DIR.is_dir())
        self.assertTrue(VENV_PYTHON.is_file())

    def test_app_bundle_plist_icon_and_smoke_launch(self) -> None:
        info_plist = APP_BUNDLE_DIR / "Contents" / "Info.plist"
        icon_icns = APP_BUNDLE_DIR / "Contents" / "Resources" / "AppIcon.icns"
        launcher = APP_BUNDLE_DIR / "Contents" / "MacOS" / "TexA"

        self.assertTrue(info_plist.is_file())
        self.assertTrue(icon_icns.is_file())
        self.assertTrue(os.access(launcher, os.X_OK))

        with info_plist.open("rb") as fp:
            plist_data = plistlib.load(fp)
        self.assertEqual(plist_data.get("CFBundleName"), "TexA")
        self.assertEqual(plist_data.get("CFBundleDisplayName"), "TẽxA")
        self.assertEqual(plist_data.get("CFBundleIdentifier"), "com.texa.desktop")
        self.assertEqual(plist_data.get("LSArchitecturePriority"), ["arm64", "x86_64"])
        self.assertTrue(plist_data.get("NSHighResolutionCapable"))
        self.assertEqual(icon_icns.read_bytes()[:4], b"icns")

        with tempfile.TemporaryDirectory(prefix="lo_qa_applaunch_") as tmp_dir:
            launch_proj = build_multifolder_project(Path(tmp_dir) / "launch_proj", extra_pages=1)
            env = dict(os.environ)
            env["QT_QPA_PLATFORM"] = "offscreen"
            proc = subprocess.Popen(
                [str(launcher), "--project", str(launch_proj), "--smoke-test"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            stdout, stderr = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{stdout}\nSTDERR:\n{stderr}")
            self.assertIn("SMOKE_TEST_OK", stdout)
            self.assertIn("arch=arm64", stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
