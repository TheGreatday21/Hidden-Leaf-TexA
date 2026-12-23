# TẽxA

A fast, **100% offline** macOS desktop LaTeX IDE powered by **MacTeX 2025**, **PySide6**, **`QPdfView`**, and two-way **SyncTeX** — built for crisp Retina previews and multi-folder projects without a browser or cloud account.

![macOS](https://img.shields.io/badge/macOS-12%2B-1E2530?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square)
![UI](https://img.shields.io/badge/UI-PySide6%20%2B%20QPdfView-118031?style=flat-square)
![License](https://img.shields.io/badge/License-Apache%202.0-blue?style=flat-square)

| Light Mode | Dark Mode (Find & SyncTeX) |
| :---: | :---: |
| ![TẽxA Light Mode](docs/screenshot-light.png) | ![TẽxA Dark Mode](docs/screenshot-dark.png) |

---

## Features

- **Offline multi-file compilation:** Async `latexmk` builds (`pdflatex`, `xelatex`, `lualatex`) always run from the project root so nested `\input{}`, `\includegraphics{}`, and `\bibliography{}` paths resolve cleanly.
- **Native Retina PDF preview:** Built on `QPdfView` with continuous scrolling, text selection, inline PDF search (`⌘⇧F`), trackpad pinch-to-zoom, Fit-to-Width, and scroll-position preservation across recompiles.
- **Two-way SyncTeX:** Jump from editor to PDF (`⌘⇧J`) with a highlight pulse, or `⌘Click` anywhere on the PDF to jump straight to the matching `.tex` line.
- **LaTeX autocomplete & snippets:** Context-aware popups for `\begin{...}` blocks (`figure`, `itemize`, `enumerate`, `table`, `equation`, `align`, etc.) plus project-wide `\cite{}`, `\ref{}`, `\input{}`, and `\includegraphics{}`.
- **Project tools:** Compatible with Overleaf `.zip` import/export, starter templates (`Blank file` / `Article preamble`) when creating `.tex` files, `Aux` file filter toggle, and `Clean Aux`.
- **Resilient builds & Light/Dark UI:** Automatic recovery for truncated `.aux`/`.out` files and macOS `biber` `arm64` unpacking issues, clickable parsed build errors, and persistent Light/Dark themes (`⌘⇧D`).

---

## How It Works

```mermaid
flowchart LR
    Tree["Left Pane<br/>Project File Tree"] -->|Open .tex / .bib / .sty| Editor["Center Pane<br/>Tabbed Editor + Autocomplete"]
    Tree -->|Preview image / PDF| Viewer["Right Pane<br/>Retina QPdfView"]
    Editor -->|"⌘S / Auto-Compile (1.5s)"| Engine["latexmk -synctex=1<br/>(MacTeX 2025)"]
    Engine -->|PDF output| Viewer
    Engine -->|Issues & .log / .blg| Log["Collapsible<br/>Issues / Log Drawer"]
    Log -->|Click error row| Editor
    Editor -.->|"⌘⇧J Forward SyncTeX"| Viewer
    Viewer -.->|"⌘Click Inverse SyncTeX"| Editor
```

---

## Prerequisites

- **macOS 12+** (Apple Silicon or Intel)
- **MacTeX 2025** (or BasicTeX with `latexmk`) installed at `/Library/TeX/texbin/`
- **Python 3.12+**

Verify MacTeX is available:

```bash
/Library/TeX/texbin/latexmk -v
```

---

## Quick Start

```bash
# 1. Clone the repository
git clone https://github.com/TheGreatday21/Hidden-Leaf-TexA.git
cd Hidden-Leaf-TexA

# 2. Create a virtual environment and install dependencies
python3 -m venv source_code/.venv
source_code/.venv/bin/pip install -r source_code/requirements.txt

# 3. Run TẽxA
source_code/.venv/bin/python source_code/main.py
```

### Optional: Build One-Click `TexA.app`

Generate a native macOS app bundle (displayed as **TẽxA** in Finder/Dock, launches with no Terminal window):

```bash
source_code/.venv/bin/python source_code/build_app_bundle.py
```

> On launch, TẽxA prepends `/Library/TeX/texbin` to `PATH` automatically, opens your last project (stored in `~/.texa_state.json`), or creates a starter project at `~/TexAProjects/Welcome_Project`.

---

## Repository Layout

```text
Hidden-Leaf-TexA/
├── README.md                 # Project overview & setup
├── LICENSE                   # Apache License 2.0
├── docs/                     # UI screenshots
└── source_code/              # Application code & tests (see source_code/README.md)
    ├── main.py               # Entry point & QMainWindow shell
    ├── compiler.py           # Async latexmk engine, log parser & zip I/O
    ├── synctex.py            # Two-way SyncTeX wrapper
    ├── editor.py             # Tabbed editor, syntax highlighting & Find/Replace
    ├── autocomplete.py       # Snippet expander & project symbol index
    ├── file_tree.py          # Recursive file tree & starter templates
    ├── pdf_viewer.py         # QPdfView preview, asset viewer & log drawer
    ├── theme.py              # Light/Dark QSS palettes & SVG icons
    ├── build_app_bundle.py   # macOS TexA.app & .icns builder
    ├── requirements.txt      # PySide6 & Pillow
    └── tests/
        └── test_integration.py
```

---

## Key Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `⌘S` / `⌘↩` | Save all modified tabs & Recompile |
| `⌘⇧J` | Forward SyncTeX (editor line → PDF) |
| `⌘Click` *(PDF)* | Inverse SyncTeX (PDF → editor line) |
| `⌃Space` | Trigger autocomplete / snippet popup |
| `⌘F` / `⌘⇧F` | Editor Find & Replace / PDF text search |
| `⌘/` | Toggle `% ` line comment |
| `⌘⇧D` | Toggle Dark / Light mode |
| `⌘L` | Toggle Build Log & Issues drawer |
| `⌘⇧P` | Open compiled PDF in macOS Preview |
| `⌘N` / `⌘O` / `⌘⇧I` | New file / Open folder / Import `.zip` |

---

## Running Tests

```bash
QT_QPA_PLATFORM=offscreen source_code/.venv/bin/python -B -m unittest -v source_code/tests/test_integration.py
```

*(Omit `QT_QPA_PLATFORM=offscreen` when running interactively on macOS Desktop.)*

---

## License & Disclaimer

Licensed under the [Apache License 2.0](LICENSE).

TẽxA is an independent open-source desktop editor compatible with Overleaf `.zip` project exports. It is not affiliated with or endorsed by Overleaf or Digital Science.
