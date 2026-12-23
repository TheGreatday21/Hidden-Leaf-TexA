"""LaTeX autocomplete popup and snippet expander for the TẽxA PySide6 editor."""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
import time
from typing import Callable, Optional

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QTextCursor, QWheelEvent
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from theme import get_palette, make_mono_font, make_ui_font

_CURSOR_MARKER = "$0"

_RE_BEGIN_TRIGGER = re.compile(r"\\begin\{([a-zA-Z0-9*_-]*)$")
_RE_CITE_TRIGGER = re.compile(
    r"\\(?:[a-zA-Z]*cite[a-zA-Z]*\*?)(?:\[[^\]]*\])*\{([^}]*)$"
)
_RE_REF_TRIGGER = re.compile(
    r"\\(?:eq|page|auto|[cC]|v|name)?ref\*?\{([a-zA-Z0-9:_./-]*)$"
)
_RE_INPUT_TRIGGER = re.compile(r"\\(?:input|include|subfile)\{([^}]*)$")
_RE_BIB_TRIGGER = re.compile(r"\\(?:addbibresource|bibliography)\{([^}]*)$")
_RE_GRAPHIC_TRIGGER = re.compile(r"\\includegraphics(?:\[[^\]]*\])*\{([^}]*)$")
_RE_CMD_TRIGGER = re.compile(r"\\([a-zA-Z]+)$")
_RE_UNESCAPED_PCT = re.compile(r"(?<!\\)%")
_RE_LABEL_DEF = re.compile(r"\\label\{([^}\n]+)\}")
_RE_BIB_ENTRY = re.compile(r"@([a-zA-Z]+)\s*\{\s*([^,\s]+)\s*,", re.MULTILINE)
_RE_BIB_TITLE = re.compile(
    r"\btitle\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\")", re.IGNORECASE
)
_RE_BIB_YEAR = re.compile(r"\byear\s*=\s*[\{\"]?(\d{4})[\}\"]?", re.IGNORECASE)

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg", ".webp"}
_SKIP_SCAN_DIRS = {".git", "__pycache__", ".venv", ".texbin_shims", "__MACOSX", "node_modules"}


@dataclass(frozen=True)
class CompletionItem:
    """Single autocomplete suggestion rendered in the floating popup."""

    label: str
    detail: str
    kind: str  # "env", "cmd", "cite", "ref", "file"
    insert_template: str
    retrigger: bool = False


