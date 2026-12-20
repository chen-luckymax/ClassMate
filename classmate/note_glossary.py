"""Deterministic, clean glossary extraction from a generated note.

No LLM involved: inline-code terms and a small set of heading-derived Chinese
terms are collected in order of appearance, each with a ≤60-char one-sentence
explanation lifted from the note's own definition/rule sentences.
"""

from __future__ import annotations

import re
from typing import Any

_CODE_RE = re.compile(r"`([^`]+)`")
_CALL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$")
_TAG_RE = re.compile(r'^[a-z_][a-z0-9_]*:\s*".*"$')
_LOWER_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_CJK_RUN_RE = re.compile(r"[一-鿿]{2,}")
_LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.]*")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?；;]")
_LEAD_PREFIX_RE = re.compile(r"^(怎么写|什么时候用|为什么这样|改了会怎样|一句话|为什么)[:：]\s*")
_HEADING_NUM_RE = re.compile(r"^\s*\d+(?:\.\d+)*[、.．]\s*")

_GENERIC_LEADING_VERBS = (
    "把", "用", "让", "给", "向", "从", "对", "在", "将", "被", "使", "一",
    "丢掉", "拿到", "得到", "变成", "出来", "看到", "拿到", "去掉", "加上",
)
_TRAILING_VERB_CHARS = set("成去来到出掉下过着了把用让给使丢掉")
_REVIEW_MARKERS = ("易错", "练习", "复习", "小结", "总结", "复盘", "卡点", "补丁", "补充")
_STOP_PHRASES = {
    "怎么", "什么", "一个", "我们", "这样", "这里", "时候", "可以", "东西", "一般",
    "就是", "其实", "直接", "来说", "这个", "那个", "然后", "大家", "不要", "不是",
    "里面", "出来", "看到", "如果", "但是", "因为", "所以", "变成", "拿到", "得到",
    "这种", "那样", "它的", "是不是", "没有", "有的", "怎样", "如何", "为什么",
    "一句话", "时候", "可以", "怎么", "怎样", "然后", "其实", "一般", "来说",
}


_KEYWORD_WHITELIST = {
    "omitempty", "marshal", "string", "slice", "map", "chan", "defer", "func",
    "struct", "interface", "nil", "true", "false", "byte", "rune", "error",
}
_TAG_VALUE_RE = re.compile(r'^[a-z0-9_:-]*$')
_TAG_SPAN_RE = re.compile(r'^([a-z_][a-z0-9_]*):\s*"([^"]*)"$')
_NOISE_RECEIVERS = {"u", "s", "r", "m", "self", "this", "it", "me", "v", "t"}


def _code_kind(span: str) -> str:
    if _CALL_RE.match(span):
        return "call"
    if _TAG_RE.match(span):
        return "tag"
    if _LOWER_ID_RE.match(span):
        return "keyword"
    return "field"


def _accept_code_span(span: str) -> bool:
    kind = _code_kind(span)
    if kind == "call":
        receiver = span.split(".")[0]
        return receiver not in _NOISE_RECEIVERS
    if kind == "tag":
        match = _TAG_SPAN_RE.match(span)
        return bool(match and _TAG_VALUE_RE.match(match.group(2)))
    if kind == "keyword":
        return span in _KEYWORD_WHITELIST
    return False


def _sentences(markdown: str) -> list[str]:
    out: list[str] = []
    in_fence = False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        for part in _SENTENCE_SPLIT_RE.split(line):
            part = part.strip()
            if part:
                out.append(part)
    return out


def _strip_code(text: str) -> str:
    return _CODE_RE.sub(lambda m: m.group(1), text)


def _inline_code_spans(markdown: str) -> list[str]:
    """Single-backtick spans outside fenced code blocks, in appearance order."""
    spans: list[str] = []
    in_fence = False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for match in re.finditer(r"`([^`]+)`", line):
            spans.append(match.group(1).strip())
    return spans


def _clean_cjk_phrase(run: str) -> str:
    text = run
    for verb in _GENERIC_LEADING_VERBS:
        if text.startswith(verb) and len(text) > len(verb):
            text = text[len(verb):]
            break
    text = text.lstrip("里的我的了着过")
    return text


