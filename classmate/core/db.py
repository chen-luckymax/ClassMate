"""SQLite connection, transaction and backup helpers for the local core."""

from __future__ import annotations

import os
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .errors import SchemaVersionError, StorageError
from .migrations import LATEST_VERSION, apply_migrations


class Database:
    """One local SQLite database; connections are short-lived and per caller."""

    def __init__(self, path: str | Path, *, busy_timeout_ms: int = 5000, timeout: float = 5.0):
        self.path = Path(path).expanduser().resolve()
        self.busy_timeout_ms = int(busy_timeout_ms)
        self.timeout = float(timeout)

    @classmethod
    def from_settings(cls, settings: Any) -> "Database":
        return cls(Path(settings.data_dir) / "classmate.db")

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=self.timeout, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        except sqlite3.Error:
            conn.close()
            raise
        return conn

    def initialize(self) -> int:
        """Create/migrate the database and return its schema version."""
        conn = self.connect()
        try:
            return apply_migrations(conn)
        except sqlite3.Error as exc:
            raise StorageError(f"数据库初始化失败：{exc}") from exc
        finally:
            conn.close()

    def version(self) -> int:
        conn = self.connect()
        try:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])
        finally:
            conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """Read-only snapshot: several SELECTs see one consistent WAL state."""
        conn = self.connect()
        try:
            try:
                conn.execute("BEGIN")
            except sqlite3.OperationalError as exc:
                busy = self._busy_error(exc)
                if busy is not None:
                    raise busy from exc
                raise
            yield conn
        finally:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            conn.close()

    @staticmethod
    def _busy_error(exc: sqlite3.OperationalError) -> StorageError | None:
        message = str(exc).lower()
        if "locked" in message or "busy" in message:
            return StorageError("数据库繁忙，请稍后重试", code="storage_busy", status_code=503)
        return None

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Short write transaction using ``BEGIN IMMEDIATE``."""
        conn = self.connect()
        try:
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                busy = self._busy_error(exc)
                if busy is not None:
                    raise busy from exc
                raise
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException as exc:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                if isinstance(exc, sqlite3.OperationalError):
                    busy = self._busy_error(exc)
                    if busy is not None:
                        raise busy from exc
                raise
        finally:
            conn.close()

    def backup_to(self, destination: str | Path) -> Path:
        """Consistent snapshot using ``VACUUM INTO`` + atomic replace."""
        target = Path(destination).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        if temp.exists():
            temp.unlink()
        conn = self.connect()
        try:
            escaped = str(temp).replace("'", "''")
            conn.execute(f"VACUUM INTO '{escaped}'")
            os.replace(temp, target)
        except (sqlite3.Error, OSError) as exc:
            if temp.exists():
                try:
                    temp.unlink()
                except OSError:
                    pass
            raise StorageError(f"数据库备份失败：{exc}", code="backup_failed") from exc
        finally:
            conn.close()
        return target

    def backup_dir(self, directory: str | Path, *, keep: int = 5) -> Path:
        directory = Path(directory).expanduser().resolve()
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = directory / f"classmate-{stamp}.sqlite3"
        if target.exists():
            target = directory / f"classmate-{stamp}-{os.getpid()}.sqlite3"
        backup = self.backup_to(target)
        self.prune_backups(directory, keep=keep)
        return backup

    @staticmethod
    def prune_backups(directory: str | Path, *, keep: int = 5) -> list[Path]:
        directory = Path(directory).expanduser().resolve()
        if not directory.exists():
            return []
        files = sorted(
            (p for p in directory.glob("classmate-*.sqlite3") if p.is_file()),
            key=lambda p: (p.stat().st_mtime, p.name),
            reverse=True,
        )
        removed: list[Path] = []
        for old in files[max(1, int(keep)):]:
            try:
                old.unlink()
                removed.append(old)
            except OSError:
                pass
        return removed

    def validate_backup(self, source: str | Path) -> int:
        """Validate a backup snapshot without touching the live database."""
        source_path = Path(source).expanduser().resolve()
        if not source_path.is_file():
            raise StorageError("找不到备份文件", code="backup_missing")
        if source_path == self.path:
            raise StorageError("备份文件不能是当前数据库本身", code="backup_invalid")
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True, timeout=2.0)
            check = conn.execute("PRAGMA integrity_check").fetchone()
            if check is None or str(check[0]).lower() != "ok":
                raise StorageError("备份文件完整性检查失败", code="backup_corrupt")
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.Error as exc:
            raise StorageError(f"备份文件无法读取：{exc}", code="backup_corrupt") from exc
        finally:
            if conn is not None:
                conn.close()
        if version > LATEST_VERSION:
            raise SchemaVersionError(
                f"备份架构版本 v{version} 高于当前支持的 v{LATEST_VERSION}",
                details={"backup_version": version, "supported_version": LATEST_VERSION},
            )
        return version

    def restore_from(self, source: str | Path) -> Path:
        """Restore a validated backup over the live DB.

        Offline operation: stop API/desktop processes before calling.  The
        snapshot is validated first, copied beside the target, atomically
        replaced, and stale WAL/SHM sidecars are removed so old frames cannot
        replay into the restored file.
        """
        source_path = Path(source).expanduser().resolve()
        self.validate_backup(source_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(f".{self.path.name}.{os.getpid()}.restore.tmp")
        try:
            shutil.copy2(source_path, temp)
            os.replace(temp, self.path)
        except OSError as exc:
            try:
                temp.unlink()
            except OSError:
                pass
            raise StorageError(f"数据库恢复失败：{exc}") from exc
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(self.path) + suffix)
            try:
                sidecar.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass
        return self.path

    @staticmethod
    def supported_version() -> int:
        return LATEST_VERSION