"""Plain-language wording for practice grading, shared by web and desktop.

The grader returns structured fields (verdict, stdout, stderr, feedback).
This module turns them into what a learner should read first:

    程序输出 -> 这说明了什么 / 报错是什么意思 -> 下一步怎么改

No UI imports, so both the Streamlit pages and the Tk practice window use the
same sentences.
"""

from __future__ import annotations

import re
from typing import Any

# verdict -> (headline, tone)
VERDICT_VIEWS: dict[str, tuple[str, str]] = {
    "correct": ("做对了", "success"),
    "incorrect": ("还不对，再改改", "error"),
    "blocked": ("代码没跑起来（被安全规则或环境挡住了）", "warning"),
    "uncertain": ("暂时判断不了对错", "warning"),
}

# Short labels for submission history rows.
VERDICT_SHORT: dict[str, str] = {
    "correct": "做对了",
    "incorrect": "还不对",
    "blocked": "没跑起来",
    "uncertain": "未判定",
}

ERROR_KIND_LABELS: dict[str, str] = {
    "wrong_output": "输出和题目要求不一致",
    "compile_error": "编译没过",
    "build_error": "编译没过",
    "runtime_error": "运行时报错",
    "execution_error": "运行时报错",
    "timeout": "运行超时",
    "blocked": "被安全规则挡住",
    "unsafe_code": "代码里有不允许的写法",
    "uncertain": "未能判定",
}

_FALLBACK_FEEDBACK: dict[str, str] = {
    "correct": "程序运行成功，结果和题目要求一致。",
    "incorrect": (
        "程序能跑，但结果和题目要的不一样。对照「你要做的事」，"
        "看看输出里多了什么、少了什么，再改一处试试。"
    ),
    "blocked": "这段代码没有真正运行，所以还没法判断对错。去掉被拦住的写法后再提交。",
    "uncertain": "程序能跑，但现在没法自动核对题意，暂时不能断定对错。可以对照题目自己核对。",
}

# Ordered: more specific signatures first.
_ERROR_HINTS: list[tuple[tuple[str, ...], str]] = [
    (
        ("index out of range",),
        "数组或切片越界了：你用的下标超过了它的长度。下标从 0 开始，长度是 N 时最大只能到 N-1。",
    ),
    (
        ("nil pointer dereference", "invalid memory address or nil pointer"),
        "用到了空指针：那个指针还是 nil（没指向任何东西），不能直接取它的字段或调用方法。先确认它已经被赋值。",
    ),
    (
        ("declared and not used",),
        "有变量声明了但一直没用。Go 不允许留着不用的局部变量：要么真的用上它，要么删掉这一行。",
    ),
    (
        ("imported and not used",),
        "import 了某个包却没用它。Go 不允许这样：删掉多出来的 import，或者把包用起来。",
    ),
    (
        ("cannot use", "as"),
        "类型对不上：把一种类型的值塞给了另一种类型的变量或参数。看看等号两边、参数和形参的类型是否一致。",
    ),
    (
        ("cannot convert",),
        "类型转换写错了：两种类型之间不能直接用这种括号强转，检查一下括号里的类型名。",
    ),
    (
        ("syntax error", "unexpected", "expected '}'", "expected ')'", "expected ';'"),
        "语法写错了：多半是括号、引号或花括号没配对，或者上一行末尾少了逗号。先看报错指的那一行和它上面一行。",
    ),
    (
        ("undefined:", "undeclared name", "is not defined"),
        "用到了没定义的名字：可能是变量名拼错了，或者忘了 import 对应的包、忘了先声明。",
    ),
    (
        ("missing return",),
        "函数说好了要返回值，但不是每条路径都有 return。检查 if 分支的结尾是不是也 return 了。",
    ),
    (
        ("cannot find package", "no required module", "cannot find module"),
        "找不到这个包：包名可能拼错了，或者本机还没装这个依赖。",
    ),
    (
        ("panic:",),
        "程序运行到一半 panic 崩了。看 panic 冒号后面的那句话，再看它下面第一行带 .go 文件名和行号的位置，那里就是出错点。",
    ),
    (
        ("deadline exceeded", "timeout", "timed out"),
        "程序跑太久了被强行停掉，多半是循环停不下来（比如条件一直为真），检查 for 的条件和计数器。",
    ),
]

_STEP_PATTERN = re.compile(
    r"^\s*(?:[-*]\s*)?(?P<label>改这里|改完会看到|为什么)\s*[:：]\s*(?P<text>.+?)\s*$"
)
_STEP_KEYS = {"改这里": "goal", "改完会看到": "expect", "为什么": "why"}


def verdict_view(result: dict[str, Any]) -> tuple[str, str]:
    """Return ``(headline, tone)`` where tone is success / error / warning."""
    if not result.get("ok", True):
        return "提交失败", "error"
    verdict = str(result.get("verdict") or "uncertain")
    return VERDICT_VIEWS.get(verdict, VERDICT_VIEWS["uncertain"])


