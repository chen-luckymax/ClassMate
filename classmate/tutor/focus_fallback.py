"""P6-C: deterministic, pure-Python explanations for a circled snippet fallback.

Both the model-missing and model-failure paths delegate here. The fallback must
describe what the visible line actually says — comment, names, statement kind,
condition — instead of reciting a methodology lecture such as "把符号逐个拆开
看". When the surrounding context is absent it says so plainly and does not
invent behavior the snippet cannot support.

The module has no Qt, database or network side effects; length enforcement for
the answer is applied by the service through :func:`focus_flow.trim_to_contract`.
"""

from __future__ import annotations

import re
from typing import Any

from .focus_flow import guess_focus_kind, trim_to_contract
from .prompting import sanitize_evidence_text

_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT_RE = re.compile(r"^\s*(.*?)(//|#)\s*(.*)$")
_IDENT_RE = re.compile(r"[A-Za-z_]\w*")
_CODE_CUE_RE = re.compile(
    r"[{}();=]|:=|->|=>|//|#|\b(?:func|def|fn|function|var|let|const|mut|return|if|else|"
    r"for|while|range|package|import|struct|interface|chan|map|class|new|print)\b",
    re.IGNORECASE,
)
_KEYWORDS = {
    "func", "def", "fn", "function", "var", "let", "const", "mut", "int", "float",
    "str", "string", "bool", "return", "if", "else", "for", "while", "range",
    "package", "import", "true", "false", "nil", "null", "new", "go", "chan",
    "map", "struct", "interface", "class", "public", "private", "static", "void",
    "double", "char", "self", "this", "in", "of", "and", "or", "not",
}


def _parse_comment(code: str) -> tuple[str, str, str]:
    """Split ``code`` into ``(code_part, comment_marker, comment_text)``.

    Handles ``/* ... */`` block comments and ``//`` / ``#`` line comments.
    """
    block = _BLOCK_COMMENT_RE.search(code)
    if block:
        comment = block.group(0).strip("/* ").strip()
        rest = (code[: block.start()] + code[block.end() :]).strip()
        return rest, "/* */", comment
    match = _LINE_COMMENT_RE.match(code)
    if match:
        return match.group(1).strip(), match.group(2), match.group(3).strip()
    return code.strip(), "", ""


def _identifiers(code: str) -> list[str]:
    parts = [part for part in _IDENT_RE.findall(code) if part not in _KEYWORDS and part != "_"]
    return list(dict.fromkeys(parts))


def _detect_statement(code: str) -> str:
    s = code.strip()
    if not s:
        return "empty"
    if re.match(r"^(func|def|fn|function)\b", s):
        return "function_def"
    if re.match(r"^(var|let|const|mut)\b", s) or re.match(r"^[A-Za-z_]\w*\s*(:=|=)", s):
        return "assignment"
    if re.match(r"^if\b", s):
        return "if"
    if re.match(r"^(for|while)\b", s):
        return "loop"
    if re.match(r"^return\b", s):
        return "return"
    if re.match(r"^(else|switch|case|break|continue)\b", s):
        return "control"
    if re.search(r"[A-Za-z_]\w*\s*\(", s):
        return "call"
    if _IDENT_RE.fullmatch(s):
        return "variable"
    return "text"


def _intent(question: str) -> str:
    if "为什么" in question:
        return "why"
    if "怎么读" in question or "什么意思" in question or "含义" in question:
        return "read"
    return "what"


def _comment_clause(marker: str, comment: str) -> str:
    if not comment:
        return ""
    parts = [f"注释“{comment}”写明了它的含义"]
    if marker:
        parts.append(f"`{marker}` 后是注释，不参与执行")
    return "；".join(parts)


def _join(clauses: list[str]) -> str:
    return "。".join(part.rstrip("。！？!?") for part in clauses if part)


