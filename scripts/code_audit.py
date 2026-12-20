"""Static health check for ClassMate: dead modules, oversized files/functions.

Run directly:
    python scripts/code_audit.py
    python scripts/code_audit.py --json

This is intentionally dependency-free (stdlib only). It is also called by
``scripts/self_check.py`` as a regression gate.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".venv", "__pycache__", "data", "artifacts", "build", "dist", "node_modules"}
APP_ROOTS = ("ui.app", "classmate.__main__", "classmate.cli", "classmate.api_fast.app", "classmate.api_fast.__main__")
WARN_FILE_LINES = 800
FAIL_FILE_LINES = 1500
WARN_FUNC_LINES = 120
FAIL_FUNC_LINES = 200
WEB_LIMITS = {
    "page": 180,
    "component": 150,
    "hook": 160,
    "service": 350,
    "css": 350,
}
_RAW_FETCH_RE = re.compile(r"\b(?:fetch|EventSource)\s*\(|\baxios\b")


def _audit_web(root: Path) -> dict[str, Any]:
    """Frontend layering budgets from docs/ENGINEERING.md §2.1/§4.1."""
    src = root / "web" / "src"
    if not src.is_dir():
        return {"ok": True, "files": 0, "lines": 0, "errors": [], "warnings": []}
    errors: list[str] = []
    warnings: list[str] = []
    files = 0
    total_lines = 0
    for path in sorted(src.rglob("*")):
        if not path.is_file() or path.suffix not in {".ts", ".tsx", ".css"}:
            continue
        rel = path.relative_to(root).as_posix()
        if "/shared/api/generated/" in rel or path.name == "vite-env.d.ts":
            continue
        files += 1
        lines = len(path.read_text(encoding="utf-8-sig").splitlines())
        total_lines += lines
        if path.suffix == ".css":
            limit = WEB_LIMITS["css"]
            kind = "css"
        elif "/hooks/" in rel or path.name.startswith("use") and "/app/" in rel:
            limit = WEB_LIMITS["hook"]
            kind = "hook"
        elif "/pages/" in rel or rel.endswith("/app/App.tsx"):
            limit = WEB_LIMITS["page"]
            kind = "page"
        elif "/components/" in rel or "/app/" in rel:
            limit = WEB_LIMITS["component"]
            kind = "component"
        elif "/services/" in rel:
            limit = WEB_LIMITS["service"]
            kind = "service"
        else:
            continue
        if lines > limit:
            errors.append(f"{rel} {lines} 行，超过前端 {kind} 上限 {limit}")
        if path.suffix in {".ts", ".tsx"} and not rel.startswith("web/src/shared/api/"):
            source = path.read_text(encoding="utf-8-sig")
            if _RAW_FETCH_RE.search(source):
                errors.append(f"{rel} 在 gateway 外直接发起请求（fetch/axios/EventSource）")
    return {"ok": not errors, "files": files, "lines": total_lines, "errors": errors, "warnings": warnings}


def _module_name(path: Path, root: Path) -> str:
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _iter_py(root: Path) -> list[Path]:
    result: list[Path] = []
    for path in root.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        result.append(path)
    return sorted(result)


def _resolve_imports(path: Path, module: str, tree: ast.AST, known: set[str]) -> tuple[set[str], list[str]]:
    refs: set[str] = set()
    problems: list[str] = []
    is_package = path.name == "__init__.py"
    package = module if is_package else module.rsplit(".", 1)[0] if "." in module else ""

    def add(name: str) -> None:
        name = name.strip(".")
        if not name:
            return
        if name in known:
            refs.add(name)
            return
        # ``from .desktop_runs import X`` might reference a symbol, not a module.
        # Only flag absolute ``classmate.*``/``ui.*`` imports that miss.
        if name.startswith(("classmate.", "ui.")):
            problems.append(f"{path.relative_to(ROOT)}: 找不到内部模块 {name}")
            return
        # Try parent module for ``from classmate import x`` -> classmate.x.
        if "." in name:
            parent = name.rsplit(".", 1)[0]
            if parent in known:
                refs.add(parent)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = package.split(".") if package else []
                up = node.level - 1
                if up > len(base_parts):
                    continue
                base_parts = base_parts[: len(base_parts) - up] if up else base_parts
                base = ".".join([p for p in base_parts if p] + ([node.module] if node.module else []))
                if base:
                    add(base)
                for alias in node.names:
                    candidate = f"{base}.{alias.name}" if base else alias.name
                    if candidate in known:
                        refs.add(candidate)
            else:
                base = node.module or ""
                if base.startswith(("classmate", "ui")):
                    add(base)
                    for alias in node.names:
                        candidate = f"{base}.{alias.name}"
                        if candidate in known:
                            refs.add(candidate)
    return refs, problems


def audit(root: Path = ROOT) -> dict[str, Any]:
    root = Path(root)
    files = _iter_py(root)
    modules: dict[str, Path] = {}
    parse_errors: list[str] = []
    duplicate_defs: list[str] = []
    line_counts: dict[str, int] = {}
    long_functions: list[dict[str, Any]] = []
    imports: dict[str, set[str]] = {}
    import_problems: list[str] = []

    for path in files:
        module = _module_name(path, root)
        modules[module] = path
    known = set(modules)

    for path in files:
        source = path.read_text(encoding="utf-8-sig")
        module = _module_name(path, root)
        rel = str(path.relative_to(root))
        line_counts[rel] = len(source.splitlines())
        try:
            tree = ast.parse(source, filename=rel)
        except SyntaxError as exc:
            parse_errors.append(f"{rel}:{exc.lineno}: {exc.msg}")
            continue
        seen_top: set[str] = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name in seen_top and not node.name.startswith("__"):
                    duplicate_defs.append(f"{rel}: 顶层定义重复 {node.name}")
                seen_top.add(node.name)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = getattr(node, "end_lineno", node.lineno) or node.lineno
                length = end - node.lineno + 1
                if length >= WARN_FUNC_LINES:
                    long_functions.append(
                        {"file": rel, "name": node.name, "line": node.lineno, "length": length}
                    )
        refs, problems = _resolve_imports(path, module, tree, known)
        imports[module] = refs
        import_problems.extend(problems)

    # Reachable from real entry points.
    reachable: set[str] = set()
    queue: deque[str] = deque()
    for root_mod in APP_ROOTS:
        if root_mod in known and root_mod not in reachable:
            reachable.add(root_mod)
            queue.append(root_mod)
    while queue:
        current = queue.popleft()
        for target in sorted(imports.get(current, set())):
            if target not in reachable:
                reachable.add(target)
                queue.append(target)
    # Importing a submodule also executes its parent package.
    for mod in list(reachable):
        parts = mod.split(".")
        for i in range(1, len(parts)):
            parent = ".".join(parts[:i])
            if parent in known:
                reachable.add(parent)

    # Tests also count as consumers: legacy but tested backend modules stay.
    test_consumed: set[str] = set()
    for module, path in modules.items():
        rel = str(path.relative_to(root))
        if rel.startswith("tests"):
            for target in imports.get(module, set()):
                test_consumed.add(target)

    app_modules = {
        mod for mod in modules
        if mod == "classmate" or mod.startswith(("classmate.", "ui."))
    }
    unreachable = sorted(
        mod
        for mod in app_modules
        if mod not in reachable
        and mod not in test_consumed
        and not mod.endswith("__init__")
    )

    large_files = [
        {"file": rel, "lines": count}
        for rel, count in sorted(line_counts.items(), key=lambda item: item[1], reverse=True)
        if count >= WARN_FILE_LINES
    ]
    long_functions.sort(key=lambda item: item["length"], reverse=True)

    errors: list[str] = []
    errors.extend(parse_errors)
    errors.extend(import_problems)
    errors.extend(duplicate_defs)
    web = _audit_web(root)
    errors.extend(web["errors"])
    if unreachable:
        errors.append("发现未接入任何入口/测试的死模块：" + ", ".join(unreachable))
    for item in large_files:
        if item["lines"] >= FAIL_FILE_LINES:
            errors.append(f"{item['file']} 行数 {item['lines']} 超过上限 {FAIL_FILE_LINES}")
    for item in long_functions:
        if item["length"] >= FAIL_FUNC_LINES:
            errors.append(f"{item['file']}:{item['line']} {item['name']} 长度 {item['length']} 超过 {FAIL_FUNC_LINES}")

    warnings: list[str] = []
    for item in large_files:
        if WARN_FILE_LINES <= item["lines"] < FAIL_FILE_LINES:
            warnings.append(f"{item['file']} {item['lines']} 行（建议后续继续拆分）")
    for item in long_functions:
        if WARN_FUNC_LINES <= item["length"] < FAIL_FUNC_LINES:
            warnings.append(f"{item['file']}:{item['line']} {item['name']} {item['length']} 行")

    return {
        "ok": not errors,
        "files": len(files),
        "lines": sum(line_counts.values()),
        "modules": len(modules),
        "reachable_modules": len(reachable & app_modules),
        "unreachable": unreachable,
        "parse_errors": parse_errors,
        "import_problems": import_problems,
        "duplicate_defs": duplicate_defs,
        "large_files": large_files,
        "long_functions": long_functions,
        "warnings": warnings,
        "errors": errors,
        "frontend": web,
        "top_files": [
            {"file": rel, "lines": count}
            for rel, count in sorted(line_counts.items(), key=lambda item: item[1], reverse=True)[:10]
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClassMate static code health audit")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args(argv)
    report = audit(ROOT)
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report["ok"] else 1
    print(f"ClassMate 代码体检：{report['files']} 个 Python 文件，共 {report['lines']} 行，{report['modules']} 个模块")
    frontend = report.get("frontend") or {}
    print(
        f"前端体检：{frontend.get('files', 0)} 个源码/样式文件，共 {frontend.get('lines', 0)} 行，"
        f"越界 {len(frontend.get('errors') or [])} 项"
    )
    print(f"入口可达模块：{report['reachable_modules']}；死模块：{len(report['unreachable'])}")
    print("最大文件：")
    for item in report["top_files"]:
        print(f"  {item['lines']:>5}  {item['file']}")
    if report["warnings"]:
        print("提醒（未阻塞）：")
        for warning in report["warnings"]:
            print(f"  - {warning}")
    if report["errors"]:
        print("错误：")
        for error in report["errors"]:
            print(f"  - {error}")
    print("结果：" + ("PASS" if report["ok"] else "FAIL"))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())