def explain_error(stderr: str) -> str:
    """One plain-language sentence for the most common Go build/runtime errors."""
    text = (stderr or "").strip()
    if not text:
        return ""
    lowered = text.lower()
    for needles, hint in _ERROR_HINTS:
        if any(needle in lowered for needle in needles):
            return hint
    return "程序在编译或运行时出错了：先看报错第一行里的文件名和行号，那一行就是出问题的地方。"


def statement_guide(statement: str) -> dict[str, str]:
    """Pick the three guided bullets out of a practice statement.

    Returns ``{"goal", "expect", "why", "other"}``; any part may be empty when
    the statement does not follow the three-bullet shape.
    """
    parts = {"goal": "", "expect": "", "why": "", "other": ""}
    other: list[str] = []
    for line in (statement or "").splitlines():
        match = _STEP_PATTERN.match(line)
        if match:
            key = _STEP_KEYS[match.group("label")]
            if not parts[key]:
                parts[key] = match.group("text").strip()
            continue
        other.append(line)
    parts["other"] = "\n".join(other).strip()
    return parts


def _dedup_lines(text: str) -> list[str]:
    """Drop repeated identical lines (keep order, keep blank separators)."""
    seen: set[str] = set()
    out: list[str] = []
    for line in (text or "").splitlines():
        key = line.rstrip()
        if not key:
            out.append(line)
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(line)
    return out


def _merge_outputs(stdout: str, stderr: str) -> tuple[list[str], list[str]]:
    """Split captured stdout/stderr without showing the same output twice.

    stderr often echoes everything the program printed, so when stdout is
    contained in stderr the standalone output block is dropped and only the
    error block keeps that text.
    """
    out_lines = _dedup_lines(stdout)
    err_lines = _dedup_lines(stderr)
    if not err_lines or not out_lines:
        return out_lines, err_lines
    if stdout.strip() in stderr:
        return [], err_lines
    return out_lines, err_lines


def result_view(result: dict[str, Any]) -> dict[str, Any]:
    """Turn one submission result into ordered, plain-language blocks.

    Shape::

        {
          "tone": "success" | "error" | "warning",
          "title": str,
          "detail": str,          # only for failed submissions (ok=False)
          "blocks": [{"label", "kind", "text"}],
          "notes": [str],
        }

    ``kind`` is ``output`` (show in a code box), ``error`` (stderr, code box),
    ``hint`` (plain explanation of the error) or ``feedback`` (Markdown).
    Blocks are ordered: what the program printed, what went wrong, what that
    means, what to change.
    """
    if not result.get("ok", True):
        return {
            "tone": "error",
            "title": "提交失败",
            "detail": str(result.get("error") or "未知错误"),
            "blocks": [],
            "notes": [],
        }

    verdict = str(result.get("verdict") or "uncertain")
    if verdict not in VERDICT_VIEWS:
        verdict = "uncertain"
    title, tone = VERDICT_VIEWS[verdict]
    stdout = str(result.get("stdout") or "").strip()
    stderr = str(result.get("stderr") or "").strip()
    feedback = str(result.get("feedback") or "").strip()

    stdout_lines, stderr_lines = _merge_outputs(stdout, stderr)
    blocks: list[dict[str, str]] = []
    if stdout_lines:
        blocks.append(
            {
                "label": "你的程序运行后输出了这些",
                "kind": "output",
                "section": "output",
                "text": "\n".join(stdout_lines)[:4000],
            }
        )
    if stderr_lines and verdict != "correct":
        blocks.append(
            {
                "label": "程序报错了",
                "kind": "error",
                "section": "error",
                "text": "\n".join(stderr_lines)[:4000],
            }
        )
        hint = explain_error(stderr)
        if hint:
            blocks.append(
                {"label": "报错是什么意思", "kind": "hint", "section": "insight", "text": hint}
            )
    if not feedback:
        feedback = _FALLBACK_FEEDBACK.get(verdict, _FALLBACK_FEEDBACK["uncertain"])
    label = "哪里不对，怎么改" if verdict == "incorrect" else "老师的反馈"
    blocks.append({"label": label, "kind": "feedback", "section": "action", "text": feedback})

    notes: list[str] = []
    if result.get("pitfall_recorded"):
        notes.append("这次踩的坑已经记进错题本，后面会提醒你。")
    warnings = result.get("warnings") or []
    if warnings:
        notes.append("部分环节降级：" + "；".join(str(item) for item in warnings))
    return {"tone": tone, "title": title, "detail": "", "blocks": blocks, "notes": notes}


def history_label(row: dict[str, Any]) -> str:
    """One-line summary for a submission-history row."""
    when = str(row.get("created_at") or "").replace("T", " ")[:16]
    verdict = VERDICT_SHORT.get(str(row.get("verdict") or ""), str(row.get("verdict") or "未判定"))
    kind = ERROR_KIND_LABELS.get(str(row.get("error_kind") or ""), "")
    tail = " · ".join(item for item in (verdict, kind) if item)
    return f"{when} · {tail}" if when else tail