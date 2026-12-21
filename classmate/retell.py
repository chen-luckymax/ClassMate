"""Feynman retelling: one question at a time, judge first, then ask next.

Pure logic (no SQLite / FastAPI imports): three stages (what → example/why →
misconception/edge), deterministic fallback judge, optional model judge with
strict single-question sanitising. ``RetellStore`` in ``retell_store.py``
persists sessions and records learner evidence.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

STAGES: tuple[str, ...] = ("explain", "example", "edge")
TOTAL_STEPS = len(STAGES)
MAX_ATTEMPTS_PER_STAGE = 2
MAX_TURNS = 6
_MIN_LEN = {"explain": 10, "example": 12, "edge": 8}
_MARKERS: dict[str, re.Pattern[str]] = {
    "explain": re.compile(r"(就是|意思是|用来|解决|让|把|通过|相当于|简单说|说白了|也就是|可以理解)"),
    "example": re.compile(r"(比如|例如|打个比方|就像|好比|相当于|生活里|拿.+来说|因为|所以|导致|才能)"),
    "edge": re.compile(r"(如果|但是|不过|除非|条件|变化|边界|不一定|容易|错|坑|注意|区别|例外|反过来|换个)"),
}
_PUNCT_RE = re.compile(r"[\s，。！？、；：,.!?;:\"'“”‘’（）()\[\]【】《》<>—\-_/\\|]+")
_EN_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{1,}")
_CN_CHUNK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


@dataclass(frozen=True)
class Evaluation:
    verdict: str
    score: int
    feedback: str
    next_question: str = ""


def _clean(text: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _normalise(text: str) -> str:
    return _PUNCT_RE.sub("", text or "").lower()


def _bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return {text} if text else set()
    return {text[i : i + 2] for i in range(len(text) - 1)}


def _concept_tokens(concept: str) -> list[str]:
    raw = concept.strip()
    tokens = [raw] if raw else []
    tokens += _EN_TOKEN_RE.findall(raw)
    tokens += _CN_CHUNK_RE.findall(raw)
    seen: set[str] = set()
    out: list[str] = []
    for token in tokens:
        low = token.lower()
        if len(low) >= 2 and low not in seen:
            seen.add(low)
            out.append(low)
    return out


def stage_question(stage: int, concept: str, *, retry: bool = False) -> str:
    topic = concept.strip() or "刚才这段"
    idx = max(0, min(TOTAL_STEPS - 1, int(stage)))
    if not retry:
        templates = (
            f"合上刚才的讲解，用你自己的话讲讲「{topic}」是什么、解决什么问题？",
            f"能举一个你自己的例子，或者说说「{topic}」为什么成立吗？",
            f"「{topic}」最容易学错的地方在哪里？",
        )
    else:
        templates = (
            f"再试一次：如果只让你用一句话说，「{topic}」到底是干什么的？",
            f"换个更小的：你生活里哪件事有点像「{topic}」？",
            f"想想看：哪一步条件变了，「{topic}」就不成立了？",
        )
    return templates[idx]


def single_question(text: str, fallback: str) -> str:
    """Keep exactly one question sentence (one question mark) for the learner."""
    cleaned = _clean(text, 240)
    if not cleaned:
        return fallback
    match = re.search(r"[^。！!？?\n]*[？?]", cleaned)
    if match:
        question = match.group(0).strip()
    else:
        question = cleaned.strip("。！!？?；;，, ")
        question = question.split("。")[-1].strip() or fallback.strip("？?")
    question = question.split("？")[0].split("?")[0].strip()
    question = _clean(question, 120).rstrip("，,；;：:")
    if not question:
        question = fallback.rstrip("？?")
    return question + "？"


def _feedback(stage: str, verdict: str, answer_len: int, topic_hit: bool, marker_hit: bool, copied: bool, topic: str) -> str:
    if verdict == "pass":
        if stage == "explain":
            return f"好，你抓住了「{topic}」的核心，而且用的是自己的话。"
        if stage == "example":
            return "这个例子能把道理讲通，说明你不是在背句子。"
        return "连容易踩的坑都想到了，这部分你是真讲清楚了。"
    if copied:
        return "这句和原讲解太像了，更像是照着念；换成你自己的说法再讲一遍。"
    if answer_len < _MIN_LEN[stage]:
        return "这句还太短，只说了结论，还没开始解释。"
    if stage == "explain":
        if not topic_hit:
            return f"还没点到「{topic}」本身，先把你要讲的对象说清楚。"
        if not marker_hit:
            return "方向有了，但还缺一句“它到底干什么用”的说明。"
        return "说到一半了，再补一句它解决什么问题就完整了。"
    if stage == "example":
        if not marker_hit:
            return "道理还没落地，少了例子或“为什么成立”的原因。"
        return "例子有了，再把它和「" + topic + "」的关系说透一点。"
    if not marker_hit:
        return "还没提到条件变化或容易错的地方，再想一步。"
    return "想到了一部分，再具体说说是哪一步容易出错。"


def evaluate_answer(stage: str, answer: str, concept: str, source_text: str = "") -> Evaluation:
    """Deterministic Feynman judge used offline or when the model is unavailable."""
    stage = stage if stage in STAGES else "explain"
    topic = concept.strip() or "刚才这段"
    raw = _clean(answer, 4000)
    norm = _normalise(raw)
    answer_len = len(norm)
    topic_tokens = _concept_tokens(concept)
    source_norm = _normalise(source_text)[:4000]
    source_bg = _bigrams(source_norm)
    ans_bg = _bigrams(norm)
    overlap = len(ans_bg & source_bg) / max(1, len(ans_bg))
    topic_hit = bool(topic_tokens and any(token in norm for token in topic_tokens)) or (overlap >= 0.22)
    marker_hit = bool(_MARKERS[stage].search(raw))
    copied = answer_len >= 24 and overlap >= 0.72
    if stage == "explain":
        score = 10 if answer_len < 4 else 35
        if answer_len >= _MIN_LEN["explain"]:
            score += 15
        score += 22 if topic_hit else 0
        score += 18 if marker_hit else 0
        score += 10 if answer_len >= 30 else 0
        if copied:
            score = min(score, 45)
    elif stage == "example":
        score = 15 if answer_len < 6 else 35
        if answer_len >= _MIN_LEN["example"]:
            score += 10
        score += 35 if marker_hit else 0
        score += 12 if topic_hit else 0
        score += 8 if answer_len >= 30 else 0
    else:
        score = 15 if answer_len < 4 else 32
        if answer_len >= _MIN_LEN["edge"]:
            score += 8
        score += 38 if marker_hit else 0
        score += 12 if topic_hit else 0
        score += 10 if answer_len >= 28 else 0
    score = int(max(0, min(100, score)))
    verdict = "pass" if score >= 70 else "partial" if score >= 40 else "fail"
    feedback = _feedback(stage, verdict, answer_len, topic_hit, marker_hit, copied, topic)
    return Evaluation(verdict=verdict, score=score, feedback=feedback)


_MODEL_PROMPT = """你是课伴的费曼复述教练。学生在学「{concept}」。
原讲解（只能参考，不要整段念给学生）：
{source}
当前阶段：{stage}（explain=用自己的话讲是什么；example=举自己的例子/说为什么；edge=说易错点或条件变化）
此前复述：
{history}
学生这次的回答：
{answer}
请只输出一个 JSON 对象，字段：verdict("pass"|"partial"|"fail")、score(0-100)、feedback(1-2句，先指出这次回答具体好/缺什么)、next_question(只问一个问题的问句，最多一个问号；若已讲清可为空)。
规则：一次只问一个问题；不要替学生回答；不要一次抛多个问号；反馈要有针对性，不要空夸。"""


def _parse_model_output(text: str, fallback_question: str) -> tuple[str, int, str, str] | None:
    raw = str(text or "").strip()
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in {"pass", "partial", "fail"}:
        return None
    try:
        score = int(round(float(data.get("score", 0))))
    except (TypeError, ValueError):
        score = 0
    score = max(0, min(100, score))
    if verdict == "pass" and score < 70:
        score = 70
    feedback = _clean(data.get("feedback"), 240) or "我听到了，再往下讲一点。"
    question = single_question(str(data.get("next_question") or ""), fallback_question)
    return verdict, score, feedback, question


def model_evaluate(
    generator: Callable[[str], str] | None,
    *,
    stage: str,
    answer: str,
    concept: str,
    source_text: str,
    history: list[dict[str, Any]],
    fallback_question: str,
) -> Evaluation | None:
    """Ask the configured model for a structured judgement; None → fallback."""
    if generator is None:
        return None
    history_text = "\n".join(
        f"- Q{t.get('question', '')} A{t.get('answer', '')} → {t.get('verdict', '')}"
        for t in history[-4:]
    ) or "（第一轮）"
    prompt = _MODEL_PROMPT.format(
        concept=concept or "刚才这段",
        source=_clean(source_text, 2400) or "（没有原讲解，按概念常识判断）",
        stage=stage,
        history=history_text,
        answer=_clean(answer, 2000),
    )
    try:
        raw = generator(prompt)
    except Exception:
        return None
    parsed = _parse_model_output(raw, fallback_question)
    if parsed is None:
        return None
    verdict, score, feedback, question = parsed
    return Evaluation(verdict=verdict, score=score, feedback=feedback, next_question=question)