def _heading_cjk_terms(markdown: str) -> list[str]:
    """Chinese noun phrases derived from ``##`` headings only."""
    terms: list[str] = []
    seen: set[str] = set()
    for line in markdown.splitlines():
        stripped = line.strip()
        if not stripped.startswith("##"):
            continue
        heading = stripped.lstrip("# ").strip()
        if any(marker in heading for marker in _REVIEW_MARKERS):
            continue
        heading = _HEADING_NUM_RE.sub("", heading)
        heading = _CODE_RE.sub(lambda m: m.group(1), heading)
        for run in _CJK_RUN_RE.finditer(heading):
            phrase = _clean_cjk_phrase(run.group(0))
            if len(phrase) < 2 or len(phrase) > 5:
                continue
            if phrase in _STOP_PHRASES or any(stop in phrase for stop in ("怎么", "什么", "如何", "怎样")):
                continue
            if phrase[-1] in _TRAILING_VERB_CHARS:
                continue
            if phrase not in seen:
                seen.add(phrase)
                terms.append(phrase)
    return terms


def _title_mixed_term(markdown: str) -> str:
    """Mixed CJK+latin label from the H1, e.g. ``结构体 tag``."""
    for line in markdown.splitlines():
        stripped = line.strip()
        if not stripped.startswith("#"):
            continue
        heading = stripped.lstrip("# ").strip()
        heading = re.sub(r"^\d+(?:\.\d+)*[、.．]\s*", "", heading)
        cjk = "".join(_CJK_RUN_RE.findall(heading))
        latin = [m.group(0) for m in _LATIN_RE.finditer(heading)]
        if cjk and latin:
            return f"{cjk} {latin[0]}"
        return ""
    return ""


def _clean_sentence(sentence: str) -> str:
    text = _LEAD_PREFIX_RE.sub("", sentence)
    text = _strip_code(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:60]


def _explanation(term: str, sentences: list[str]) -> str:
    needle = term.lower()
    plain_sentences = [(_strip_code(sentence), sentence) for sentence in sentences]
    for plain, sentence in plain_sentences:
        if needle in plain.lower():
            return _clean_sentence(sentence)
    # Mixed labels such as "结构体 tag" rarely appear verbatim in prose: fall
    # back to the first sentence mentioning any of its meaningful tokens,
    # preferring the latin term ("tag") which carries the definition.
    tokens = [
        token.lower()
        for token in re.findall(r"[A-Za-z][A-Za-z0-9_.]*|[一-鿿]{2,}", term)
        if token.strip()
    ]
    if len(tokens) > 1:
        tokens = [token for token in tokens if not _CJK_RUN_RE.fullmatch(token)] + [
            token for token in tokens if _CJK_RUN_RE.fullmatch(token)
        ]
    for token in tokens:
        for plain, sentence in plain_sentences:
            if token in plain.lower():
                cleaned = _clean_sentence(sentence)
                if cleaned:
                    return cleaned
    return ""


def build_glossary(
    markdown: str,
    *,
    mastery_by_term: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Return ``[{term, explanation, mastery}]`` in order of appearance."""
    sentences = _sentences(markdown)
    raw_terms: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        term = term.strip()
        if not term or len(term) > 24:
            return
        key = term.lower()
        if key in seen:
            return
        seen.add(key)
        raw_terms.append(term)

    for span in _inline_code_spans(markdown):
        if _accept_code_span(span.strip()):
            add(span.strip())

    mixed = _title_mixed_term(markdown)
    if mixed:
        add(mixed)
    for term in _heading_cjk_terms(markdown):
        add(term)

    mastery_map = mastery_by_term or {}
    glossary: list[dict[str, Any]] = []
    for term in raw_terms:
        mastery = mastery_map.get(term)
        if mastery is None:
            mastery = mastery_map.get(term.lower(), 0.0)
        glossary.append(
            {
                "term": term,
                "explanation": _explanation(term, sentences),
                "mastery": float(mastery or 0.0),
            }
        )
    return glossary
