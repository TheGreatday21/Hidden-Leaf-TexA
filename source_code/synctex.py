"""Two-way SyncTeX wrapper for TẽxA using MacTeX's synctex CLI."""

from __future__ import annotations

from dataclasses import dataclass
import os
import shutil
import subprocess
from typing import Optional

from compiler import TEXBIN_PATH, ensure_texbin_on_path


@dataclass(frozen=True)
class SyncTexTarget:
    """Forward SyncTeX location on a compiled PDF page (1-based page, 72-dpi big points)."""

    page: int
    x: float
    y: float
    h: float
    v: float
    width: float
    height: float

    @property
    def box_top(self) -> float:
        """Top Y coordinate of the SyncTeX box in big points from page top."""
        return self.v - max(0.0, self.height)


@dataclass(frozen=True)
class SyncTexSource:
    """Inverse SyncTeX source location mapped from a PDF click."""

    filepath: str
    relpath: str
    line: int
    column: int = 1


def _find_synctex_binary() -> Optional[str]:
    ensure_texbin_on_path()
    candidate = os.path.join(TEXBIN_PATH, "synctex")
    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
        return candidate
    return shutil.which("synctex")


def _parse_kv_blocks(stdout: str) -> list[dict[str, str]]:
    """Parse SyncTeX 'SyncTeX result begin ... end' output into key-value dicts."""
    blocks: list[dict[str, str]] = []
    current: Optional[dict[str, str]] = None
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if line == "SyncTeX result begin":
            current = {}
            continue
        if line == "SyncTeX result end":
            if current is not None:
                blocks.append(current)
                current = None
            continue
        if current is not None and ":" in line:
            key, val = line.split(":", 1)
            current[key.strip()] = val.strip()
    return blocks


def _parse_num(value: Optional[str], conv, default):
    if value is None:
        return default
    try:
        return conv(value)
    except ValueError:
        return default


def _has_synctex_data(pdf_path: str) -> bool:
    stem, _ext = os.path.splitext(pdf_path)
    return os.path.isfile(f"{stem}.synctex.gz") or os.path.isfile(f"{stem}.synctex")


def _resolve_synctex_env(project_dir: str, pdf_path: str) -> Optional[tuple[str, str, str]]:
    if not project_dir or not pdf_path:
        return None
    abs_proj = os.path.abspath(project_dir)
    abs_pdf = os.path.abspath(pdf_path)
    if not os.path.isfile(abs_pdf) or not _has_synctex_data(abs_pdf):
        return None
    synctex_bin = _find_synctex_binary()
    if not synctex_bin:
        return None
    return abs_proj, abs_pdf, synctex_bin


def synctex_forward(
    project_dir: str,
    pdf_path: str,
    source_path: str,
    line: int,
    col: int = 1,
    *,
    page_hint: int = 0,
    timeout: float = 5.0,
) -> Optional[SyncTexTarget]:
    """Map a source file line/column to a PDF page coordinate using `synctex view`."""
    if not source_path:
        return None
    env = _resolve_synctex_env(project_dir, pdf_path)
    if env is None:
        return None
    abs_proj, abs_pdf, synctex_bin = env
    abs_src = (
        os.path.abspath(source_path)
        if os.path.isabs(source_path)
        else os.path.abspath(os.path.join(abs_proj, source_path))
    )

    line_i = max(1, int(line))
    col_i = max(0, int(col))
    hint_i = max(0, int(page_hint))

    # Try relative path first (matches TeX log paths like chapters/chapter1.tex), then absolute.
    rel_src = os.path.relpath(abs_src, abs_proj).replace(os.sep, "/")
    candidates = list(dict.fromkeys([rel_src, f"./{rel_src}", abs_src, os.path.realpath(abs_src)]))

    for src_arg in candidates:
        input_spec = f"{line_i}:{col_i}:{hint_i}:{src_arg}" if hint_i > 0 else f"{line_i}:{col_i}:{src_arg}"
        try:
            proc = subprocess.run(
                [synctex_bin, "view", "-i", input_spec, "-o", abs_pdf],
                cwd=abs_proj,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None

        if proc.returncode != 0:
            continue
        for blk in _parse_kv_blocks(proc.stdout):
            page = _parse_num(blk.get("Page"), int, 0)
            if page < 1:
                continue
            x = _parse_num(blk.get("x"), float, 0.0)
            y = _parse_num(blk.get("y"), float, 0.0)
            return SyncTexTarget(
                page=page,
                x=x,
                y=y,
                h=_parse_num(blk.get("h"), float, x),
                v=_parse_num(blk.get("v"), float, y),
                width=max(0.0, _parse_num(blk.get("W"), float, 0.0)),
                height=max(0.0, _parse_num(blk.get("H"), float, 12.0)),
            )
    return None


def synctex_inverse(
    project_dir: str,
    pdf_path: str,
    page: int,
    x_pt: float,
    y_pt: float,
    *,
    timeout: float = 5.0,
) -> Optional[SyncTexSource]:
    """Map a 1-based PDF page click (x_pt, y_pt from top-left at 72 dpi) to a source file line."""
    if page < 1:
        return None
    env = _resolve_synctex_env(project_dir, pdf_path)
    if env is None:
        return None
    abs_proj, abs_pdf, synctex_bin = env

    output_spec = f"{int(page)}:{float(x_pt):.2f}:{float(y_pt):.2f}:{abs_pdf}"
    try:
        proc = subprocess.run(
            [synctex_bin, "edit", "-o", output_spec],
            cwd=abs_proj,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if proc.returncode != 0:
        return None

    real_proj = os.path.realpath(abs_proj)
    for blk in _parse_kv_blocks(proc.stdout):
        raw_input = blk.get("Input")
        line = _parse_num(blk.get("Line"), int, 0)
        if not raw_input or line < 1:
            continue
        norm_input = os.path.normpath(raw_input)
        if not os.path.isabs(norm_input):
            norm_input = os.path.normpath(os.path.join(abs_proj, norm_input))
        target_path = os.path.realpath(norm_input)
        if not os.path.isfile(target_path):
            continue
        try:
            relpath = os.path.relpath(target_path, real_proj).replace(os.sep, "/")
        except ValueError:
            relpath = os.path.basename(target_path)
        col = _parse_num(blk.get("Column"), int, -1)
        return SyncTexSource(
            filepath=target_path,
            relpath=relpath,
            line=line,
            column=col if col >= 1 else 1,
        )
    return None
