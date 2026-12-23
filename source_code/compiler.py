"""LaTeX compilation engine, log parser, and project archive utilities for TẽxA."""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
import platform
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional
import zipfile
import zlib

TEXBIN_PATH = "/Library/TeX/texbin"
COMPILERS = ("pdflatex", "xelatex", "lualatex")

_COMPILER_FLAGS: dict[str, str] = {
    "pdflatex": "-pdf",
    "xelatex": "-xelatex",
    "lualatex": "-lualatex",
}

_SOURCE_EXTS = (".tex", ".sty", ".cls", ".bib", ".ltx", ".def", ".cfg", ".bst", ".tikz")
_STACK_FILE_EXTS = _SOURCE_EXTS + (".clo", ".fd", ".aux", ".bbl", ".toc", ".out", ".lof", ".lot")
_EXPORT_SKIP_DIRS = {".git", "__MACOSX", "__pycache__", ".venv", ".texbin_shims"}
_EXPORT_SKIP_EXTS = {
    ".aux",
    ".bbl",
    ".blg",
    ".fdb_latexmk",
    ".fls",
    ".lof",
    ".log",
    ".lot",
    ".nav",
    ".out",
    ".snm",
    ".toc",
}

_FILE_LINE_ERR_RE = re.compile(
    r"^\s*(\.?/?[^\n:]+\.(?:tex|sty|cls|bib|ltx)):(\d+):\s*(.+)$"
)
_BANG_ERR_RE = re.compile(r"^!\s*(.+)$")
_LINE_CTX_RE = re.compile(r"^l\.(\d+)\s?(.*)$")
_WARNING_START_RE = re.compile(
    r"^(?:LaTeX|Package\s+([^\s]+)|Class\s+([^\s]+))\s+Warning:\s*(.+)$"
)
_INPUT_LINE_RE = re.compile(r"\bon input line (\d+)\.?")
_BIBTEX_ERR_RE = re.compile(r"^(.+?)---line\s+(\d+)\s+of\s+file\s+(\S+)")
_BIBTEX_OPEN_ERR_RE = re.compile(r"^(I couldn't open (?:database|style) file\s+\S+)")
_BIBTEX_WARN_RE = re.compile(r"^Warning--(.+)$")
_BIBER_SUBSYS_ERR_RE = re.compile(
    r"^ERROR\s*-\s*BibTeX subsystem:\s*(.+?\.bib)(?:_\d+\.utf8)?,\s*line\s*(\d+),\s*(.+)$"
)
_BIBER_ERR_RE = re.compile(r"^ERROR\s*-\s*(.+)$")
_TEX_BANNER_RE = re.compile(
    r"^This is (?:pdfTeX|XeTeX|LuaHBTeX|LuaTeX),\s+Version\b", re.MULTILINE
)
_DOCCLASS_RE = re.compile(r"\\documentclass\b")
_UNESCAPED_COMMENT_RE = re.compile(r"(?<!\\)%")
_CORRUPT_AUX_ERR_RE = re.compile(
    r"File ended while scanning use of \\(?:@newl@bel|@@BOOKMARK|@writefile|bibcite|Hy@)"
)
_CORRUPT_AUX_EXTS = (".aux", ".out", ".toc", ".lof", ".lot", ".nav", ".snm")


def ensure_texbin_on_path() -> bool:
    """Prepend /Library/TeX/texbin to os.environ['PATH'] if not first and check latexmk."""
    current = os.environ.get("PATH", "")
    parts = [p for p in current.split(os.pathsep) if p]
    if not parts or parts[0] != TEXBIN_PATH:
        parts = [TEXBIN_PATH] + [p for p in parts if p != TEXBIN_PATH]
        os.environ["PATH"] = os.pathsep.join(parts)
    return bool(shutil.which("latexmk"))


ensure_texbin_on_path()


@dataclass
class LatexError:
    """A structured error or warning extracted from a LaTeX or BibTeX/Biber log."""

    filepath: str
    relpath: str
    line: int
    message: str
    severity: str
    context: str = ""


@dataclass
class CompileResult:
    """Outcome of a single asynchronous latexmk build."""

    success: bool
    return_code: int
    pdf_path: Optional[str]
    log_output: str
    errors: list[LatexError]
    duration_sec: float
    compiler: str
    main_file: str


_BIBER_SHIM_LOCK = threading.Lock()
_BIBER_SHIM_CHECKED = False
_BIBER_SHIM_DIR: Optional[str] = None


