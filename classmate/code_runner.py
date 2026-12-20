"""Run complete Go examples from a generated note and record their real output.

Only small, self-contained `package main` examples that import safe standard
library packages are executed. The timeout is deliberately short so a generated
infinite loop cannot hang the note pipeline.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .winproc import hidden_subprocess_kwargs

GO_BLOCK = re.compile(r"```(go|golang)\s*\n(.*?)```", re.S)
GO_CHANGE_BLOCK = re.compile(r"```go-change\s*\n(.*?)```", re.S)
PACKAGE_MAIN = re.compile(r"^\s*package\s+main\b", re.M)
PRINT_CALL = re.compile(r"\b(fmt\.(?:Print|Println|Printf)|print(?:ln)?)\s*\(")
# Linkname reaches unexported runtime symbols; cgo_ directives pull in a foreign
# runtime. Neither belongs in a teaching example.
GO_DIRECTIVE = re.compile(r"//go:(?:linkname|cgo_)")

SAFE_IMPORTS = {
    "bytes", "encoding/json", "errors", "fmt", "math", "sort", "strconv", "strings", "time", "unicode",
}
MAX_OUTPUT_CHARS = 1600
# A cold `go run` can spend more than 15s compiling the standard library on a
# loaded laptop; the old limit made the test suite flaky. Infinite loops still
# stop well before a demo user would notice.
TIMEOUT_SECONDS = 30.0
# Each Go block is a separate process. Running a few in parallel removes the
# serial 5s-per-example tax without turning a lecture into a compiler storm.
GO_PARALLELISM = 3

# Only these environment variables reach `go run`. ``os.environ.copy()`` read
# simpler but handed the generated program every secret the desktop app was
# started with, including the model API key. Nothing listed here is a credential,
# and a denial in this list costs nothing because the examples never need one.
ENV_ALLOWED = {
    "PATH", "PATHEXT", "COMSPEC", "SYSTEMROOT", "WINDIR", "OS", "LANG", "LC_ALL",
    "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "PROGRAMDATA", "PROGRAMFILES", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    "GOROOT", "GOPATH", "GOMODCACHE", "GOCACHE", "GOTMPDIR", "GOPROXY", "GOSUMDB",
    "GOFLAGS", "GOOS", "GOARCH",
}
# USERPROFILE/APPDATA matter on Windows because that is where the build cache and
# the module cache live by default; without them `go run` recompiles from scratch.
ENV_PREFIXES = ("GO", "PROCESSOR_")

_TOKEN = re.compile(
    r"""
      (?P<string>"(?:[^"\\\n]|\\.)*"|`[^`]*`)
    | (?P<rune>'(?:[^'\\\n]|\\.)*')
    | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
    | (?P<punct>[^\s])
    | (?P<space>\s+)
    """,
    re.S | re.X,
)


class ImportParseError(ValueError):
    """The import clause uses a shape this parser will not guess about."""


def _strip_comments(code: str) -> str:
    """Drop // and /* */ comments without touching string or rune literals.

    Comments have to go first: ``import "os" // "fmt"`` and a commented-out
    ``import "net/http"`` both used to confuse the line-oriented regex.
    """
    out: list[str] = []
    i = 0
    n = len(code)
    while i < n:
        ch = code[i]
        if ch == "/" and i + 1 < n and code[i + 1] == "/":
            i += 2
            while i < n and code[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and code[i + 1] == "*":
            i += 2
            while i + 1 < n and not (code[i] == "*" and code[i + 1] == "/"):
                i += 1
            i += 2
            out.append("\n")
            continue
        if ch in {'"', "`", "'"}:
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                current = code[i]
                out.append(current)
                i += 1
                if current == "\\" and quote != "`" and i < n:
                    out.append(code[i])
                    i += 1
                    continue
                if current == quote:
                    break
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _tokens(code: str) -> list[tuple[str, str]]:
    return [(m.lastgroup or "", m.group(0)) for m in _TOKEN.finditer(code) if m.lastgroup != "space"]


def _unquote(literal: str) -> str:
    if literal.startswith("`"):
        return literal[1:-1]
    body = literal[1:-1]
    return body.replace('\\"', '"').replace("\\\\", "\\")


def _parse_imports(tokens: list[tuple[str, str]]) -> set[str]:
    """Read every import spec, whatever alias sits in front of it.

    Go allows ``import "os"``, ``import o "os"``, ``import . "os"``, ``import _ "os"``
    and the same four shapes inside a parenthesised block. The old regex only saw
    the first one, so an alias silently emptied the whitelist. Anything this
    parser cannot place raises instead of falling through — refusing to run is
    the only safe answer.
    """
    names: set[str] = set()
    i = 0
    n = len(tokens)
    while i < n:
        kind, value = tokens[i]
        if kind != "ident" or value != "import":
            i += 1
            continue
        i += 1
        if i < n and tokens[i][1] == "(":
            i += 1
            while True:
                if i >= n:
                    raise ImportParseError("import 块没有闭合")
                if tokens[i][1] == ")":
                    i += 1
                    break
                if tokens[i][1] == ";":
                    i += 1
                    continue
                if tokens[i][0] == "ident" or tokens[i][1] in {".", "_"}:
                    i += 1
                if i >= n or tokens[i][0] != "string":
                    raise ImportParseError(
                        f"import 块里出现无法解析的条目：{tokens[i][1] if i < n else 'EOF'}"
                    )
                names.add(_unquote(tokens[i][1]))
                i += 1
            continue
        if i < n and (tokens[i][0] == "ident" or tokens[i][1] in {".", "_"}):
            i += 1
        if i >= n or tokens[i][0] != "string":
            raise ImportParseError(f"import 后面不是字符串：{tokens[i][1] if i < n else 'EOF'}")
        names.add(_unquote(tokens[i][1]))
        i += 1
    return names


def _imports(code: str) -> set[str]:
    return _parse_imports(_tokens(_strip_comments(code)))


def _safety_check(code: str) -> tuple[bool, str]:
    """Hard sandbox requirements shared by note execution and exercise grading.

    Print-call presence is deliberately *not* here: a submission that only needs
    to compile (or whose output the grader inspects differently) must still pass
    the security/structure gate. The note renderer keeps the stricter
    :func:`_can_run` check because a block without output adds nothing to a note.
    """
    if not PACKAGE_MAIN.search(code):
        return False, "不是完整的 package main"
    directive = GO_DIRECTIVE.search(code)
    if directive:
        return False, f"包含 {directive.group(0)} 指令"
    try:
        imports = _imports(code)
    except ImportParseError as exc:
        return False, f"import 语句无法解析：{exc}"
    unsafe = sorted(name for name in imports if name not in SAFE_IMPORTS)
    if unsafe:
        return False, "包含未允许的 import：" + "、".join(unsafe)
    return True, ""


def _can_run(code: str) -> tuple[bool, str]:
    safe, reason = _safety_check(code)
    if not safe:
        return False, reason
    if not PRINT_CALL.search(code):
        return False, "没有打印语句"
    return True, ""


def _persistent_go_cache() -> Path:
    """A shared, persistent build cache so repeated examples do not recompile.

    The cache lives under the user's persistent application data directory, not
    the per-run temp dir which is wiped after every snippet; the standard-library
    and compiled-package artefacts survive across submissions and restarts.
    Resolution order:

    1. ``CLASSMATE_GO_CACHE`` environment override.
    2. ``%LOCALAPPDATA%`` / ``%APPDATA%`` on Windows (``ClassMate\\go-cache``),
       ``$HOME/.cache/classmate/go-cache`` elsewhere.
    3. The system temp directory as a last-resort fallback.
    """
    override = os.environ.get("CLASSMATE_GO_CACHE", "").strip()
    if override:
        base = Path(override)
    else:
        env_dirs: list[str] = []
        if os.name == "nt":
            env_dirs.extend([
                os.environ.get("LOCALAPPDATA", ""),
                os.environ.get("APPDATA", ""),
            ])
        env_dirs.append(os.environ.get("HOME", ""))
        home_dir = next((candidate for candidate in env_dirs if candidate and Path(candidate).is_dir()), None)
        if home_dir:
            if os.name == "nt":
                base = Path(home_dir) / "ClassMate" / "go-cache"
            else:
                base = Path(home_dir) / ".cache" / "classmate" / "go-cache"
        else:
            base = Path(tempfile.gettempdir()) / "classmate_go_cache"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _safe_env() -> dict[str, str]:
    keep: dict[str, str] = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if upper in ENV_ALLOWED or upper.startswith(ENV_PREFIXES):
            keep[key] = value
    keep["GO111MODULE"] = "off"
    # No cgo: a teaching example never needs it, and it removes the C toolchain
    # from the reachable surface.
    keep.setdefault("CGO_ENABLED", "0")
    # Reuse one persistent build cache instead of letting each `go run` rebuild
    # the standard library from an empty cache.
    keep.setdefault("GOCACHE", str(_persistent_go_cache()))
    return keep


def _remove_tree_quietly(path: Path, attempts: int = 4) -> None:
    """Remove a temp dir that a just-exited child process may still hold open.

    On Windows ``go run`` keeps a handle on the compiled binary for a moment
    after exit, so ``TemporaryDirectory.__exit__`` raises PermissionError and
    fails the whole run over a cache directory. Retry briefly, then give up:
    a leftover temp dir is cheaper than a lost note.
    """
    for attempt in range(attempts):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if attempt == attempts - 1:
                shutil.rmtree(path, ignore_errors=True)
                return
            time.sleep(0.15 * (attempt + 1))


@lru_cache(maxsize=1)
def _go_version(go: str) -> str:
    """Toolchain identity for the binary cache; one short probe per process."""
    try:
        proc = subprocess.run(
            [go, "version"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=5, **hidden_subprocess_kwargs(),
        )
        return (proc.stdout or proc.stderr or "").strip() or "unknown"
    except Exception:
        return "unknown"


def _go_bin_cache() -> Path:
    """Where compiled submission binaries are reused across submissions.

    ``go build`` still costs ~1.5s on a warm GOCACHE; running the compiled
    binary costs ~0.05s. Keeping the last few binaries keyed by code + Go
    version makes a resubmission or a retry after a judge timeout fast.
    """
    override = os.environ.get("CLASSMATE_GO_RUN_CACHE", "").strip()
    base = Path(override) if override else Path(f"{_persistent_go_cache()}-bin")
    base.mkdir(parents=True, exist_ok=True)
    return base


def _prune_bin_cache(cache: Path, keep: int = 64) -> None:
    try:
        files = sorted(
            (p for p in cache.iterdir() if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return
    for stale in files[keep:]:
        try:
            stale.unlink()
        except OSError:
            pass


def _run_go(code: str, timeout: float = TIMEOUT_SECONDS) -> tuple[int, str, str]:
    go = shutil.which("go")
    if not go:
        return 127, "", "找不到 go 命令"
    tmp = Path(tempfile.mkdtemp(prefix="classmate_go_run_"))
    local_exe = tmp / ("main.exe" if os.name == "nt" else "main")
    try:
        (tmp / "main.go").write_text(code, encoding="utf-8")
        env = _safe_env()
        cache = _go_bin_cache()
        digest = hashlib.sha256(f"{_go_version(go)}\x1f{code}".encode("utf-8")).hexdigest()
        cached_exe = cache / (f"{digest}.exe" if os.name == "nt" else digest)
        built = cached_exe.is_file()
        if built:
            local_exe = cached_exe
            try:
                os.utime(cached_exe, None)
            except OSError:
                pass
        else:
            build_timeout = max(10.0, min(float(timeout), 30.0))
            try:
                build = subprocess.run(
                    [go, "build", "-o", str(local_exe), "main.go"],
                    cwd=tmp, capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=build_timeout, env=env,
                    **hidden_subprocess_kwargs(),
                )
            except subprocess.TimeoutExpired:
                return 124, "", f"编译超时：超过 {build_timeout:g} 秒"
            if build.returncode != 0:
                return build.returncode, build.stdout or "", build.stderr or ""
            try:
                os.replace(local_exe, cached_exe)
                local_exe = cached_exe
                built = True
                _prune_bin_cache(cache)
            except OSError:
                # Another process may hold the cached binary open on Windows;
                # the freshly built local copy still runs correctly.
                pass
        try:
            proc = subprocess.run(
                [str(local_exe)],
                cwd=tmp,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=env,
                **hidden_subprocess_kwargs(),
            )
        except subprocess.TimeoutExpired:
            return 124, "", f"运行超过 {timeout:g} 秒，可能有死循环"
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    finally:
        _remove_tree_quietly(tmp)


@dataclass(frozen=True)
class SnippetRun:
    """Outcome of grading one submitted snippet, independent of note files.

    ``status`` separates student-code failures from environment/policy refusals
    so the grading layer never records "the machine has no Go" as a learner pitfall.
    """

    status: str  # ok | error | timeout | missing_go | blocked
    returncode: int | None
    stdout: str
    stderr: str
    reason: str = ""

    @property
    def failed(self) -> bool:
        return self.status in {"error", "timeout"}


def run_go_snippet(code: str, *, timeout: float = TIMEOUT_SECONDS) -> SnippetRun:
    """Compile/run one self-contained Go submission and classify the result.

    Unlike :func:`append_go_outputs`, this never mutates markdown and does not
    require a print call; it is the execution half of the exercise grader.
    """
    code = code or ""
    safe, reason = _safety_check(code)
    if not safe:
        return SnippetRun("blocked", None, "", reason)
    returncode, stdout, stderr = _run_go(code, timeout=timeout)
    if returncode == 124 and "超时" in stderr:
        return SnippetRun("timeout", returncode, stdout, stderr)
    if returncode == 127 and "找不到 go" in stderr:
        return SnippetRun("missing_go", returncode, stdout, stderr)
    status = "ok" if returncode == 0 else "error"
    return SnippetRun(status, returncode, stdout, stderr)


def append_go_outputs(note_path: str | Path) -> list[str]:
    """Insert real stdout and a terminal-style PNG after each runnable Go example.

    ``go`` blocks are the examples the lesson is teaching; ``go-change`` blocks
    are the "what if I change this" variants. Both are executed for real.
    """
    from .output_image import render_output_image

    path = Path(note_path)
    text = path.read_text(encoding="utf-8")
    warnings: list[str] = []
    blocks: list[tuple[int, int, str, str, int]] = []
    run_no = change_no = 0
    for match in GO_BLOCK.finditer(text):
        run_no += 1
        blocks.append((match.start(), match.end(), match.group(2).rstrip("\n"), "run", run_no))
    for match in GO_CHANGE_BLOCK.finditer(text):
        change_no += 1
        blocks.append((match.start(), match.end(), match.group(1).rstrip("\n"), "change", change_no))
    blocks.sort()

    figure_dir = path.parent / "figures"

    jobs: list[tuple[int, int, str, str, int]] = []
    for start, end, code, kind, number in blocks:
        runnable, reason = _can_run(code)
        if not runnable:
            continue
        label = "运行结果：" if kind == "run" else "改后运行结果："
        tail = text[end:end + 100]
        if label in tail:
            continue
        jobs.append((start, end, code, kind, number))

    if not jobs:
        path.write_text(text, encoding="utf-8")
        return warnings

    # Run each self-contained example concurrently, then insert in reverse
    # document order so earlier offsets remain valid. The jobs are independent;
    # only the text mutation has to stay ordered.
    workers = max(1, min(GO_PARALLELISM, len(jobs)))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="go-run") as pool:
        results = list(pool.map(lambda job: _run_go(job[2]), jobs))

    for (start, end, code, kind, number), (returncode, stdout, stderr) in reversed(list(zip(jobs, results))):
        label = "运行结果：" if kind == "run" else "改后运行结果："
        if returncode != 0:
            detail = (stderr or stdout).strip().splitlines()
            warnings.append(f"{'改后' if kind == 'change' else ''}示例代码未运行成功：{detail[-1][:160] if detail else '未知错误'}")
            continue
        output = stdout.strip()
        if not output:
            output = "(没有输出)"
        if len(output) > MAX_OUTPUT_CHARS:
            output = output[:MAX_OUTPUT_CHARS] + "\n…（输出过长，已截断）"
        figure_name = f"run_{number:02d}.png" if kind == "run" else f"change_run_{number:02d}.png"
        figure = figure_dir / figure_name
        try:
            render_output_image(
                output,
                figure,
                title="运行结果" if kind == "run" else "改后运行结果",
                font_size=22 if kind == "run" else 20,
                compact=(kind == "change"),
            )
            image = f"\n![]({figure.relative_to(path.parent).as_posix()})\n"
        except Exception:
            image = ""
        block = f"\n\n{label}\n\n```text\n{output}\n```\n{image}"
        text = text[:end] + block + text[end:]

    path.write_text(text, encoding="utf-8")
    return warnings