_ENV_SPECS: tuple[tuple[str, str, str], ...] = (
    (
        "figure",
        "figure + graphic + caption + label",
        "\\begin{figure}[htbp]\n"
        "{I}  \\centering\n"
        "{I}  \\includegraphics[width=0.8\\linewidth]{$0}\n"
        "{I}  \\caption{}\n"
        "{I}  \\label{fig:}\n"
        "{I}\\end{figure}",
    ),
    (
        "itemize",
        "bullet list with \\item",
        "\\begin{itemize}\n"
        "{I}  \\item $0\n"
        "{I}\\end{itemize}",
    ),
    (
        "enumerate",
        "numbered list with \\item",
        "\\begin{enumerate}\n"
        "{I}  \\item $0\n"
        "{I}\\end{enumerate}",
    ),
    (
        "equation",
        "numbered equation + label",
        "\\begin{equation}\n"
        "{I}  $0\n"
        "{I}  \\label{eq:}\n"
        "{I}\\end{equation}",
    ),
    (
        "equation*",
        "unnumbered equation",
        "\\begin{equation*}\n"
        "{I}  $0\n"
        "{I}\\end{equation*}",
    ),
    (
        "align",
        "aligned numbered equations",
        "\\begin{align}\n"
        "{I}  $0 &= \\\\\n"
        "{I}\\end{align}",
    ),
    (
        "align*",
        "aligned unnumbered equations",
        "\\begin{align*}\n"
        "{I}  $0 &= \\\\\n"
        "{I}\\end{align*}",
    ),
    (
        "table",
        "table + booktabs tabular + caption",
        "\\begin{table}[htbp]\n"
        "{I}  \\centering\n"
        "{I}  \\caption{$0}\n"
        "{I}  \\label{tab:}\n"
        "{I}  \\begin{tabular}{cc}\n"
        "{I}    \\toprule\n"
        "{I}     & \\\\\n"
        "{I}    \\midrule\n"
        "{I}     & \\\\\n"
        "{I}    \\bottomrule\n"
        "{I}  \\end{tabular}\n"
        "{I}\\end{table}",
    ),
    (
        "tabular",
        "booktabs tabular grid",
        "\\begin{tabular}{$0cc}\n"
        "{I}  \\toprule\n"
        "{I}   & \\\\\n"
        "{I}  \\midrule\n"
        "{I}   & \\\\\n"
        "{I}  \\bottomrule\n"
        "{I}\\end{tabular}",
    ),
    (
        "description",
        "labeled description list",
        "\\begin{description}\n"
        "{I}  \\item[$0] \n"
        "{I}\\end{description}",
    ),
    (
        "subfigure",
        "subcaption subfigure block",
        "\\begin{subfigure}[b]{0.48\\linewidth}\n"
        "{I}  \\centering\n"
        "{I}  \\includegraphics[width=\\linewidth]{$0}\n"
        "{I}  \\caption{}\n"
        "{I}  \\label{fig:}\n"
        "{I}\\end{subfigure}",
    ),
    (
        "minipage",
        "side-by-side minipage box",
        "\\begin{minipage}{0.48\\linewidth}\n"
        "{I}  $0\n"
        "{I}\\end{minipage}",
    ),
    (
        "cases",
        "piecewise cases environment",
        "\\begin{cases}\n"
        "{I}  $0 & \\text{if } \\\\\n"
        "{I}   & \\text{otherwise}\n"
        "{I}\\end{cases}",
    ),
    (
        "pmatrix",
        "parenthesized matrix",
        "\\begin{pmatrix}\n"
        "{I}  $0 & \\\\\n"
        "{I}   & \n"
        "{I}\\end{pmatrix}",
    ),
    (
        "bmatrix",
        "bracketed matrix",
        "\\begin{bmatrix}\n"
        "{I}  $0 & \\\\\n"
        "{I}   & \n"
        "{I}\\end{bmatrix}",
    ),
    ("abstract", "paper abstract block", "\\begin{abstract}\n{I}  $0\n{I}\\end{abstract}"),
    ("theorem", "theorem environment", "\\begin{theorem}\n{I}  $0\n{I}\\end{theorem}"),
    ("lemma", "lemma environment", "\\begin{lemma}\n{I}  $0\n{I}\\end{lemma}"),
    ("proof", "proof environment", "\\begin{proof}\n{I}  $0\n{I}\\end{proof}"),
    ("definition", "definition environment", "\\begin{definition}\n{I}  $0\n{I}\\end{definition}"),
    ("proposition", "proposition environment", "\\begin{proposition}\n{I}  $0\n{I}\\end{proposition}"),
    ("corollary", "corollary environment", "\\begin{corollary}\n{I}  $0\n{I}\\end{corollary}"),
    ("remark", "remark environment", "\\begin{remark}\n{I}  $0\n{I}\\end{remark}"),
    ("center", "centered block", "\\begin{center}\n{I}  $0\n{I}\\end{center}"),
    ("quote", "indented quotation", "\\begin{quote}\n{I}  $0\n{I}\\end{quote}"),
    ("verbatim", "raw verbatim code block", "\\begin{verbatim}\n{I}$0\n{I}\\end{verbatim}"),
    ("lstlisting", "listings code block", "\\begin{lstlisting}\n{I}$0\n{I}\\end{lstlisting}"),
    ("frame", "Beamer slide frame", "\\begin{frame}{$0}\n{I}  \n{I}\\end{frame}"),
    ("block", "Beamer titled block", "\\begin{block}{$0}\n{I}  \n{I}\\end{block}"),
    ("tikzpicture", "TikZ vector graphic", "\\begin{tikzpicture}\n{I}  $0\n{I}\\end{tikzpicture}"),
    (
        "algorithm",
        "floating algorithm block",
        "\\begin{algorithm}[htbp]\n"
        "{I}  \\caption{$0}\n"
        "{I}  \\label{alg:}\n"
        "{I}\\end{algorithm}",
    ),
    ("document", "main document body", "\\begin{document}\n{I}$0\n{I}\\end{document}"),
)