def _ensure_biber_shim_dir() -> Optional[str]:
    """Return a shim dir with a thinned native biber when macOS lipo breaks universal biber.

    MacTeX 2025's universal PAR::Packer `biber` invokes `/usr/bin/lipo -extract_family`,
    which newer Apple Command Line Tools removed. Extracting the native thin slice once
    via `lipo -thin <arch>` bypasses PAR::Packer's fat-binary unpacking without touching
    system files under /Library/TeX/texbin.
    """
    global _BIBER_SHIM_CHECKED, _BIBER_SHIM_DIR
    if sys.platform != "darwin":
        return None
    with _BIBER_SHIM_LOCK:
        if _BIBER_SHIM_CHECKED:
            return _BIBER_SHIM_DIR
        _BIBER_SHIM_CHECKED = True

        src_biber = os.path.join(TEXBIN_PATH, "biber")
        lipo_bin = "/usr/bin/lipo"
        if not (os.path.isfile(src_biber) and os.path.isfile(lipo_bin)):
            return None

        arch = platform.machine()
        if arch not in ("arm64", "x86_64"):
            return None

        try:
            st = os.stat(src_biber)
        except OSError:
            return None
        sig = f"{arch}:{st.st_size}:{st.st_mtime_ns}"

        shim_dir: Optional[str] = None
        for candidate in (
            os.path.join(os.path.dirname(os.path.abspath(__file__)), ".texbin_shims"),
            os.path.join(tempfile.gettempdir(), "texa_texbin_shims"),
        ):
            try:
                os.makedirs(candidate, exist_ok=True)
                if os.access(candidate, os.W_OK | os.X_OK):
                    shim_dir = candidate
                    break
            except OSError:
                continue
        if shim_dir is None:
            return None

        dst_biber = os.path.join(shim_dir, "biber")
        sig_path = os.path.join(shim_dir, ".biber_sig")
        if os.path.isfile(dst_biber) and os.access(dst_biber, os.X_OK) and os.path.isfile(sig_path):
            try:
                with open(sig_path, "r", encoding="utf-8") as fh:
                    if fh.read().strip() == sig:
                        _BIBER_SHIM_DIR = shim_dir
                        return _BIBER_SHIM_DIR
            except OSError:
                pass

        try:
            probe = subprocess.run(
                [src_biber, "--version"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if probe.returncode == 0:
                return None
        except (OSError, subprocess.SubprocessError):
            pass

        tmp_out = f"{dst_biber}.tmp.{os.getpid()}"
        try:
            thin = subprocess.run(
                [lipo_bin, src_biber, "-thin", arch, "-output", tmp_out],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if thin.returncode == 0 and os.path.isfile(tmp_out):
                os.chmod(tmp_out, 0o755)
                os.replace(tmp_out, dst_biber)
                with open(sig_path, "w", encoding="utf-8") as fh:
                    fh.write(sig)
                _BIBER_SHIM_DIR = shim_dir
                return _BIBER_SHIM_DIR
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            if os.path.exists(tmp_out):
                try:
                    os.remove(tmp_out)
                except OSError:
                    pass
        return None


def _build_tex_env() -> dict[str, str]:
    """Construct subprocess environment guaranteed to have MacTeX first on PATH."""
    ensure_texbin_on_path()
    env = os.environ.copy()
    shim_dir = _ensure_biber_shim_dir()
    prefixes = [shim_dir, TEXBIN_PATH] if shim_dir else [TEXBIN_PATH]
    parts = [
        p for p in env.get("PATH", "").split(os.pathsep) if p and p not in prefixes
    ]
    env["PATH"] = os.pathsep.join(prefixes + parts)
    env.setdefault("max_print_line", "10000")
    env.setdefault("error_line", "254")
    env.setdefault("half_error_line", "238")
    tmp_dir = env.get("TMPDIR") or tempfile.gettempdir()
    env["TMPDIR"] = tmp_dir
    par_temp = os.path.join(tmp_dir, "texa_par")
    try:
        os.makedirs(par_temp, exist_ok=True)
        env.setdefault("PAR_GLOBAL_TEMP", par_temp)
    except OSError:
        pass

    if "TEXMFVAR" not in env:
        home_dir = os.path.expanduser("~")
        texlive_user = os.path.join(home_dir, "Library", "texlive")
        writable_target = texlive_user if os.path.exists(texlive_user) else home_dir
        if not os.access(writable_target, os.W_OK):
            fallback_texmfvar = os.path.join(tempfile.gettempdir(), "texa_texmfvar")
            os.makedirs(fallback_texmfvar, exist_ok=True)
            env["TEXMFVAR"] = fallback_texmfvar

    return env


def _terminate_process_group(proc: subprocess.Popen) -> None:
    """Cleanly terminate a latexmk subprocess and any child TeX engines."""
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except OSError:
        proc.terminate()

    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass


class LatexCompiler:
    """Asynchronous, thread-safe MacTeX latexmk build controller."""

    def __init__(self) -> None:
        self._state_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._run_seq = 0
        self._active_runs: set[int] = set()
        self._cancelled_runs: set[int] = set()
        self._current_proc: Optional[subprocess.Popen] = None

    @property
    def is_compiling(self) -> bool:
        """Return True while a compile job is queued or actively running."""
        with self._state_lock:
            return bool(self._active_runs)

    def cancel_current(self) -> None:
        """Terminate any currently executing latexmk subprocess cleanly."""
        with self._state_lock:
            self._cancelled_runs.update(self._active_runs)
            proc = self._current_proc
        if proc is not None:
            _terminate_process_group(proc)

    def compile_async(
        self,
        project_dir: str,
        main_file: str,
        compiler: str,
        on_complete: Callable[[CompileResult], None],
        on_status: Optional[Callable[[str], None]] = None,
    ) -> threading.Thread:
        """Run latexmk asynchronously from project_dir, cancelling any in-flight build."""
        if compiler not in _COMPILER_FLAGS:
            raise ValueError(
                f"Unsupported compiler {compiler!r}. Expected one of {COMPILERS}."
            )

        proj_abs = os.path.abspath(os.path.expanduser(project_dir))
        if os.path.isabs(main_file):
            main_rel = os.path.relpath(main_file, proj_abs)
        else:
            main_rel = os.path.normpath(main_file)
        if main_rel.startswith("./"):
            main_rel = main_rel[2:]

        with self._state_lock:
            self._cancelled_runs.update(self._active_runs)
            prev_proc = self._current_proc
            self._run_seq += 1
            run_id = self._run_seq
            self._active_runs.add(run_id)

        def _worker() -> None:
            start_time = time.monotonic()
            wall_start = time.time()
            result: Optional[CompileResult] = None
            superseded = False

            if prev_proc is not None:
                _terminate_process_group(prev_proc)

            try:
                with self._run_lock:
                    with self._state_lock:
                        if run_id < self._run_seq:
                            superseded = True
                            return
                        if run_id in self._cancelled_runs:
                            result = CompileResult(
                                success=False,
                                return_code=-15,
                                pdf_path=_find_compiled_pdf(proj_abs, main_rel),
                                log_output="Compilation cancelled before start.",
                                errors=[],
                                duration_sec=round(time.monotonic() - start_time, 3),
                                compiler=compiler,
                                main_file=main_rel,
                            )
                            return

                    if on_status is not None:
                        on_status(f"Compiling {main_rel} with {compiler}…")

                    result = self._execute_latexmk(
                        run_id=run_id,
                        proj_abs=proj_abs,
                        main_rel=main_rel,
                        compiler=compiler,
                        start_time=start_time,
                        wall_start=wall_start,
                    )

                    with self._state_lock:
                        if run_id < self._run_seq:
                            superseded = True
            finally:
                with self._state_lock:
                    self._active_runs.discard(run_id)
                    self._cancelled_runs.discard(run_id)

            if not superseded and result is not None:
                if on_status is not None:
                    on_status("Compiled" if result.success else "Compilation failed")
                on_complete(result)

        thread = threading.Thread(
            target=_worker,
            name=f"LatexCompiler-{run_id}",
            daemon=True,
        )
        thread.start()
        return thread

    def _execute_latexmk(
        self,
        run_id: int,
        proj_abs: str,
        main_rel: str,
        compiler: str,
        start_time: float,
        wall_start: float,
        *,
        force_rebuild: bool = False,
        cleaned_corrupt_aux: bool = False,
    ) -> CompileResult:
        """Invoke latexmk inside _run_lock and assemble CompileResult."""
        flag = _COMPILER_FLAGS[compiler]
        cmd = [
            "latexmk",
            flag,
            *(["-g"] if force_rebuild else []),
            "-interaction=nonstopmode",
            "-file-line-error",
            "-synctex=1",
            main_rel,
        ]
        env = _build_tex_env()

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=proj_abs,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            duration = round(time.monotonic() - start_time, 3)
            msg = f"latexmk executable not found on PATH ({env.get('PATH', '')}): {exc}"
            abs_main, rel_main = _resolve_error_paths(main_rel, proj_abs, main_rel)
            return CompileResult(
                success=False,
                return_code=127,
                pdf_path=_find_compiled_pdf(proj_abs, main_rel),
                log_output=msg,
                errors=[LatexError(abs_main, rel_main, 1, msg, "error")],
                duration_sec=duration,
                compiler=compiler,
                main_file=main_rel,
            )

        with self._state_lock:
            self._current_proc = proc
            already_cancelled = run_id in self._cancelled_runs or run_id < self._run_seq

        if already_cancelled:
            _terminate_process_group(proc)

        stdout_text, stderr_text = proc.communicate()
        return_code = proc.returncode

        with self._state_lock:
            if self._current_proc is proc:
                self._current_proc = None
            was_cancelled = run_id in self._cancelled_runs

        combined_stream = "\n".join(
            part for part in (stdout_text.strip(), stderr_text.strip()) if part
        )

        if (
            not was_cancelled
            and not cleaned_corrupt_aux
            and return_code != 0
            and _CORRUPT_AUX_ERR_RE.search(combined_stream)
        ):
            _remove_corrupt_aux_files(proj_abs, main_rel)
            return self._execute_latexmk(
                run_id=run_id,
                proj_abs=proj_abs,
                main_rel=main_rel,
                compiler=compiler,
                start_time=start_time,
                wall_start=time.time(),
                force_rebuild=True,
                cleaned_corrupt_aux=True,
            )

        if (
            not was_cancelled
            and not force_rebuild
            and return_code != 0
            and "gave an error in previous invocation of latexmk" in combined_stream
        ):
            return self._execute_latexmk(
                run_id=run_id,
                proj_abs=proj_abs,
                main_rel=main_rel,
                compiler=compiler,
                start_time=start_time,
                wall_start=time.time(),
                force_rebuild=True,
                cleaned_corrupt_aux=cleaned_corrupt_aux,
            )

        disk_log = _read_fresh_artifact(proj_abs, main_rel, ".log", wall_start)
        disk_blg = _read_fresh_artifact(proj_abs, main_rel, ".blg", wall_start)

        if disk_log:
            parse_source = disk_log
            if disk_blg:
                parse_source = f"{disk_log}\n{disk_blg}"
            elif "bibtex" in combined_stream.lower() or "biber" in combined_stream.lower():
                parse_source = f"{disk_log}\n{combined_stream}"
        else:
            parse_source = f"{combined_stream}\n{disk_blg}".strip() if disk_blg else combined_stream

        log_output = combined_stream
        if disk_blg and (return_code != 0 or "biber" in combined_stream.lower() or "bibtex" in combined_stream.lower()):
            log_output = (
                f"{log_output}\n\n--- Bibliography Log (.blg) ---\n{disk_blg}"
                if log_output
                else disk_blg
            )
        if disk_log and (not log_output or len(disk_log) > len(log_output)):
            if log_output:
                log_output = f"{log_output}\n\n--- TeX Transcript (.log) ---\n{disk_log}"
            else:
                log_output = disk_log

        if was_cancelled:
            log_output = f"{log_output}\n\n[Compilation cancelled]".strip()
            errors: list[LatexError] = []
        else:
            errors = parse_latex_log(parse_source, proj_abs, default_main=main_rel)
            if return_code != 0 and not any(e.severity == "error" for e in errors):
                seen = {(e.relpath, e.line, e.message) for e in errors}
                for err in parse_latex_log(
                    combined_stream, proj_abs, default_main=main_rel
                ):
                    key = (err.relpath, err.line, err.message)
                    if key not in seen:
                        seen.add(key)
                        errors.append(err)

        pdf_path = _find_compiled_pdf(proj_abs, main_rel)
        pdf_exists = pdf_path is not None
        success = (not was_cancelled) and (return_code == 0) and pdf_exists
        duration = round(time.monotonic() - start_time, 3)

        return CompileResult(
            success=success,
            return_code=return_code,
            pdf_path=pdf_path,
            log_output=log_output,
            errors=errors,
            duration_sec=duration,
            compiler=compiler,
            main_file=main_rel,
        )

    def clean_aux_async(
        self,
        project_dir: str,
        on_complete: Callable[[bool, str], None],
    ) -> threading.Thread:
        """Run `latexmk -c` asynchronously in project_dir, keeping .tex and .pdf files."""
        proj_abs = os.path.abspath(os.path.expanduser(project_dir))
        self.cancel_current()

        def _worker() -> None:
            with self._run_lock:
                env = _build_tex_env()
                try:
                    proc = subprocess.run(
                        [
                            "latexmk",
                            "-c",
                            "-e",
                            '$bibtex_use = 2; $clean_ext .= " bcf run.xml blg synctex.gz";',
                        ],
                        cwd=proj_abs,
                        env=env,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )
                    output = "\n".join(
                        p for p in (proc.stdout.strip(), proc.stderr.strip()) if p
                    )
                    ok = proc.returncode == 0
                except OSError as exc:
                    ok = False
                    output = str(exc)
            on_complete(ok, output)

        thread = threading.Thread(
            target=_worker,
            name="LatexCompiler-CleanAux",
            daemon=True,
        )
        thread.start()
        return thread


def _candidate_artifact_paths(proj_abs: str, main_rel: str, ext: str) -> list[str]:
    """Return candidate artifact paths in cwd (basename stem first, then relative stem)."""
    base_stem = os.path.splitext(os.path.basename(main_rel))[0]
    rel_stem = os.path.splitext(main_rel)[0]
    candidates = [os.path.join(proj_abs, base_stem + ext)]
    rel_candidate = os.path.join(proj_abs, rel_stem + ext)
    if rel_candidate not in candidates:
        candidates.append(rel_candidate)
    return candidates


def _remove_corrupt_aux_files(proj_abs: str, main_rel: str) -> None:
    for ext in _CORRUPT_AUX_EXTS:
        for path in _candidate_artifact_paths(proj_abs, main_rel, ext):
            if not os.path.isfile(path):
                continue
            try:
                os.remove(path)
            except OSError:
                pass


def _find_compiled_pdf(proj_abs: str, main_rel: str) -> Optional[str]:
    """Locate the compiled PDF for main_rel if it exists on disk and is non-empty."""
    for path in _candidate_artifact_paths(proj_abs, main_rel, ".pdf"):
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    return None


def _read_fresh_artifact(
    proj_abs: str, main_rel: str, ext: str, wall_start: float
) -> str:
    """Read a TeX build artifact (.log or .blg) if it exists and belongs to this run."""
    for path in _candidate_artifact_paths(proj_abs, main_rel, ext):
        if os.path.isfile(path) and os.path.getmtime(path) >= wall_start - 1.0:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read()
    return ""


def _resolve_error_paths(
    raw_path: str, proj_abs: str, default_main: str
) -> tuple[str, str]:
    """Resolve raw TeX file token into (abs_filepath, project_relpath)."""
    cleaned = raw_path.strip() or default_main
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]

    if os.path.isabs(cleaned):
        abs_candidate = os.path.normpath(cleaned)
        real_proj = os.path.realpath(proj_abs)
        real_file = os.path.realpath(abs_candidate)
        try:
            common = os.path.commonpath([real_proj, real_file])
        except ValueError:
            common = ""
        if common == real_proj:
            rel = os.path.relpath(real_file, real_proj)
            filepath = os.path.abspath(os.path.join(proj_abs, rel))
            return filepath, rel
        return abs_candidate, os.path.relpath(abs_candidate, proj_abs)

    filepath = os.path.abspath(os.path.join(proj_abs, cleaned))
    relpath = os.path.relpath(filepath, proj_abs)
    return filepath, relpath


def _looks_like_tex_file_token(token: str) -> bool:
    """Check whether a token immediately following '(' in TeX output is a file path."""
    if not token:
        return False
    if token.lower().endswith(_STACK_FILE_EXTS):
        return True
    return token.startswith(("./", "../", "/")) and "." in os.path.basename(token)


def _update_paren_stack(line: str, paren_stack: list[tuple[str, Optional[str]]]) -> None:
    """Advance the TeX open-file parenthesis stack across a single log line."""
    n = len(line)
    idx = 0
    while idx < n:
        ch = line[idx]
        if ch == "(":
            end = idx + 1
            while end < n and not line[end].isspace() and line[end] not in "()":
                end += 1
            token = line[idx + 1 : end].rstrip(",;:")
            if _looks_like_tex_file_token(token):
                paren_stack.append(("file", token))
                idx = end
                continue
            paren_stack.append(("other", None))
        elif ch == ")":
            if paren_stack:
                paren_stack.pop()
        idx += 1


def _current_source_file(
    paren_stack: list[tuple[str, Optional[str]]], proj_abs: str, default_main: str
) -> str:
    """Return the innermost active user source file from TeX's parenthesis stack."""
    real_proj = os.path.realpath(proj_abs)
    fallback_source: Optional[str] = None

    for kind, token in reversed(paren_stack):
        if kind != "file" or not token:
            continue
        lower = token.lower()
        if not lower.endswith(_SOURCE_EXTS):
            continue
        if fallback_source is None:
            fallback_source = token
        if not os.path.isabs(token):
            return token
        real_tok = os.path.realpath(token)
        try:
            if os.path.commonpath([real_proj, real_tok]) == real_proj:
                return token
        except ValueError:
            pass

    return fallback_source or default_main


def parse_latex_log(
    log_text: str,
    project_dir: str,
    default_main: str = "main.tex",
) -> list[LatexError]:
    """Parse LaTeX, BibTeX, and Biber log text into deduplicated LatexError entries."""
    if not log_text:
        return []

    proj_abs = os.path.abspath(os.path.expanduser(project_dir))

    banners = list(_TEX_BANNER_RE.finditer(log_text))
    active_text = log_text[banners[-1].start() :] if len(banners) > 1 else log_text

    lines = active_text.splitlines()
    paren_stack: list[tuple[str, Optional[str]]] = []
    results: list[LatexError] = []
    seen: set[tuple[str, int, str]] = set()

    def _record(
        raw_file: str,
        line_no: int,
        message: str,
        severity: str,
        context: str = "",
    ) -> Optional[LatexError]:
        msg_clean = " ".join(message.split())
        if not msg_clean:
            return None
        filepath, relpath = _resolve_error_paths(raw_file, proj_abs, default_main)
        safe_line = max(1, line_no)
        key = (relpath, safe_line, msg_clean)
        if key in seen:
            return None
        seen.add(key)
        entry = LatexError(
            filepath=filepath,
            relpath=relpath,
            line=safe_line,
            message=msg_clean,
            severity=severity,
            context=context.strip(),
        )
        results.append(entry)
        return entry

    def _record_non_redundant_error(
        raw_file: str, line_no: int, message: str
    ) -> Optional[LatexError]:
        if message == "Emergency stop." and any(e.severity == "error" for e in results):
            return None
        return _record(raw_file, line_no, message, "error")

    pending_bang: Optional[tuple[str, str]] = None
    pending_bang_age = 0
    last_file_line_err: Optional[LatexError] = None
    last_file_line_age = 0

    idx = 0
    total = len(lines)
    while idx < total:
        raw_line = lines[idx]
        stripped = raw_line.strip()

        ctx_match = _LINE_CTX_RE.match(stripped)
        if ctx_match:
            line_no = int(ctx_match.group(1))
            snippet = ctx_match.group(2).strip()
            if pending_bang is not None:
                bang_msg, bang_file = pending_bang
                _record(bang_file, line_no, bang_msg, "error", context=snippet)
                pending_bang = None
                pending_bang_age = 0
            elif (
                last_file_line_err is not None
                and last_file_line_age <= 5
                and last_file_line_err.line == line_no
                and not last_file_line_err.context
            ):
                last_file_line_err.context = snippet
            idx += 1
            continue

        if pending_bang is not None:
            pending_bang_age += 1
            if pending_bang_age > 8:
                bang_msg, bang_file = pending_bang
                _record_non_redundant_error(bang_file, 1, bang_msg)
                pending_bang = None
                pending_bang_age = 0

        if last_file_line_err is not None:
            last_file_line_age += 1
            if last_file_line_age > 5:
                last_file_line_err = None

        fl_match = _FILE_LINE_ERR_RE.match(raw_line)
        if fl_match:
            err_file, line_str, err_msg = fl_match.groups()
            recorded = _record_non_redundant_error(err_file, int(line_str), err_msg.strip())
            if recorded is not None:
                last_file_line_err = recorded
                last_file_line_age = 0
            idx += 1
            continue

        bang_match = _BANG_ERR_RE.match(raw_line)
        if bang_match:
            if pending_bang is not None:
                prev_msg, prev_file = pending_bang
                _record_non_redundant_error(prev_file, 1, prev_msg)
            active_file = _current_source_file(paren_stack, proj_abs, default_main)
            pending_bang = (bang_match.group(1).strip(), active_file)
            pending_bang_age = 0
            idx += 1
            continue

        bibtex_match = _BIBTEX_ERR_RE.match(stripped)
        if bibtex_match:
            bib_msg, bib_line_str, bib_file = bibtex_match.groups()
            target_file = default_main if bib_file.lower().endswith(".aux") else bib_file
            target_line = 1 if bib_file.lower().endswith(".aux") else int(bib_line_str)
            _record(target_file, target_line, f"BibTeX: {bib_msg.strip()}", "error")
            idx += 1
            continue

        bibtex_open_match = _BIBTEX_OPEN_ERR_RE.match(stripped)
        if bibtex_open_match:
            _record(default_main, 1, f"BibTeX: {bibtex_open_match.group(1)}", "error")
            idx += 1
            continue

        bibtex_warn_match = _BIBTEX_WARN_RE.match(stripped)
        if bibtex_warn_match:
            _record(default_main, 1, f"BibTeX: {bibtex_warn_match.group(1)}", "warning")
            idx += 1
            continue

        biber_sub_match = _BIBER_SUBSYS_ERR_RE.match(stripped)
        if biber_sub_match:
            bib_file, bib_line_str, bib_msg = biber_sub_match.groups()
            _record(bib_file, int(bib_line_str), f"Biber: {bib_msg.strip()}", "error")
            idx += 1
            continue

        biber_err_match = _BIBER_ERR_RE.match(stripped)
        if biber_err_match:
            _record(default_main, 1, f"Biber: {biber_err_match.group(1)}", "error")
            idx += 1
            continue

        warn_match = _WARNING_START_RE.match(raw_line)
        if warn_match:
            pkg_name = warn_match.group(1) or warn_match.group(2) or ""
            warn_parts = [warn_match.group(3).strip()]
            lookahead = idx + 1
            cont_prefix = f"({pkg_name})" if pkg_name else None
            while lookahead < min(total, idx + 4):
                next_line = lines[lookahead]
                if not next_line.strip():
                    break
                if cont_prefix and next_line.startswith(cont_prefix):
                    warn_parts.append(next_line[len(cont_prefix) :].strip())
                    lookahead += 1
                elif next_line.startswith("               "):
                    warn_parts.append(next_line.strip())
                    lookahead += 1
                else:
                    break
            full_warn = " ".join(p for p in warn_parts if p)
            line_match = _INPUT_LINE_RE.search(full_warn)
            if line_match:
                active_file = _current_source_file(paren_stack, proj_abs, default_main)
                _record(active_file, int(line_match.group(1)), full_warn, "warning")
            _update_paren_stack(raw_line, paren_stack)
            idx = lookahead
            continue

        _update_paren_stack(raw_line, paren_stack)
        idx += 1

    if pending_bang is not None:
        bang_msg, bang_file = pending_bang
        _record_non_redundant_error(bang_file, 1, bang_msg)

    return results


def _has_documentclass(tex_path: str) -> bool:
    """Check whether tex_path contains an uncommented \\documentclass declaration."""
    try:
        with open(tex_path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                code_part = _UNESCAPED_COMMENT_RE.split(line, maxsplit=1)[0]
                if _DOCCLASS_RE.search(code_part):
                    return True
    except OSError:
        return False
    return False


def detect_main_tex(project_dir: str) -> tuple[list[str], Optional[str]]:
    """Detect candidate main .tex files and pick the best compilation root."""
    proj_abs = os.path.abspath(os.path.expanduser(project_dir))
    if not os.path.isdir(proj_abs):
        return ([], None)

    root_tex = sorted(
        (
            entry
            for entry in os.listdir(proj_abs)
            if not entry.startswith(".")
            and entry.lower().endswith(".tex")
            and os.path.isfile(os.path.join(proj_abs, entry))
        ),
        key=str.lower,
    )

    if root_tex:
        scanned = root_tex
    else:
        nested: list[str] = []
        for dirpath, dirnames, filenames in os.walk(proj_abs):
            dirnames[:] = sorted(
                d
                for d in dirnames
                if not d.startswith(".") and d not in _EXPORT_SKIP_DIRS
            )
            for fname in filenames:
                if not fname.startswith(".") and fname.lower().endswith(".tex"):
                    full = os.path.join(dirpath, fname)
                    nested.append(os.path.relpath(full, proj_abs))
        scanned = sorted(nested, key=str.lower)

    if not scanned:
        return ([], None)

    docclass_files = [
        rel for rel in scanned if _has_documentclass(os.path.join(proj_abs, rel))
    ]

    main_matches = [
        rel for rel in scanned if os.path.basename(rel).lower() == "main.tex"
    ]
    exact_root_main = "main.tex" if "main.tex" in scanned else (main_matches[0] if main_matches else None)

    if exact_root_main and exact_root_main in docclass_files:
        default_main = exact_root_main
    elif docclass_files:
        default_main = docclass_files[0]
    elif exact_root_main:
        default_main = exact_root_main
    else:
        default_main = scanned[0]

    ordered: list[str] = [default_main]
    for rel in docclass_files:
        if rel not in ordered:
            ordered.append(rel)
    for rel in scanned:
        if rel not in ordered:
            ordered.append(rel)

    return (ordered, default_main)


def _resolve_projects_root(dest_root: Optional[str] = None) -> str:
    """Resolve and create the projects root directory (default ~/TexAProjects)."""
    if dest_root is not None:
        root = os.path.abspath(os.path.expanduser(dest_root))
        os.makedirs(root, exist_ok=True)
        return root

    preferred = os.path.abspath(
        os.path.expanduser(
            os.environ.get("TEXA_PROJECTS_DIR", "~/TexAProjects")
        )
    )
    try:
        os.makedirs(preferred, exist_ok=True)
        if os.path.isdir(preferred) and os.access(
            preferred, os.R_OK | os.W_OK | os.X_OK
        ):
            return preferred
    except OSError:
        pass

    fallback = os.path.join(tempfile.gettempdir(), "TexAProjects")
    os.makedirs(fallback, exist_ok=True)
    return fallback


def _sanitize_project_name(raw_name: str) -> str:
    """Sanitize a zip filename stem into a safe single directory name."""
    cleaned = re.sub(r"[/\\\x00]+", "_", raw_name).strip().strip(".")
    return cleaned or "Imported_Project"


def import_project_zip(zip_path: str, dest_root: Optional[str] = None) -> str:
    """Extract an Overleaf .zip archive safely into ~/TexAProjects/<project_name>."""
    src_zip = os.path.abspath(os.path.expanduser(zip_path))
    if not os.path.isfile(src_zip):
        raise FileNotFoundError(f"ZIP archive not found: {src_zip}")

    root_dir = _resolve_projects_root(dest_root)
    base_name = _sanitize_project_name(os.path.splitext(os.path.basename(src_zip))[0])

    target_dir = os.path.join(root_dir, base_name)
    suffix = 2
    while os.path.exists(target_dir):
        target_dir = os.path.join(root_dir, f"{base_name}_{suffix}")
        suffix += 1

    valid_entries: list[tuple[zipfile.ZipInfo, list[str], bool]] = []
    with zipfile.ZipFile(src_zip, "r") as zf:
        for info in zf.infolist():
            raw_member = info.filename.replace("\\", "/")
            while raw_member.startswith("./"):
                raw_member = raw_member[2:]

            if raw_member.startswith("/"):
                raise ValueError(f"Unsafe absolute path in ZIP archive: {info.filename}")

            parts = [p for p in raw_member.split("/") if p and p != "."]
            if not parts:
                continue
            if ".." in parts:
                raise ValueError(f"Unsafe path traversal in ZIP archive: {info.filename}")

            if "__MACOSX" in parts or parts[-1] == ".DS_Store" or parts[-1].startswith("._"):
                continue

            mode_type = (info.external_attr >> 16) & 0o170000
            if mode_type == 0o120000:
                continue

            valid_entries.append((info, parts, info.is_dir()))

        file_entries = [parts for _, parts, is_dir in valid_entries if not is_dir]
        unwrap_top = (
            bool(file_entries)
            and all(len(parts) >= 2 for parts in file_entries)
            and len({parts[0] for parts in file_entries}) == 1
        )
        wrapper_name = file_entries[0][0] if unwrap_top else None

        os.makedirs(target_dir, exist_ok=True)
        target_abs = os.path.abspath(target_dir)

        for info, parts, is_dir in valid_entries:
            rel_parts = (
                parts[1:]
                if (wrapper_name is not None and parts[0] == wrapper_name)
                else parts
            )
            if not rel_parts:
                continue

            dest_path = os.path.abspath(os.path.join(target_abs, *rel_parts))
            if os.path.commonpath([target_abs, dest_path]) != target_abs:
                shutil.rmtree(target_abs, ignore_errors=True)
                raise ValueError(f"Unsafe path escaping target folder: {info.filename}")

            if is_dir:
                os.makedirs(dest_path, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(dest_path), exist_ok=True)
                with zf.open(info, "r") as src_fh, open(dest_path, "wb") as dst_fh:
                    shutil.copyfileobj(src_fh, dst_fh)

    return target_abs


def export_project_zip(project_dir: str, target_zip_path: str) -> str:
    """Package project_dir sources and assets into an Overleaf-ready .zip archive."""
    proj_abs = os.path.abspath(os.path.expanduser(project_dir))
    if not os.path.isdir(proj_abs):
        raise FileNotFoundError(f"Project directory not found: {proj_abs}")

    target_abs = os.path.abspath(os.path.expanduser(target_zip_path))
    os.makedirs(os.path.dirname(target_abs) or ".", exist_ok=True)

    with zipfile.ZipFile(target_abs, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in os.walk(proj_abs):
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in _EXPORT_SKIP_DIRS and not d.startswith(".")
            )
            for fname in sorted(filenames):
                if fname == ".DS_Store" or fname.startswith("._"):
                    continue
                if fname.lower().endswith(".synctex.gz"):
                    continue
                _, ext = os.path.splitext(fname)
                if ext.lower() in _EXPORT_SKIP_EXTS:
                    continue
                full_path = os.path.abspath(os.path.join(dirpath, fname))
                if full_path == target_abs:
                    continue
                arcname = os.path.relpath(full_path, proj_abs).replace(os.sep, "/")
                zf.write(full_path, arcname)

    return target_abs


def export_compiled_pdf(pdf_path: str, target_pdf_path: str) -> str:
    """Copy a compiled PDF to target_pdf_path and return the destination path."""
    src_abs = os.path.abspath(os.path.expanduser(pdf_path))
    if not os.path.isfile(src_abs):
        raise FileNotFoundError(f"Compiled PDF not found: {src_abs}")

    target_abs = os.path.abspath(os.path.expanduser(target_pdf_path))
    os.makedirs(os.path.dirname(target_abs) or ".", exist_ok=True)
    if os.path.realpath(src_abs) != os.path.realpath(target_abs):
        shutil.copy2(src_abs, target_abs)
    return target_abs


def _generate_sample_diagram_png(width: int = 360, height: int = 140) -> bytes:
    """Generate a clean scientific convergence plot PNG using only Python stdlib."""
    rows: list[bytes] = []
    margin_l, margin_r, margin_t, margin_b = 34, 20, 18, 24
    plot_w = max(1, width - margin_l - margin_r)
    plot_h = max(1, height - margin_t - margin_b)

    curve_y_by_x: dict[int, int] = {}
    curve2_y_by_x: dict[int, int] = {}
    for px in range(margin_l, width - margin_r):
        t = (px - margin_l) / plot_w
        val1 = 0.85 * math.exp(-3.4 * t) + 0.08
        val2 = 0.78 * math.exp(-1.6 * t) + 0.14
        curve_y_by_x[px] = int(margin_t + (1.0 - val1) * plot_h)
        curve2_y_by_x[px] = int(margin_t + (1.0 - val2) * plot_h)

    for y in range(height):
        row = bytearray([0])
        is_outer_border = y in (0, height - 1)
        is_grid_h = (
            margin_t <= y <= height - margin_b
            and (y - margin_t) % 24 == 0
        )
        is_axis_x = y == height - margin_b

        for x in range(width):
            if is_outer_border or x in (0, width - 1):
                rgb = (203, 213, 225)
            elif x == margin_l and margin_t <= y <= height - margin_b:
                rgb = (51, 65, 85)
            elif is_axis_x and margin_l <= x <= width - margin_r:
                rgb = (51, 65, 85)
            elif x in curve_y_by_x and abs(y - curve_y_by_x[x]) <= 1:
                rgb = (19, 138, 54)
            elif x in curve2_y_by_x and abs(y - curve2_y_by_x[x]) <= 1 and (x // 4) % 2 == 0:
                rgb = (37, 99, 235)
            elif (
                is_grid_h and margin_l < x < width - margin_r
            ) or (
                margin_t < y < height - margin_b
                and margin_l < x < width - margin_r
                and (x - margin_l) % 44 == 0
            ):
                rgb = (226, 232, 240)
            elif margin_l < x < width - margin_r and margin_t < y < height - margin_b:
                rgb = (255, 255, 255)
            else:
                rgb = (248, 250, 252)
            row.extend(rgb)
        rows.append(bytes(row))

    raw_data = b"".join(rows)

    def _png_chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(raw_data, level=9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def ensure_sample_project(dest_root: Optional[str] = None) -> str:
    """Create ~/TexAProjects/Welcome_Project if absent and return its path."""
    root_dir = _resolve_projects_root(dest_root)
    project_dir = os.path.join(root_dir, "Welcome_Project")
    main_tex_path = os.path.join(project_dir, "main.tex")
    if os.path.isdir(project_dir) and os.path.isfile(main_tex_path):
        return project_dir

    for sub in ("chapters", "appendices", "bib", "figures"):
        os.makedirs(os.path.join(project_dir, sub), exist_ok=True)

    files: dict[str, str] = {
        "main.tex": r"""\documentclass[11pt,a4paper]{article}
\usepackage{iftex}
\ifPDFTeX
  \usepackage[T1]{fontenc}
  \usepackage[utf8]{inputenc}
\fi
\usepackage[margin=1in]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{booktabs}
\usepackage{graphicx}
\usepackage[hidelinks]{hyperref}

\title{\textbf{T\~exA}: Offline Scientific Typesetting on macOS}
\author{Research Computing Group}
\date{\today}

\begin{document}
\maketitle

\begin{abstract}
This sample multi-folder project demonstrates asynchronous compilation with MacTeX
\texttt{latexmk}, cross-file \verb|\input| resolution, embedded figures, mathematical
typesetting, tables, and BibTeX citations~\cite{knuth1984,lamport1994}.
\end{abstract}

\input{chapters/intro}
\input{chapters/methods}

\appendix
\input{appendices/appendixA}

\bibliographystyle{plain}
\bibliography{bib/refs}

\end{document}
""",
        "chapters/intro.tex": r"""\section{Introduction}
\label{sec:intro}

Modern technical manuscripts often span multiple subdirectories containing chapter files,
vector or raster figures, and structured bibliography databases~\cite{knuth1984}. Compiling
always from the project root guarantees that relative inclusions resolve consistently
regardless of which nested file is active in the editor.

\begin{figure}[htbp]
  \centering
  \includegraphics[width=0.78\textwidth]{figures/diagram.png}
  \caption{Empirical convergence trajectory comparing accelerated (solid green) and baseline (dashed blue) solvers.}
  \label{fig:convergence}
\end{figure}
""",
        "chapters/methods.tex": r"""\section{Formulation and Benchmarks}
\label{sec:methods}

Given a convex objective $f : \mathbb{R}^d \to \mathbb{R}$ with $L$-Lipschitz gradient,
the proximal update at iteration $k$ satisfies
\begin{equation}
  x_{k+1} = \arg\min_{x \in \mathbb{R}^d} \left\{
    \langle \nabla f(y_k), x - y_k \rangle
    + \frac{L}{2} \|x - y_k\|_2^2
    + \lambda \|x\|_1
  \right\},
  \label{eq:prox}
\end{equation}
achieving an $\mathcal{O}(1/k^2)$ rate as illustrated in Figure~\ref{fig:convergence}
and formalized in Appendix~\ref{app:proof}~\cite{lamport1994}.

\begin{table}[htbp]
  \centering
  \caption{Compilation engine benchmark summary across MacTeX 2025 backends.}
  \label{tab:engines}
  \begin{tabular}{@{}llrr@{}}
    \toprule
    Engine & Flag & Unicode Native & SyncTeX \\
    \midrule
    pdfLaTeX & \texttt{-pdf}      & 8-bit / UTF-8 & Enabled \\
    XeLaTeX  & \texttt{-xelatex}  & Native UTF-8  & Enabled \\
    LuaLaTeX & \texttt{-lualatex} & Native UTF-8  & Enabled \\
    \bottomrule
  \end{tabular}
\end{table}
""",
        "appendices/appendixA.tex": r"""\section{Convergence Bound Sketch}
\label{app:proof}

Let $F(x) = f(x) + \lambda \|x\|_1$ and $x^\star = \arg\min_x F(x)$. Combining
Equation~\eqref{eq:prox} with momentum parameter $\theta_k = \frac{2}{k + 2}$ yields
\begin{equation}
  F(x_k) - F(x^\star) \le \frac{2 L \|x_0 - x^\star\|_2^2}{(k + 1)^2}.
\end{equation}
""",
        "bib/refs.bib": r"""@book{knuth1984,
  author    = {Donald E. Knuth},
  title     = {The {\TeX}book},
  publisher = {Addison-Wesley},
  year      = {1984}
}

@book{lamport1994,
  author    = {Leslie Lamport},
  title     = {{\LaTeX}: A Document Preparation System},
  edition   = {2nd},
  publisher = {Addison-Wesley},
  year      = {1994}
}
""",
    }

    for rel_path, content in files.items():
        full_path = os.path.join(project_dir, rel_path)
        with open(full_path, "w", encoding="utf-8") as fh:
            fh.write(content)

    diagram_path = os.path.join(project_dir, "figures", "diagram.png")
    with open(diagram_path, "wb") as fh:
        fh.write(_generate_sample_diagram_png())

    return project_dir