def _split_condition(code: str) -> str:
    body = re.sub(r"^if\b", "", code.strip(), flags=re.IGNORECASE).strip()
    return re.split(r"[{(]", body, maxsplit=1)[0].strip()


def _range_target(code: str) -> str:
    match = re.search(r"range\s+([A-Za-z_]\w*)", code, re.IGNORECASE)
    return match.group(1) if match else ""


def _explain_code(question: str, code: str, marker: str, comment: str) -> str:
    kind = _detect_statement(code)
    names = _identifiers(code)
    intent = _intent(question)
    comment_clause = _comment_clause(marker, comment)
    context_note = "只看到这一行，不能确定完整上下文"

    if kind == "empty":
        return f"这段只有注释：{comment_clause or '没有可执行的代码'}"

    if kind == "variable":
        name = names[0]
        parts = [f"`{name}` 是变量名"]
        if comment:
            parts[-1] += f"，注释“{comment}”说明它用来表示{comment}"
        if marker:
            parts.append(f"`{marker}` 后是注释，不参与执行")
        return "；".join(parts)

    if kind == "function_def":
        name = names[0] if names else "这个函数"
        params = "、".join(names[1:]) if len(names) > 1 else "参数"
        return _join([f"这是函数 `{name}`，把 {params} 传入后处理", comment_clause, context_note])

    if kind == "assignment":
        name = names[0] if names else "这个变量"
        rhs = re.split(r":?=", code, maxsplit=1)[-1].strip()
        rhs = rhs[:24] if rhs else "右边表达式"
        return _join([f"`{name}` 在这一行被赋值，右边 `{rhs}` 给出它的取值", comment_clause])

    if kind == "if":
        cond = _split_condition(code)
        if intent == "why":
            return _join([f"这里靠条件 `{cond}` 判断是否进入分支，看不到不成立时的处理", comment_clause, context_note])
        return _join([f"条件判断：当 `{cond}` 成立时才走这个分支", comment_clause, context_note])

    if kind == "loop":
        target = _range_target(code) or (names[-1] if names else "集合")
        return _join([f"循环：遍历 `{target}` 里的每一项，逐次处理", comment_clause, context_note])

    if kind == "return":
        expr = re.sub(r"^return\b", "", code.strip(), flags=re.IGNORECASE).strip()
        return _join([f"`return` 把表达式 `{expr}` 的结果作为返回值", comment_clause])

    if kind == "call":
        call_match = re.search(r"([A-Za-z_]\w*)\s*\(", code)
        name = call_match.group(1) if call_match else (names[0] if names else "这个调用")
        return _join([f"这里调用 `{name}`(...)，括号里是传入的参数", comment_clause, context_note])

    return _join([f"这一行涉及 {('、'.join(names) or '若干符号')}", comment_clause, context_note])


_TEXT_CONNECTIVES: tuple[tuple[str, str], ...] = (
    ("因为", "因果关系：前半句是原因，后半句是结果"),
    ("由于", "因果关系：前半句是原因，后半句是结果"),
    ("如果", "条件关系：前半句提出条件，后半句说明条件成立时的结果"),
    ("假如", "条件关系：前半句提出条件，后半句说明条件成立时的结果"),
    ("但是", "转折关系：后半句与前半句意思相反或补充限制"),
    ("不过", "转折关系：后半句与前半句意思相反或补充限制"),
    ("然而", "转折关系：后半句与前半句意思相反或补充限制"),
    ("也就是说", "解释关系：后半句是在换一种说法解释前半句"),
    ("换句话说", "解释关系：后半句是在换一种说法解释前半句"),
)

_TEXT_STOPWORDS = (
    "也就是说", "换句话说", "用来", "就是", "表示", "说明", "可以", "需要", "能够",
    "我们", "你们", "他们", "这个", "那个", "这些", "那些", "然后", "所以", "因为",
    "如果", "但是", "不过", "而且", "以及", "或者", "还是", "一个", "一种",
    "是", "的", "了", "和", "与", "在", "把", "被", "对", "就", "也", "都", "要",
    "会", "能", "用", "加", "由", "里", "中", "上", "下", "而", "并", "很", "更",
)


