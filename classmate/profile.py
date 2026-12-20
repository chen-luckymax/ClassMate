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
        self.path = Path(path) if path else settings.root / "learner.json"
        if not self.path.exists():
            atomic_write_json(self.path, DEFAULT_PROFILE)
        self._base = settings.profile_url.rstrip("/")
        self._http_key = f"{self._base}|{self.path}"
        # Built lazily: creating an httpx Client costs ~0.4s on Windows, and
        # when the optional local profile service is down grading skips it.
        self._client: httpx.Client | None = None

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = _make_client(local=True, timeout=httpx.Timeout(3.0, connect=0.15))
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def health(self) -> bool:
        if not _local_http_ready(self._http_key):
            return False
        try:
            resp = self._http().get(self._base + "/health")
            return resp.status_code == 200
        except httpx.HTTPError:
            _local_http_failed(self._http_key)
            return False

    def get(self) -> dict[str, Any]:
        if _local_http_ready(self._http_key):
            try:
                resp = self._http().get(self._base + "/profile")
                if resp.status_code == 200 and isinstance(resp.json(), dict):
                    return resp.json()
            except (httpx.HTTPError, ValueError):
                _local_http_failed(self._http_key)
        data = read_json(self.path, DEFAULT_PROFILE)
        return data if isinstance(data, dict) else copy.deepcopy(DEFAULT_PROFILE)

    def save(self, profile: dict[str, Any]) -> None:
        profile = _normalize_profile(profile)
        with _file_lock(self.path):
            atomic_write_json(self.path, profile)
            if not _local_http_ready(self._http_key):
                return
            try:
                resp = self._http().put(self._base + "/profile", json=profile)
                if resp.status_code not in (200, 204):
                    raise httpx.HTTPError(f"profile service returned {resp.status_code}")
            except httpx.HTTPError:
                # The file remains the source of truth when the optional Go service is down.
                _local_http_failed(self._http_key)

    def add_learned_concept(self, concept: str) -> dict[str, Any]:
        concept = (concept or "").strip()
        if concept:
            if _local_http_ready(self._http_key):
                try:
                    resp = self._http().post(self._base + "/profile/concepts", json={"concept": concept})
                    if resp.status_code == 200 and isinstance(resp.json(), dict):
                        return resp.json()
                except (httpx.HTTPError, ValueError):
                    _local_http_failed(self._http_key)
            with _file_lock(self.path):
                profile = read_json(self.path, DEFAULT_PROFILE)
                learned = profile.setdefault("learned_concepts", [])
                if concept not in learned:
                    learned.append(concept)
                atomic_write_json(self.path, profile)
            return profile
        return self.get()

    def add_pitfall(self, error: str, cause: str = "") -> dict[str, Any]:
        error = (error or "").strip()
        if error:
            if _local_http_ready(self._http_key):
                try:
                    resp = self._http().post(self._base + "/profile/pitfalls", json={"error": error, "cause": (cause or "").strip()})
                    if resp.status_code == 200 and isinstance(resp.json(), dict):
                        return resp.json()
                except (httpx.HTTPError, ValueError):
                    _local_http_failed(self._http_key)
            with _file_lock(self.path):
                profile = read_json(self.path, DEFAULT_PROFILE)
                pitfalls = profile.setdefault("pitfalls_hit", [])
                if not any(isinstance(p, dict) and p.get("error") == error for p in pitfalls):
                    pitfalls.append({"error": error, "cause": (cause or "").strip(), "date": ""})
                atomic_write_json(self.path, profile)
            return profile
        return self.get()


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