_CMD_SPECS: tuple[tuple[str, str, str, bool], ...] = (
    ("\\begin{…}", "begin environment block", "\\begin{$0", True),
    ("\\section{}", "section heading", "\\section{$0}", False),
    ("\\subsection{}", "subsection heading", "\\subsection{$0}", False),
    ("\\subsubsection{}", "subsubsection heading", "\\subsubsection{$0}", False),
    ("\\paragraph{}", "paragraph heading", "\\paragraph{$0}", False),
    ("\\textbf{}", "bold text", "\\textbf{$0}", False),
    ("\\textit{}", "italic text", "\\textit{$0}", False),
    ("\\emph{}", "emphasized text", "\\emph{$0}", False),
    ("\\texttt{}", "monospace text", "\\texttt{$0}", False),
    ("\\underline{}", "underlined text", "\\underline{$0}", False),
    ("\\cite{}", "bibliography citation", "\\cite{$0}", True),
    ("\\parencite{}", "parenthetical citation", "\\parencite{$0}", True),
    ("\\textcite{}", "in-text citation", "\\textcite{$0}", True),
    ("\\autocite{}", "biblatex auto-citation", "\\autocite{$0}", True),
    ("\\ref{}", "cross-reference label", "\\ref{$0}", True),
    ("\\eqref{}", "equation reference", "\\eqref{$0}", True),
    ("\\cref{}", "cleveref reference", "\\cref{$0}", True),
    ("\\label{}", "define cross-reference label", "\\label{$0}", False),
    ("\\includegraphics{}", "insert image/PDF graphic", "\\includegraphics[width=0.8\\linewidth]{$0}", True),
    ("\\input{}", "include nested .tex file", "\\input{$0}", True),
    ("\\include{}", "include chapter .tex file", "\\include{$0}", True),
    ("\\usepackage{}", "load LaTeX package", "\\usepackage{$0}", False),
    ("\\frac{}{}", "fraction numerator/denominator", "\\frac{$0}{}", False),
    ("\\sqrt{}", "square root", "\\sqrt{$0}", False),
    ("\\sum_{}^{}", "summation with limits", "\\sum_{$0}^{}", False),
    ("\\int_{}^{}", "integral with limits", "\\int_{$0}^{}", False),
    ("\\prod_{}^{}", "product with limits", "\\prod_{$0}^{}", False),
    ("\\lim_{}", "limit expression", "\\lim_{$0}", False),
    ("\\mathbb{}", "blackboard bold math", "\\mathbb{$0}", False),
    ("\\mathcal{}", "calligraphic math", "\\mathcal{$0}", False),
    ("\\mathbf{}", "bold math symbol", "\\mathbf{$0}", False),
    ("\\mathrm{}", "roman upright math", "\\mathrm{$0}", False),
    ("\\text{}", "text inside math mode", "\\text{$0}", False),
    ("\\item", "list item", "\\item $0", False),
    ("\\caption{}", "figure/table caption", "\\caption{$0}", False),
    ("\\centering", "center float contents", "\\centering$0", False),
    ("\\footnote{}", "footnote text", "\\footnote{$0}", False),
    ("\\addbibresource{}", "biblatex .bib source", "\\addbibresource{$0}", True),
    ("\\bibliography{}", "BibTeX .bib source", "\\bibliography{$0}", True),
    ("\\bibliographystyle{}", "BibTeX style", "\\bibliographystyle{$0}", False),
    ("\\printbibliography", "render biblatex bibliography", "\\printbibliography$0", False),
    ("\\newpage", "force page break", "\\newpage$0", False),
    ("\\clearpage", "flush floats and break page", "\\clearpage$0", False),
    ("\\tableofcontents", "insert table of contents", "\\tableofcontents$0", False),
    ("\\maketitle", "render document title", "\\maketitle$0", False),
    ("\\appendix", "start appendix sections", "\\appendix$0", False),
    ("\\alpha", "Greek α", "\\alpha$0", False),
    ("\\beta", "Greek β", "\\beta$0", False),
    ("\\gamma", "Greek γ", "\\gamma$0", False),
    ("\\delta", "Greek δ", "\\delta$0", False),
    ("\\epsilon", "Greek ϵ", "\\epsilon$0", False),
    ("\\varepsilon", "Greek ε", "\\varepsilon$0", False),
    ("\\theta", "Greek θ", "\\theta$0", False),
    ("\\lambda", "Greek λ", "\\lambda$0", False),
    ("\\mu", "Greek μ", "\\mu$0", False),
    ("\\pi", "Greek π", "\\pi$0", False),
    ("\\rho", "Greek ρ", "\\rho$0", False),
    ("\\sigma", "Greek σ", "\\sigma$0", False),
    ("\\tau", "Greek τ", "\\tau$0", False),
    ("\\phi", "Greek ϕ", "\\phi$0", False),
    ("\\varphi", "Greek φ", "\\varphi$0", False),
    ("\\omega", "Greek ω", "\\omega$0", False),
    ("\\Delta", "Greek Δ", "\\Delta$0", False),
    ("\\Gamma", "Greek Γ", "\\Gamma$0", False),
    ("\\Lambda", "Greek Λ", "\\Lambda$0", False),
    ("\\Omega", "Greek Ω", "\\Omega$0", False),
    ("\\Sigma", "Greek Σ", "\\Sigma$0", False),
    ("\\Theta", "Greek Θ", "\\Theta$0", False),
    ("\\infty", "infinity ∞", "\\infty$0", False),
    ("\\partial", "partial derivative ∂", "\\partial$0", False),
    ("\\nabla", "nabla / gradient ∇", "\\nabla$0", False),
    ("\\approx", "approximately equal ≈", "\\approx$0", False),
    ("\\neq", "not equal ≠", "\\neq$0", False),
    ("\\leq", "less than or equal ≤", "\\leq$0", False),
    ("\\geq", "greater than or equal ≥", "\\geq$0", False),
    ("\\times", "multiplication ×", "\\times$0", False),
    ("\\cdot", "centered dot ·", "\\cdot$0", False),
    ("\\pm", "plus-minus ±", "\\pm$0", False),
    ("\\to", "arrow →", "\\to$0", False),
    ("\\mapsto", "maps to ↦", "\\mapsto$0", False),
    ("\\forall", "for all ∀", "\\forall$0", False),
    ("\\exists", "there exists ∃", "\\exists$0", False),
)