def _text_clauses(text: str) -> list[str]:
    parts = re.split(r"[，,；;。！？!?\n]+", text.strip())
    return [part.strip() for part in parts if part.strip()]


def _text_keywords(text: str) -> list[str]:
    """Pull readable content words out of a sentence without external NLP deps."""
    pattern = re.compile("|".join(re.escape(word) for word in _TEXT_STOPWORDS))
    tokens: list[str] = []
    for chunk in _text_clauses(text):
        cleaned = pattern.sub(" ", chunk)
        cleaned = re.sub(r"[“”\"'`（）()\[\]【】《》<>:：、/\\.-]+", " ", cleaned)
        for token in re.split(r"\s+", cleaned):
            token = token.strip()
            if len(token) >= 2 and token not in tokens:
                tokens.append(token)
            elif re.fullmatch(r"[A-Za-z0-9_+#.]{2,}", token) and token not in tokens:
                tokens.append(token)
    return tokens[:5]


def _explain_text(question: str, snippet: str) -> str:
    if not snippet:
        return "只圈出了这段内容，前后文不足，不能确定它具体在讲什么。"
    clauses = _text_clauses(snippet)
    main = clauses[0] if clauses else snippet.strip()
    keywords = _text_keywords(snippet)
    relation = "后半句补充说明前半句" if len(clauses) > 1 else "这是一句完整陈述"
    for marker, description in _TEXT_CONNECTIVES:
        if marker in snippet:
            relation = description
            break
    if "为什么" in question and not any(marker in snippet for marker, _ in _TEXT_CONNECTIVES):
        relation = "只看到这一句，看不出原因"
    keyword_text = "、".join(keywords) if keywords else snippet.strip()[:20]
    return (
        f"这句话的主干是「{main}」，关键词是 {keyword_text}，{relation}；"
        "只看到这一句，前后文不能确定。"
    )


def _looks_like_code(code: str) -> bool:
    return bool(_CODE_CUE_RE.search(code))


def fallback_answer(
    question: str,
    focus_text: str,
    *,
    concept: str = "",
    preferences: dict[str, Any] | None = None,
    level: str = "",
) -> str:
    """Build the focus-grounded fallback answer for one circled snippet.

    ``question`` is the learner's ask (what / why / how-to-read), ``focus_text``
    the circled content. The raw snippet is kept verbatim so the learner can map
    the explanation back to what they selected; unknown context is flagged
    rather than filled in. When ``level`` is set the result is trimmed to the
    same level contract as the model path.
    """
    snippet = sanitize_evidence_text(str(focus_text or "")).strip()
    ask = sanitize_evidence_text(str(question or "")).strip()
    if not snippet:
        return "没有圈出具体内容，我没法凭空解释；可以把要问的句子或代码再圈一下。"

    code_part, marker, comment = _parse_comment(snippet)
    if marker or guess_focus_kind(snippet) == "code" or _looks_like_code(code_part):
        body = _explain_code(ask, code_part, marker, comment)
    else:
        body = _explain_text(ask, snippet)

    # Body first: under a tight L1 contract the verbatim snippet quote is the
    # first thing trimmed if the budget runs out, but the explanation must stay.
    clauses = [body, f"圈出的内容：{snippet}"]
    prefs = preferences if isinstance(preferences, dict) else {}
    example_type = str(prefs.get("example_type") or "").strip()
    if example_type:
        clauses.append(f"可对照「{example_type[:20]}」类例子理解")
    concept = str(concept or "").strip()
    if concept:
        clauses.append(f"对照概念「{concept[:40]}」")
    answer = _join(clauses)
    if level:
        answer, _ = trim_to_contract(answer, level)
    return answer
