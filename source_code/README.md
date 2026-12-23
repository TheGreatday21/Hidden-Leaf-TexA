# `source_code/` — Module Map

See the main [README.md](../README.md) for installation, shortcuts, screenshots, and usage.

| File | Role |
| :--- | :--- |
| `main.py` | `QMainWindow` shell (`TexAApp`), responsive toolbar, menu bar, Auto-Compile debounce, and Qt signal bridge. |
| `compiler.py` | Pure-stdlib async `latexmk` runner (`pdflatex`, `xelatex`, `lualatex`), log/error parser (incl. `.blg`), `biber` `arm64` shim, truncated `.aux`/`.out` recovery, and `.zip`/PDF import & export. |
| `synctex.py` | Forward (`synctex view`) and inverse (`synctex edit`) wrapper using `/Library/TeX/texbin/synctex`. |
| `file_tree.py` | Recursive project sidebar, `Aux` filter toggle, context menu, and `NewFileDialog` (`Blank file` / `Article preamble`). |
| `editor.py` | Tabbed `QPlainTextEdit` editor with wrapped-line gutter, theme-synced `QSyntaxHighlighter`, Find & Replace, comment toggle, and forward SyncTeX button. |
| `autocomplete.py` | Non-focus-stealing completion popup for `\begin{...}` snippets and live project `\cite{}`, `\ref{}`, `\input{}`, `\includegraphics{}` entries. |
| `pdf_viewer.py` | Native Retina `QPdfDocument` + `QPdfView` viewer, `QPdfSearchModel` search, pinch zoom, scroll preservation, alpha-aware asset preview, and collapsible Issues / Raw Log drawer. |
| `theme.py` | Light/Dark WCAG AA design tokens, QSS generator, and Retina SVG icon factory. |
| `build_app_bundle.py` | Generates `../TexA.app` (displayed as **TẽxA**) and `AppIcon.icns`. |
| `requirements.txt` | Runtime dependencies (`PySide6>=6.6.0`, `Pillow>=10.0.0`). |
| `tests/test_integration.py` | End-to-end tests for compiler recovery, SyncTeX, autocomplete, theming, templates, PDF scroll preservation, and bundle launch. |

## Run Locally

```bash
.venv/bin/python main.py
.venv/bin/python build_app_bundle.py
QT_QPA_PLATFORM=offscreen .venv/bin/python -B -m unittest -v tests/test_integration.py
```