_ENV_ITEMS: tuple[CompletionItem, ...] = tuple(
    CompletionItem(
        label=name,
        detail=desc,
        kind="env",
        insert_template=tpl,
        retrigger=(name in ("figure", "subfigure")),
    )
    for name, desc, tpl in _ENV_SPECS
)

_CMD_ITEMS: tuple[CompletionItem, ...] = tuple(
    CompletionItem(
        label=label,
        detail=desc,
        kind="cmd",
        insert_template=tpl,
        retrigger=retrig,
    )
    for label, desc, tpl, retrig in _CMD_SPECS
)


def _read_text_if_small(path: str, max_bytes: int) -> Optional[str]:
    try:
        if os.path.getsize(path) > max_bytes:
            return None
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            return fh.read()
    except OSError:
        return None


def _strip_comment_prefix(line_before_cursor: str) -> Optional[str]:
    if _RE_UNESCAPED_PCT.search(line_before_cursor):
        return None
    return line_before_cursor


def _rank_matches(items: list[CompletionItem] | tuple[CompletionItem, ...], prefix: str) -> list[CompletionItem]:
    if not prefix:
        return list(items)
    low = prefix.lower()
    exact: list[CompletionItem] = []
    starts: list[CompletionItem] = []
    contains: list[CompletionItem] = []
    for item in items:
        key = item.label.lstrip("\\").split("{", 1)[0].lower()
        full_low = item.label.lower()
        if key == low or full_low == low:
            exact.append(item)
        elif key.startswith(low) or full_low.startswith(low):
            starts.append(item)
        elif low in key or low in full_low:
            contains.append(item)
    return exact + starts + contains


