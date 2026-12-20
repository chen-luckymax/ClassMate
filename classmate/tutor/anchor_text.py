"""Query normalization and lexical relevance for tutor anchors."""

from __future__ import annotations

import re

_QUERY_TERM_RE = re.compile(r"[A-Za-z0-9_]{1,64}|[\u4e00-\u9fff]{1,32}")
_LIKE_ESCAPE_RE = re.compile(r"([\\%_])")
_SAFE_MEDIA_RE = re.compile(r"^[A-Za-z0-9._-]{1,160}$")
_MAX_SUBTITLE_BYTES = 5 * 1024 * 1024
_ASCII_STOP = {
    "a", "an", "the", "to", "of", "in", "on", "at", "for", "and", "or", "but",
    "with", "about", "what", "how", "why", "when", "where", "who", "which",
    "this", "that", "these", "those", "it", "its", "is", "be", "are", "was",
    "were", "do", "does", "did", "can", "could", "should", "would", "i",
    "you", "we", "they", "he", "she", "me", "my", "your", "our", "please",
    "explain", "tell", "from", "by", "as", "if", "then", "than", "so", "not",
    "no", "yes", "into", "over", "under", "just", "there", "here", "some",
    "any", "all", "more", "most", "other", "such", "only", "same", "will",
    "shall", "may", "might", "must", "have", "has", "had", "am", "been",
    "being", "very", "too", "also", "work", "works", "working",
    "difference", "differences", "different", "between", "compare", "comparison",
    "mean", "means", "meaning", "example", "examples", "lecture", "lectures",
    "cover", "covers", "course", "courses", "lesson", "lessons", "video",
    "videos", "content", "contents", "topic", "topics", "question", "questions",
    "answer", "answers", "understand", "understanding", "learn", "learning",
    "study", "studying", "talk", "talks", "talking", "discuss", "discusses",
    "mention", "mentions", "teach", "teaches", "teacher", "student", "students",
    "really", "actually", "basically", "simple", "simply", "briefly", "quickly",
    "useful", "help", "helps", "advantage", "advantages", "disadvantages",
    "disadvantage", "benefit", "benefits", "drawback", "drawbacks", "pros",
    "cons", "describe", "describes", "described", "demonstrate", "demonstrates",
    "demonstrated", "summarize", "summarizes", "summarized",
    "differ", "differs", "differing", "relationship", "relationships",
    "connection", "connections", "contrast", "contrasts", "versus", "vs",
    "role", "roles", "purpose", "purposes", "compare", "compared",
}
_CJK_STOP_PHRASES = tuple(sorted({
    "这一段", "这一段里", "这段", "这里", "当前", "当前内容", "当前课程",
    "本节", "这一节", "这一", "没太听懂", "没听懂", "听不懂", "大白话", "说人话",
    "再讲一遍", "讲讲", "说说", "在说什么", "什么意思", "为什么", "为啥",
    "是什么", "什么样", "怎么样", "怎么办", "怎么避开", "有什么区别",
    "有啥区别", "区别", "太大", "太小", "太多", "太少", "太高", "太低",
    "过快", "过慢", "过大", "过小", "会怎么样", "会怎样", "会如何", "怎么",
    "怎样", "如何",
    "什么", "哪些", "哪个", "哪里", "哪儿", "可以", "能不能", "是否", "是不是",
    "有没有", "用不用", "要不要", "该不该", "会不会", "需不需要", "一下", "一些",
    "一个", "这个", "那个", "这些", "那些", "这种",
    "那种", "我们", "你们", "他们", "她们", "它们", "请问", "帮我理解", "帮我",
    "告诉我", "关于", "对于", "以及", "或者", "但是", "因为", "所以", "如果",
    "然后", "就是", "只是", "不是", "没有", "工作", "到底", "究竟", "在哪",
    "给一个最小", "一个最小", "给一个", "能照着做的例子", "能照着做", "照着做",
    "的例子", "举个例子", "举例子", "举个", "出一道检查题", "出一道", "考考我",
    "考考", "踩什么坑", "什么坑", "新手最容易踩", "新手最容易", "最容易踩",
    "先不要给答案", "不要给答案", "请结合当前课程内容", "当前课程内容",
    "请根据", "讲了什么内容", "什么内容", "讲的", "讲了", "讲了啥",
    "理解", "了解",
    "这一段我没太听懂", "这一段里新手最容易",
}, key=len, reverse=True))
_CJK_EDGE_TRIM = "的是吗呢吧啊呀哦了这那哪我你他她它用里请和与及有"
_CJK_SINGLE_STOP = set("我你他她它的了是在有和与就都也还这那哪吗呢吧啊呀哦请问帮说讲看听用把被给对为做写搞弄聊问答")

def _is_cjk(term: str) -> bool:
    return bool(term) and "\u4e00" <= term[0] <= "\u9fff"


