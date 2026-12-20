from __future__ import annotations

import copy
import json
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx

from .config import Settings
from .core import Database, now_iso
from .core.migrations import LATEST_VERSION
from .http_utils import make_client as _make_client
from .utils import atomic_write_json, read_json


try:
    import msvcrt
except ImportError:
    msvcrt = None


try:
    import fcntl
except ImportError:
    fcntl = None


@contextmanager
def _file_lock(path: Path):
    lock_path = path.with_suffix(path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+b")
    try:
        handle.seek(0)
        if handle.read(1) == b"":
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if msvcrt is not None:
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        elif fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            handle.seek(0)
            if msvcrt is not None:
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            elif fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


DEFAULT_PROFILE: dict[str, Any] = {
    "name": "同学",
    "known_languages": ["python"],
    "current_course": {"name": "未命名课程", "total": 0, "current": 0},
    "learned_concepts": [],
    "confused_concepts": [],
    "pitfalls_hit": [],
    "style": "口语化，逐行解释，先跑再讲，不要 AI 腔",
}

# The optional local Go profile service is not always running. On Windows a
# refused connection to 127.0.0.1 can take ~2.5 seconds; doing that on every
# practice submission made grading appear stuck. After one failed connect we
# skip the HTTP probe for a minute and fall back to the local file immediately.
_PROFILE_HTTP_COOLDOWN_S = 60.0
_http_down_until: dict[str, float] = {}


def _local_http_ready(key: str) -> bool:
    return time.monotonic() >= _http_down_until.get(key, 0.0)


def _local_http_failed(key: str) -> None:
    _http_down_until[key] = time.monotonic() + _PROFILE_HTTP_COOLDOWN_S


class ProfileStore:
    def __init__(self, settings: Settings, path: str | Path | None = None):
        self.settings = settings
        # Runtime writes go to SQLite (``classmate.db``) so the desktop card and
        # the web API see the same learner.  An explicit ``path`` keeps the old
        # file-backed mode for isolated tests / tools.
        self.path = Path(path) if path else settings.root / "learner.json"
        self._file_mode = path is not None
        self.db = None if self._file_mode else Database.from_settings(settings)
        self._db_ready = False
        self._legacy_checked = False
        if self._file_mode and not self.path.exists():
            atomic_write_json(self.path, DEFAULT_PROFILE)
        self._base = settings.profile_url.rstrip("/")
        self._http_key = (
            f"file|{self.path}" if self._file_mode else f"sqlite|{self.db.path}"
        )
        # Kept for compatibility with callers that inspect/patch the old HTTP
        # breaker; SQLite is now the only source of truth.
        self._client: httpx.Client | None = None

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = _make_client(local=True, timeout=httpx.Timeout(3.0, connect=0.15))
        return self._client

    def _ensure_db(self, *, create: bool) -> bool:
        if self._file_mode or self.db is None:
            return False
        if self._db_ready:
            return True
        try:
            if not self.db.path.is_file():
                if not create:
                    return False
                self.db.initialize()
            elif self.db.version() < LATEST_VERSION:
                self.db.initialize()
            self._db_ready = True
            return True
        except Exception:
            return False

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def health(self) -> bool:
        if self._file_mode:
            return self.path.is_file()
        if not self._ensure_db(create=False):
            return False
        try:
            with self.db.read() as conn:
                conn.execute("SELECT 1 FROM learner_profile LIMIT 1").fetchone()
            return True
        except Exception:
            return False

    def _import_legacy_profile(self) -> dict[str, Any] | None:
        if self._legacy_checked:
            return None
        self._legacy_checked = True
        legacy_path = Path(self.settings.root) / "learner.json"
        if not legacy_path.is_file():
            return None
        try:
            raw = read_json(legacy_path, None)
        except Exception:
            raw = None
        if not isinstance(raw, dict):
            return None
        try:
            profile = _normalize_profile(raw)
        except (TypeError, ValueError):
            return None
        try:
            self.save(profile)
        except Exception:
            return None
        return profile

    def get(self) -> dict[str, Any]:
        if self._file_mode:
            data = read_json(self.path, DEFAULT_PROFILE)
            return data if isinstance(data, dict) else copy.deepcopy(DEFAULT_PROFILE)
        if self._ensure_db(create=False):
            try:
                with self.db.read() as conn:
                    row = conn.execute(
                        "SELECT data_json FROM learner_profile WHERE id = 1"
                    ).fetchone()
                if row is not None:
                    data = json.loads(row["data_json"] or "{}")
                    if isinstance(data, dict):
                        try:
                            return _normalize_profile(data)
                        except (TypeError, ValueError):
                            return copy.deepcopy(DEFAULT_PROFILE)
            except Exception:
                pass
        imported = self._import_legacy_profile()
        if imported is not None:
            return imported
        return copy.deepcopy(DEFAULT_PROFILE)

    def _write_profile_rows(self, conn: Any, profile: dict[str, Any], now: str) -> None:
        conn.execute(
            "INSERT INTO learner_profile (id, data_json, updated_at) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data_json=excluded.data_json, updated_at=excluded.updated_at",
            (json.dumps(profile, ensure_ascii=False), now),
        )
        concepts = list(dict.fromkeys(str(x).strip() for x in profile.get("learned_concepts", []) if str(x).strip()))
        prev_concepts = {
            str(row["name"])
            for row in conn.execute(
                "SELECT name FROM concepts WHERE source_ref IN ('profile', 'learner.json')"
            ).fetchall()
        }
        for concept in concepts:
            row = conn.execute("SELECT source_ref FROM concepts WHERE name = ?", (concept,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at, "
                    "source_ref, mastery, confidence) VALUES (?, 'learned', 0.7, 1, ?, ?, 'profile', 0.7, 0.2)",
                    (concept, now, now),
                )
            elif str(row["source_ref"] or "") in {"", "profile", "learner.json"}:
                conn.execute(
                    "UPDATE concepts SET last_at = ?, source_ref = 'profile' WHERE name = ?",
                    (now, concept),
                )
        for concept in sorted(prev_concepts - set(concepts)):
            conn.execute(
                "DELETE FROM concepts WHERE name = ? AND source_ref IN ('profile', 'learner.json') "
                "AND NOT EXISTS (SELECT 1 FROM mastery_evidence WHERE mastery_evidence.concept = concepts.name)",
                (concept,),
            )

        pitfalls = list(profile.get("pitfalls_hit", []))
        prev_pitfalls = {
            (str(row["error"]), str(row["concept"] or ""))
            for row in conn.execute(
                "SELECT error, concept FROM pitfalls WHERE source_ref IN ('profile', 'learner.json')"
            ).fetchall()
        }
        new_keys: set[tuple[str, str]] = set()
        for item in pitfalls:
            if not isinstance(item, dict) or not str(item.get("error") or "").strip():
                continue
            error = str(item.get("error") or "").strip()
            cause = str(item.get("cause") or "").strip()
            when = str(item.get("date") or "").strip() or now
            key = (error, "")
            new_keys.add(key)
            conn.execute(
                "INSERT INTO pitfalls (error, cause, concept, hit_count, first_at, last_at, source_ref) "
                "VALUES (?, ?, '', 1, ?, ?, 'profile') "
                "ON CONFLICT(error, concept) DO UPDATE SET cause=excluded.cause, last_at=excluded.last_at, "
                "source_ref=CASE WHEN pitfalls.source_ref IN ('', 'profile', 'learner.json') "
                "THEN 'profile' ELSE pitfalls.source_ref END",
                (error, cause, when, when),
            )
        for error, concept in sorted(prev_pitfalls - new_keys):
            conn.execute(
                "DELETE FROM pitfalls WHERE error = ? AND concept = ? "
                "AND source_ref IN ('profile', 'learner.json')",
                (error, concept),
            )

    def save(self, profile: dict[str, Any]) -> None:
        profile = _normalize_profile(profile)
        if self._file_mode:
            with _file_lock(self.path):
                atomic_write_json(self.path, profile)
            return
        if not self._ensure_db(create=True):
            raise RuntimeError("学习画像数据库不可用")
        now = now_iso()
        with self.db.transaction() as conn:
            self._write_profile_rows(conn, profile, now)

    def add_learned_concept(self, concept: str) -> dict[str, Any]:
        concept = (concept or "").strip()
        if not concept:
            return self.get()
        profile = self.get()
        learned = list(profile.get("learned_concepts", []))
        if concept not in learned:
            learned.append(concept)
            profile["learned_concepts"] = learned
            self.save(profile)
        return profile

    def add_pitfall(self, error: str, cause: str = "") -> dict[str, Any]:
        error = (error or "").strip()
        if not error:
            return self.get()
        cause = (cause or "").strip()
        profile = self.get()
        pitfalls = list(profile.get("pitfalls_hit", []))
        if not any(isinstance(p, dict) and p.get("error") == error for p in pitfalls):
            pitfalls.append({"error": error, "cause": cause, "date": ""})
            profile["pitfalls_hit"] = pitfalls
            self.save(profile)
        return profile


def _normalize_profile(profile: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULT_PROFILE)
    out.update(profile)
    for key in ("known_languages", "learned_concepts", "confused_concepts", "pitfalls_hit"):
        if not isinstance(out.get(key), list):
            raise ValueError(f"{key} must be a list")
    out["known_languages"] = [str(x) for x in out.get("known_languages", []) if str(x).strip()]
    out["learned_concepts"] = [str(x) for x in out.get("learned_concepts", []) if str(x).strip()]
    out["confused_concepts"] = [str(x) for x in out.get("confused_concepts", []) if str(x).strip()]
    pitfalls = []
    for item in out.get("pitfalls_hit", []):
        if isinstance(item, dict) and item.get("error"):
            pitfalls.append({"error": str(item["error"]), "cause": str(item.get("cause", "")), "date": str(item.get("date", ""))})
    out["pitfalls_hit"] = pitfalls
    if not isinstance(out.get("current_course"), dict):
        out["current_course"] = copy.deepcopy(DEFAULT_PROFILE["current_course"])
    return out


def concept_from_title(title: str) -> str:
    title = (title or "").strip()
    for prefix in ("这一节解决什么问题", "先跑起来", "逐行拆解", "会踩的坑", "试一试"):
        title = title.replace(prefix, "")
    return title.strip(" #：:0123456789.-_")[:60]


def normalize_concept(title: str, chat: Any | None = None) -> str:
    """Turn a section heading into a short concept label.

    "05:30 什么是 map" is a sentence, not a concept. Writing sentences into
    learned_concepts pollutes the profile that later drives the teacher prompt, so
    ask the text model for one noun and fall back to the stripped title on failure.
    """
    base = concept_from_title(title)
    if not base or chat is None:
        return base
    try:
        text = chat(
            [
                {
                    "role": "system",
                    "content": "把课程小节标题归一成一个知识点名词。只输出这个词，2 到 10 个字，不要标点、不要时间、不要解释。",
                },
                {"role": "user", "content": title},
            ]
        )
    except Exception:
        return base
    text = (text or "").strip().strip("`\"'“”‘’。，,：:")
    text = re.sub(r"[\r\n].*$", "", text).strip()
    if 1 <= len(text) <= 16 and " " not in text and not re.search(r"[。！？!?；;]", text):
        return text
    return base