class _ProjectSymbolIndex:
    """Short-TTL scanner collecting .bib keys, \\label{} targets, and project assets."""

    TTL_SEC = 1.5

    def __init__(self) -> None:
        self._last_root: Optional[str] = None
        self._last_scan: float = 0.0
        self._bib_entries: list[tuple[str, str]] = []
        self._labels: list[tuple[str, str]] = []
        self._tex_files: list[str] = []
        self._bib_files: list[str] = []
        self._image_files: list[str] = []

    def refresh(
        self,
        project_dir: Optional[str],
        open_buffers: Optional[dict[str, str]] = None,
    ) -> None:
        now = time.monotonic()
        if (
            project_dir == self._last_root
            and (now - self._last_scan) < self.TTL_SEC
            and not open_buffers
        ):
            return

        self._last_root = project_dir
        self._last_scan = now
        bib_entries: list[tuple[str, str]] = []
        seen_bib: set[str] = set()
        labels: list[tuple[str, str]] = []
        seen_labels: set[str] = set()
        tex_files: list[str] = []
        bib_files: list[str] = []
        image_files: list[str] = []
        tex_stems: set[str] = set()

        def _extract_labels(content: str, source_rel: str) -> None:
            for match in _RE_LABEL_DEF.finditer(content):
                lbl = match.group(1).strip()
                if lbl and lbl not in seen_labels:
                    seen_labels.add(lbl)
                    labels.append((lbl, source_rel))

        def _extract_bib(content: str, source_rel: str) -> None:
            matches = list(_RE_BIB_ENTRY.finditer(content))
            for idx, match in enumerate(matches):
                entry_type = match.group(1).lower()
                if entry_type in ("comment", "preamble", "string"):
                    continue
                key = match.group(2).strip()
                if not key or key in seen_bib:
                    continue
                seen_bib.add(key)
                chunk_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(content)
                chunk = content[match.end() : min(chunk_end, match.end() + 1200)]
                title_m = _RE_BIB_TITLE.search(chunk)
                year_m = _RE_BIB_YEAR.search(chunk)
                title_txt = ""
                if title_m:
                    raw_t = (title_m.group(1) or title_m.group(2) or "").replace("{", "").replace("}", "")
                    title_txt = " ".join(raw_t.split())
                    if len(title_txt) > 36:
                        title_txt = title_txt[:35] + "…"
                year_txt = f"({year_m.group(1)})" if year_m else ""
                detail = " ".join(p for p in (title_txt, year_txt) if p) or source_rel
                bib_entries.append((key, detail))

        scanned_paths: set[str] = set()
        if open_buffers:
            for path, content in open_buffers.items():
                norm = os.path.abspath(path)
                scanned_paths.add(norm)
                rel = (
                    os.path.relpath(norm, project_dir).replace(os.sep, "/")
                    if project_dir
                    else os.path.basename(norm)
                )
                ext = os.path.splitext(norm)[1].lower()
                if ext in (".tex", ".ltx"):
                    _extract_labels(content, rel)
                elif ext == ".bib":
                    _extract_bib(content, rel)

        if project_dir and os.path.isdir(project_dir):
            raw_pdfs: list[str] = []
            for dirpath, dirnames, filenames in os.walk(project_dir):
                dirnames[:] = sorted(
                    d for d in dirnames if not d.startswith(".") and d not in _SKIP_SCAN_DIRS
                )
                for fname in sorted(filenames):
                    if fname.startswith("."):
                        continue
                    abs_p = os.path.abspath(os.path.join(dirpath, fname))
                    rel_p = os.path.relpath(abs_p, project_dir).replace(os.sep, "/")
                    stem, ext = os.path.splitext(rel_p)
                    ext_l = ext.lower()
                    if ext_l in (".tex", ".ltx"):
                        tex_files.append(rel_p)
                        tex_stems.add(stem)
                        if abs_p not in scanned_paths:
                            text = _read_text_if_small(abs_p, 512_000)
                            if text is not None:
                                _extract_labels(text, rel_p)
                    elif ext_l == ".bib":
                        bib_files.append(rel_p)
                        if abs_p not in scanned_paths:
                            text = _read_text_if_small(abs_p, 2_000_000)
                            if text is not None:
                                _extract_bib(text, rel_p)
                    elif ext_l == ".pdf":
                        raw_pdfs.append(rel_p)
                    elif ext_l in _IMAGE_EXTS:
                        image_files.append(rel_p)

            for pdf_rel in raw_pdfs:
                if os.path.splitext(pdf_rel)[0] not in tex_stems:
                    image_files.append(pdf_rel)

        self._bib_entries = bib_entries
        self._labels = labels
        self._tex_files = sorted(tex_files)
        self._bib_files = sorted(bib_files)
        self._image_files = sorted(image_files)

    @property
    def bib_entries(self) -> list[tuple[str, str]]:
        return self._bib_entries

    @property
    def labels(self) -> list[tuple[str, str]]:
        return self._labels

    @property
    def tex_files(self) -> list[str]:
        return self._tex_files

    @property
    def bib_files(self) -> list[str]:
        return self._bib_files

    @property
    def image_files(self) -> list[str]:
        return self._image_files