def _content_chunks(query: str) -> tuple[list[str], list[str]]:
    """Split a query into content-bearing ASCII words and CJK phrases."""
    ascii_words: list[str] = []
    cjk_chunks: list[str] = []
    for term in _QUERY_TERM_RE.findall(query or ""):
        if _is_cjk(term):
            cleaned = term
            for phrase in _CJK_STOP_PHRASES:
                cleaned = cleaned.replace(phrase, "|")
            for chunk in cleaned.split("|"):
                chunk = chunk.strip(_CJK_EDGE_TRIM)
                if len(chunk) >= 2 or (len(chunk) == 1 and chunk not in _CJK_SINGLE_STOP):
                    cjk_chunks.append(chunk)
        else:
            word = term.lower()
            if len(word) >= 2 and word not in _ASCII_STOP:
                ascii_words.append(word)
    return ascii_words, cjk_chunks


def _fts_terms(query: str) -> list[str]:
    ascii_words, cjk_chunks = _content_chunks(query)
    terms: list[str] = [w for w in ascii_words if len(w) >= 3]
    for chunk in cjk_chunks:
        if len(chunk) >= 3:
            terms.extend(chunk[i : i + 3] for i in range(len(chunk) - 2))
    return terms[:16]


def _fts_query(query: str) -> str:
    terms = _fts_terms(query)
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)


def _like_terms(query: str) -> list[str]:
    ascii_words, cjk_chunks = _content_chunks(query)
    terms: list[str] = []
    for word in ascii_words:
        terms.append(word)
    for chunk in cjk_chunks:
        if len(chunk) >= 2:
            terms.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
        else:
            terms.append(chunk)
    clean: list[str] = []
    for term in terms:
        if term and term not in clean:
            clean.append(term)
        if len(clean) >= 16:
            break
    return clean


def has_meaningful_query(query: str) -> bool:
    """True when the question carries at least one non-stopword content term."""
    return bool(_like_terms(query))


def _singular(word: str) -> str:
    """Cheap English plural normalization for lexical grounding only."""
    word = word.lower()
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("sses", "xes", "zes", "ches", "shes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _term_in_text(term: str, lowered: str) -> bool:
    """ASCII terms match on ASCII word boundaries (incl. simple plurals)."""
    if _is_cjk(term):
        return term in lowered
    if len(term) >= 2 and term.isascii() and term.replace("_", "").isalnum():
        base = _singular(term)
        escaped = re.escape(base)
        if base.endswith("y"):
            suffix = r"(?:y|ies)"
            escaped = re.escape(base[:-1]) + suffix
        else:
            escaped += r"(?:s|es)?"
        pattern = rf"(?<![a-z0-9_]){escaped}(?![a-z0-9_])"
        return re.search(pattern, lowered) is not None
    return term in lowered


def query_relevance(query: str, text: str) -> tuple[float, bool, float]:
    """Measure how much of the question's content units the cue covers.

    Return ``(coverage, has_strong_units, strong_coverage)``. A long ASCII
    word or CJK chunk (>=3 chars) is a strong unit; short words/chunks are
    weak. A CJK chunk scores by bigram coverage; the grounding gate below
    requires full coverage, so partial matches stay conservative.
    """
    ascii_words, cjk_chunks = _content_chunks(query)
    lowered = str(text or "").lower()
    units: list[tuple[float, bool]] = []  # (hit_fraction, is_strong)
    for word in ascii_words:
        units.append((1.0 if _term_in_text(word, lowered) else 0.0, len(word) >= 3))
    for chunk in cjk_chunks:
        if len(chunk) <= 2:
            fraction = 1.0 if chunk in lowered else 0.0
            units.append((fraction, False))
        else:
            chars = list(dict.fromkeys(chunk))
            char_ratio = sum(1 for ch in chars if ch in lowered) / len(chars)
            bigrams = [chunk[i : i + 2] for i in range(len(chunk) - 1)]
            bigram_ratio = sum(1 for gram in bigrams if gram in lowered) / len(bigrams)
            # Chinese words are concatenated in the query ("模型复用线程"),
            # so word boundaries introduce bigrams missing from the cue
            # ("模型...复用...线程"). Require every content char plus at least
            # some bigram continuity; scattered single chars alone do not pass.
            fraction = 1.0 if char_ratio >= 0.999 and bigram_ratio >= 0.4 else min(char_ratio, bigram_ratio)
            units.append((fraction, True))
    if not units:
        return 0.0, False, 0.0
    coverage = sum(hit for hit, _ in units) / len(units)
    strong = [hit for hit, is_strong in units if is_strong]
    strong_coverage = sum(strong) / len(strong) if strong else 0.0
    return coverage, bool(strong), strong_coverage


def is_relevant_cue(query: str, text: str) -> bool:
    """Conservative lexical gate: every content unit must be covered.

    Instead of accepting a generic-word majority (which lets "advantages /
    disadvantages" outvote a missing topic word such as "cooking"), every
    strong content unit must match fully; for all-short queries every short
    unit must match too. This deliberately prefers saying "没找到直接证据"
    over grounding a cue that shares only classroom meta words. It is a
    grounding gate, not a semantic safety classifier; model outputs still
    need their own guard.
    """
    coverage, has_strong, strong_coverage = query_relevance(query, text)
    if has_strong:
        return strong_coverage >= 0.999
    return coverage >= 0.999
