"""Backup + restore drill for the local SQLite core.

Creates a consistent snapshot of the live DB, validates it, restores it into a
fresh file, and compares row counts of the core tables.  The live database is
never overwritten by this script; it only reads it to produce the snapshot.

    .\\.venv\\Scripts\\python.exe scripts\\backup_check.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate.core import Database  # noqa: E402

DEFAULT_DB = ROOT / "data" / "classmate.db"
DEFAULT_OUT = ROOT / "artifacts" / "backup" / "latest"
CORE_TABLES = (
    "sources",
    "media",
    "courses",
    "course_episodes",
    "notes",
    "jobs",
    "job_stages",
    "events",
    "concepts",
    "review_items",
    "focus_sessions",
    "mastery_evidence",
    "misconceptions",
    "learner_prefs",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _counts(path: Path) -> tuple[dict[str, int], int, list[str]]:
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2.0)
    try:
        tables = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        counts: dict[str, int] = {}
        missing: list[str] = []
        for table in CORE_TABLES:
            if table in tables:
                counts[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            else:
                missing.append(table)
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()
    return counts, version, missing


def run_drill(db_path: Path, out_dir: Path) -> dict[str, Any]:
    db_path = db_path.expanduser().resolve()
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "ok": False,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "db_path": str(db_path),
        "errors": [],
    }
    if not db_path.is_file():
        report["errors"].append(f"找不到数据库：{db_path}")
        return report
    db = Database(db_path)
    backup_path = out_dir / "snapshot.sqlite3"
    restored_path = out_dir / "restored.sqlite3"
    for stale in (backup_path, restored_path):
        try:
            stale.unlink()
        except FileNotFoundError:
            pass
    try:
        db.backup_to(backup_path)
        backup_version = db.validate_backup(backup_path)
        Database(restored_path).restore_from(backup_path)
        backup_counts, _, backup_missing = _counts(backup_path)
        restored_counts, version, restored_missing = _counts(restored_path)
        if restored_missing:
            report["errors"].append("恢复库缺少核心表：" + ", ".join(restored_missing))
        if backup_counts != restored_counts:
            report["errors"].append("备份与恢复库行数不一致")
        if backup_version != version:
            report["errors"].append(f"备份与恢复库架构版本不一致：{backup_version} != {version}")
        report.update(
            {
                "ok": not report["errors"],
                "backup_path": str(backup_path),
                "restored_path": str(restored_path),
                "backup_bytes": backup_path.stat().st_size,
                "backup_sha256": _sha256(backup_path),
                "schema_version": version,
                "contains_core_tables": sorted(backup_counts),
                "missing_core_tables": backup_missing,
                "table_counts": backup_counts,
                "restored_counts": restored_counts,
            }
        )
    except Exception as exc:  # noqa: BLE001 - drill must record any failure in the report
        report["errors"].append(f"{type(exc).__name__}: {exc}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClassMate SQLite backup/restore drill")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="待备份的数据库路径")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="演练产物输出目录")
    args = parser.parse_args(argv)
    report = run_drill(args.db, args.out)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    verdict = "PASS" if report["ok"] else "FAIL"
    lines = [
        "# ClassMate 备份恢复演练",
        "",
        f"- 结果：**{verdict}**",
        f"- 源数据库：`{report.get('db_path')}`",
        f"- 架构版本：v{report.get('schema_version', '?')}",
        f"- 备份大小：{report.get('backup_bytes', 0)} 字节",
        f"- 备份 SHA-256：`{report.get('backup_sha256', '')}`",
        "",
    ]
    if report.get("table_counts"):
        lines.append("| 表 | 行数 |")
        lines.append("| --- | ---: |")
        for table, count in report["table_counts"].items():
            lines.append(f"| {table} | {count} |")
        lines.append("")
    if report.get("errors"):
        lines.append("**错误：**")
        lines.extend(f"- {item}" for item in report["errors"])
        lines.append("")
    (args.out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"backup_check {'PASS' if report['ok'] else 'FAIL'} · 报告 {args.out / 'report.md'}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())