class _ContainedListWidget(QListWidget):
    """QListWidget that strictly consumes wheel events so scroll never leaks to the editor."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        sb = self.verticalScrollBar()
        delta = event.angleDelta().y()
        if sb is not None and sb.maximum() > sb.minimum() and delta != 0:
            step = -int(delta / 2.0)
            sb.setValue(max(sb.minimum(), min(sb.maximum(), sb.value() + step)))
        event.accept()


class LatexAutocompleteController:
    """Floating non-focus-stealing LaTeX autocomplete popup attached to TabbedEditorPane."""

    MAX_VISIBLE_ROWS = 8
    POPUP_MIN_WIDTH = 340

    def __init__(
        self,
        owner: QWidget,
        *,
        get_project_dir: Callable[[], Optional[str]],
        get_open_buffers: Callable[[], dict[str, str]],
        on_after_insert: Callable[[], None],
    ) -> None:
        self._owner = owner
        self._get_project_dir = get_project_dir
        self._get_open_buffers = get_open_buffers
        self._on_after_insert = on_after_insert

        self._index = _ProjectSymbolIndex()
        self._popup: Optional[QFrame] = None
        self._list: Optional[_ContainedListWidget] = None
        self._hint_label: Optional[QLabel] = None
        self._active_edit: Optional[QPlainTextEdit] = None
        self._replace_start_col: int = 0
        self._consume_closing_brace: bool = False
        self._items: list[CompletionItem] = []
        self._selected_idx: int = 0
        self._visible: bool = False

    @property
    def is_visible(self) -> bool:
        return self._visible and self._popup is not None and self._popup.isVisible()

    @property
    def items(self) -> list[CompletionItem]:
        return list(self._items)

    @property
    def list_widget(self) -> Optional[_ContainedListWidget]:
        return self._list

    def dismiss(self) -> None:
        self._visible = False
        self._items = []
        self._active_edit = None
        if self._popup is not None:
            self._popup.hide()

    def destroy(self) -> None:
        self.dismiss()
        if self._popup is not None:
            self._popup.deleteLater()
            self._popup = None
            self._list = None
            self._hint_label = None

    def update_for_edit(
        self,
        edit: QPlainTextEdit,
        *,
        manual: bool = False,
        is_latex: bool = True,
    ) -> bool:
        """Inspect text before cursor and show/update/hide the autocomplete popup."""
        if not is_latex:
            self.dismiss()
            return False

        cursor = edit.textCursor()
        block_text = cursor.block().text()
        col = cursor.positionInBlock()
        line_before = block_text[:col]
        code_before = _strip_comment_prefix(line_before)
        if code_before is None:
            self.dismiss()
            return False

        result = self._resolve_context(code_before, col, manual=manual)
        if result is None:
            self.dismiss()
            return False

        replace_start_col, consume_brace, items = result
        if not items:
            self.dismiss()
            return False

        self._active_edit = edit
        self._replace_start_col = replace_start_col
        self._consume_closing_brace = consume_brace
        self._items = items[:30]
        self._selected_idx = 0
        self._show_popup(edit)
        return True

    def move_selection(self, delta: int) -> bool:
        if not self.is_visible or not self._items or self._list is None:
            return False
        self._selected_idx = (self._selected_idx + delta) % len(self._items)
        self._list.setCurrentRow(self._selected_idx)
        item = self._list.item(self._selected_idx)
        if item is not None:
            self._list.scrollToItem(item)
        return True

    def accept_selected(self) -> bool:
        """Insert the currently highlighted completion/snippet in a single undo block."""
        if not self.is_visible or not self._items or self._active_edit is None:
            return False

        edit = self._active_edit
        item = self._items[self._selected_idx]
        replace_start_col = self._replace_start_col
        consume_brace = self._consume_closing_brace
        self.dismiss()

        cursor = edit.textCursor()
        block = cursor.block()
        line_text = block.text()
        col = cursor.positionInBlock()
        indent_m = re.match(r"^[ \t]*", line_text[:col])
        indent = indent_m.group(0) if indent_m else ""

        expanded = item.insert_template.replace("{I}", indent)
        marker_pos = expanded.find(_CURSOR_MARKER)
        if marker_pos >= 0:
            final_text = expanded.replace(_CURSOR_MARKER, "", 1)
        else:
            final_text = expanded
            marker_pos = len(final_text)

        replace_start_pos = block.position() + replace_start_col
        replace_end_pos = cursor.position()

        char_after = line_text[col : col + 1]
        if consume_brace and char_after == "}":
            replace_end_pos += 1
        elif (
            item.kind == "cmd"
            and final_text.endswith("}")
            and char_after == "}"
            and "{}" not in item.label
        ):
            replace_end_pos += 1

        cursor.beginEditBlock()
        cursor.setPosition(replace_start_pos)
        cursor.setPosition(replace_end_pos, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(final_text)
        cursor.setPosition(replace_start_pos + marker_pos)
        cursor.endEditBlock()
        edit.setTextCursor(cursor)
        edit.ensureCursorVisible()

        self._on_after_insert()

        if item.retrigger:
            self.update_for_edit(edit, manual=True, is_latex=True)
        return True

    def _resolve_context(
        self,
        code_before: str,
        col: int,
        *,
        manual: bool,
    ) -> Optional[tuple[int, bool, list[CompletionItem]]]:
        m_begin = _RE_BEGIN_TRIGGER.search(code_before)
        if m_begin:
            prefix = m_begin.group(1)
            ranked = _rank_matches(_ENV_ITEMS, prefix)
            if prefix and not any(it.label.lower() == prefix.lower() for it in ranked):
                ranked.append(
                    CompletionItem(
                        label=prefix,
                        detail=f"custom \\begin{{{prefix}}}…\\end{{{prefix}}}",
                        kind="env",
                        insert_template=(
                            f"\\begin{{{prefix}}}\n"
                            "{I}  $0\n"
                            f"{{I}}\\end{{{prefix}}}"
                        ),
                    )
                )
            return (m_begin.start(), True, ranked)

        m_cite = _RE_CITE_TRIGGER.search(code_before)
        if m_cite:
            raw_arg = m_cite.group(1)
            last_comma = raw_arg.rfind(",")
            prefix = raw_arg[last_comma + 1 :].lstrip() if last_comma >= 0 else raw_arg.lstrip()
            self._index.refresh(self._get_project_dir(), self._get_open_buffers())
            items = [
                CompletionItem(label=key, detail=desc, kind="cite", insert_template=f"{key}$0")
                for key, desc in self._index.bib_entries
            ]
            return (col - len(prefix), False, _rank_matches(items, prefix))

        m_ref = _RE_REF_TRIGGER.search(code_before)
        if m_ref:
            prefix = m_ref.group(1)
            self._index.refresh(self._get_project_dir(), self._get_open_buffers())
            items = [
                CompletionItem(label=lbl, detail=src, kind="ref", insert_template=f"{lbl}$0")
                for lbl, src in self._index.labels
            ]
            return (col - len(prefix), False, _rank_matches(items, prefix))

        m_img = _RE_GRAPHIC_TRIGGER.search(code_before)
        if m_img:
            prefix = m_img.group(1)
            self._index.refresh(self._get_project_dir())
            items = [
                CompletionItem(label=rel, detail="project figure", kind="file", insert_template=f"{rel}$0")
                for rel in self._index.image_files
            ]
            return (col - len(prefix), False, _rank_matches(items, prefix))

        m_inp = _RE_INPUT_TRIGGER.search(code_before)
        if m_inp:
            prefix = m_inp.group(1)
            self._index.refresh(self._get_project_dir())
            items = [
                CompletionItem(
                    label=rel,
                    detail="LaTeX source",
                    kind="file",
                    insert_template=f"{os.path.splitext(rel)[0]}$0",
                )
                for rel in self._index.tex_files
            ]
            return (col - len(prefix), False, _rank_matches(items, prefix))

        m_bib = _RE_BIB_TRIGGER.search(code_before)
        if m_bib:
            prefix = m_bib.group(1)
            keep_ext = "\\addbibresource" in m_bib.group(0)
            self._index.refresh(self._get_project_dir())
            items = [
                CompletionItem(
                    label=rel,
                    detail="BibTeX database",
                    kind="file",
                    insert_template=f"{rel if keep_ext else os.path.splitext(rel)[0]}$0",
                )
                for rel in self._index.bib_files
            ]
            return (col - len(prefix), False, _rank_matches(items, prefix))

        m_cmd = _RE_CMD_TRIGGER.search(code_before)
        if not m_cmd:
            return None
        prefix = m_cmd.group(1)
        if len(prefix) < 2 and not manual:
            return None
        ranked = _rank_matches(_CMD_ITEMS, prefix)
        if (
            not manual
            and len(ranked) == 1
            and ranked[0].insert_template.replace(_CURSOR_MARKER, "") == f"\\{prefix}"
        ):
            return None
        return (m_cmd.start(), False, ranked)

    def apply_theme(self, mode: Optional[str] = None) -> None:
        if self._popup is None or self._list is None or self._hint_label is None:
            return
        p = get_palette(mode)
        self._popup.setStyleSheet(
            f"QFrame#autocompletePopup {{"
            f"  background-color: {p['POPUP_BG']};"
            f"  border: 1px solid {p['BORDER_LIGHT']};"
            f"  border-radius: 8px;"
            f"}}"
        )
        self._list.setStyleSheet(
            f"QListWidget {{"
            f"  background-color: {p['POPUP_BG']};"
            f"  color: {p['EDITOR_FG']};"
            f"  border: none;"
            f"  outline: none;"
            f"  padding: 3px;"
            f"}}"
            f"QListWidget::item {{"
            f"  padding: 3px 8px;"
            f"  border-radius: 4px;"
            f"}}"
            f"QListWidget::item:selected {{"
            f"  background-color: {p['TREE_SELECT_BG']};"
            f"  color: {p['TREE_SELECT_FG']};"
            f"}}"
            f"QListWidget::item:hover {{"
            f"  background-color: {p['ROW_HOVER_BG']};"
            f"}}"
        )
        self._hint_label.setStyleSheet(
            f"QLabel {{"
            f"  background-color: {p['POPUP_HEADER_BG']};"
            f"  color: {p['SIDEBAR_MUTED']};"
            f"  border-top: 1px solid {p['BORDER_LIGHT']};"
            f"  border-bottom-left-radius: 7px;"
            f"  border-bottom-right-radius: 7px;"
            f"  padding: 4px 10px;"
            f"  font-size: 10px;"
            f"}}"
        )

    def _ensure_popup(self) -> tuple[QFrame, _ContainedListWidget]:
        if self._popup is not None and self._list is not None:
            return self._popup, self._list
        popup = QFrame(self._owner.window())
        popup.setObjectName("autocompletePopup")
        popup.setWindowFlags(
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        layout = QVBoxLayout(popup)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        lw = _ContainedListWidget(popup)
        lw.setFont(make_mono_font(11))
        lw.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lw.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lw.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        lw.setMouseTracking(True)
        lw.itemClicked.connect(self._on_item_clicked)
        lw.itemEntered.connect(self._on_item_hovered)
        layout.addWidget(lw, 1)

        hint = QLabel("↑↓ navigate · Tab / ↵ insert · Esc close", popup)
        hint.setFont(make_ui_font(10))
        layout.addWidget(hint, 0)

        self._popup = popup
        self._list = lw
        self._hint_label = hint
        self.apply_theme()
        return popup, lw

    def _show_popup(self, edit: QPlainTextEdit) -> None:
        popup, lw = self._ensure_popup()
        lw.clear()
        max_label = max((len(it.label) for it in self._items), default=12)
        col_w = min(22, max(14, max_label + 2))
        max_chars = 42
        for item in self._items:
            row_txt = f"{item.label.ljust(col_w)} {item.detail}"
            max_chars = max(max_chars, len(row_txt))
            lw.addItem(QListWidgetItem(row_txt))

        lw.setCurrentRow(self._selected_idx)
        visible_rows = min(self.MAX_VISIBLE_ROWS, len(self._items))
        row_h = max(22, lw.sizeHintForRow(0)) if lw.count() > 0 else 22
        list_h = visible_rows * row_h + 8
        list_w = max(self.POPUP_MIN_WIDTH, min(520, max_chars * 7 + 28))
        lw.setFixedHeight(list_h)
        popup.setFixedWidth(list_w)
        popup.adjustSize()

        rect = edit.cursorRect()
        global_pos = edit.viewport().mapToGlobal(rect.bottomLeft())
        x = global_pos.x()
        y = global_pos.y() + 4

        screen = edit.screen()
        if screen is not None:
            geom = screen.availableGeometry()
            if x + popup.width() > geom.right() - 8:
                x = max(geom.left() + 8, geom.right() - popup.width() - 8)
            if y + popup.height() > geom.bottom() - 8:
                above = edit.viewport().mapToGlobal(rect.topLeft())
                y = max(geom.top() + 8, above.y() - popup.height() - 4)

        popup.move(QPoint(x, y))
        popup.show()
        popup.raise_()
        self._visible = True

    def _on_item_hovered(self, item: QListWidgetItem) -> None:
        if self._list is None:
            return
        row = self._list.row(item)
        if 0 <= row < len(self._items):
            self._selected_idx = row
            self._list.setCurrentRow(row)

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        if self._list is None:
            return
        row = self._list.row(item)
        if 0 <= row < len(self._items):
            self._selected_idx = row
            self.accept_selected()
