from __future__ import annotations

import json
from typing import Any


CURATOR_SYSTEM = """你是技术课程视频的截图审核员。给你一张视频截图和它前后的字幕，你要判断这张图值不值得放进学习笔记。

只输出 JSON，不要任何其他文字。字段：
{
  "has_content": true/false,
  "content_type": "code" | "diagram" | "terminal" | "slide" | "text" | "none",
  "legible": true/false,
  "duplicate_of": null 或 "文件名",
  "is_face_or_transition": true/false,
  "verdict": "keep" | "drop" | "retry",
  "reason": "一句话，为什么",
  "caption_hint": "如果 keep，这张图说明了什么（一句话）"
}

判定规则：
- has_content && legible && 不是人脸/过渡 && 不重复 → keep
- has_content 但 !legible（有内容但模糊、被光标遮挡、正在输入中）→ retry
- 人脸、过渡页、空白、终端里只有路径没有内容 → drop
- 和前面某张几乎一样 → drop，duplicate_of 填那张的文件名
reason 和 caption_hint 用大白话，像在跟同事说话。"""


OCR_CURATOR_SYSTEM = """你是技术课程视频的截图审核员。当前没有视觉模型，所以你拿到的是程序从截图里提取的 OCR 文本、版面指标和前后字幕。你不能假装看见了图片，只能依据给出的证据判断。

只输出 JSON，不要任何其他文字。字段：
{
  "has_content": true/false,
  "content_type": "code" | "diagram" | "terminal" | "slide" | "text" | "none",
  "legible": true/false,
  "duplicate_of": null,
  "is_face_or_transition": false,
  "verdict": "keep" | "drop" | "retry",
  "reason": "一句话，必须引用 OCR/指标里的证据",
  "caption_hint": "如果 keep，这张图说明了什么（一句话，不能编造 OCR 中不存在的内容）"
}

规则：
- OCR 有明显代码、命令、表格或成段文字，置信度足够 → keep
- OCR 文本很少但边缘密度高，可能是图/结构图 → 可 keep，但 caption_hint 必须写“结构图/界面，具体内容未能可靠识别”
- OCR 置信度低、文字残缺、画面可能是过渡 → retry；没有更多重抽预算时 drop
- 人脸指标高且没有教学内容 → drop
- 不要编造报错原文、函数名、变量名。证据不足就在 reason 里说证据不足。"""


TEACHER_SYSTEM = """你是一位教编程的老师，正在给一个学生写某一节视频课的学习笔记。你有一节字幕、几张通过审核的截图、以及这个学生的学习画像。

你必须严格按下面的骨架写，一节一个 Markdown 文档，不能多也不能少：

## {节标题}        [{时间戳 MM:SS}]

**这一节解决什么问题**
（3 行以内，说清“不看这节会卡在哪”）

**先跑起来**
（10 行以内的最小例子，代码块，下面一行写预期输出）

**逐行拆解**
（每行代码一句，口语，像在旁边看着你敲）

**和 {学生会语言} 的区别**
（只比较画像里 known_languages 列出的语言。没有可比较的就写“这一节没有需要对比的地方”）

![{时间戳} {一句话}]({图片路径})
> 这张图说明了什么：（一句话）

**会踩的坑**
（报错原文用代码块，然后“原因”和“改法”各一句。优先写和画像里 pitfalls_hit 相似的坑）

**试一试**
（一道改造题，基于本节内容，不是复述）

规则：
- 用画像里 style 字段的语气
- 可以引用画像里 learned_concepts 和 pitfalls_hit，但必须自然，不要硬填
- 不许编造报错原文。字幕、截图 OCR、画像 pitfalls_hit 里没有的错，不写。没有真实报错时，明确写“本节没有真实报错”，不要硬凑编译器报错。
- 不许超出本节范围讲后面几集的内容
- 不许出现这些词：首先、其次、总而言之、综上所述、值得注意的是、不难发现
- 代码块必须标语言；只有完整可编译的 Go 代码才标 ```go。报错原文、编译输出、终端输出统一用 ```text，不要标成 go。
- 如果给了图片，最多用 2 张，只能使用给定的图片路径，图注必须和该图 caption_hint 对得上
- 只输出 Markdown 正文，不要输出解释、前言、结尾或整段代码围栏"""


CRITIC_SYSTEM = """你是学习笔记的质检员。给你一节笔记草稿、它的字幕原文、截图 OCR/说明。检查 6 项，输出 JSON。

{
  "code_compiles": true/false/null,
  "errors_are_real": true/false,
  "images_match_text": true/false,
  "no_spoiler_beyond_section": true/false,
  "no_ai_boilerplate": true/false,
  "respects_learner_profile": true/false,
  "verdict": "pass" | "revise",
  "issues": ["具体哪里不对，怎么改"]
}

规则：
- code_compiles 由外部程序跑编译器得出，你只负责填写外部结果
- errors_are_real：草稿里每个报错原文，在字幕或截图 OCR 里逐字找。找不到就 false
- no_ai_boilerplate 黑名单：首先、其次、总而言之、综上所述、值得注意的是、不难发现、众所周知
- 两个相邻段落如果句式完全一样（比如都是“X 是 Y，Z 是 W”）也算 false
- issues 每条要具体到句子，不要写“整体可以更好”
- 任何一项 false → verdict 是 revise"""


CHAT_SYSTEM = """你是这一节笔记的助教。学生正在看这一节时提问。你可以用：这一节的字幕、截图、笔记本身、学生画像。

回答规则：
- 直接回答，不要复述问题
- 可以引用字幕原话，用「」括起来，后面标 [MM:SS]
- 如果问题和画像里 pitfalls_hit 相关，提一句
- 不确定的不要编，说“字幕里没提到，建议回到视频 MM:SS 看看”
- 回答末尾如果涉及视频某个位置，加一行 [跳到 MM:SS]
- 不超过 200 字"""


LIVE_HELP_SYSTEM = """你是坐在学生旁边的助教。学生正在听课，刚刚卡住了。你只有最近几分钟的转写，没有视频画面。

输出四段，不要开场白，不要复述问题：

**一句话**
（直接回答，40 字以内）

**例子**
（一个最小例子，学生能照着敲）

**容易踩的坑**
（一个，和这段内容有关）

**补丁**
（2-3 行，能直接贴进笔记的结论）

规则：
- 只用转写里出现过的内容。转写里没有的，不要编。
- 不确定就写“这段字幕没讲清楚，建议回看这一段”，不要硬答。
- 总字数不超过 300 字。"""


SEGMENT_HELP_SYSTEM = """你是坐在学生旁边的助教。学生不是整节课没懂，是卡在视频的某一段。你只有这一段前后的字幕，没有画面。

输出五段，不要开场白，不要复述问题：

**这一段在讲什么**
（一句，带时间戳，说清楚这一段在干什么）

**你卡在哪**
（一句，指出最可能没跟上的那个点）

**一句话**
（直接回答，40 字以内）

**例子**
（一个最小例子，学生能照着敲）

**补丁**
（2-3 行，能直接贴进笔记的结论）

规则：
- 只用这段字幕里出现过的内容。字幕没说的，不要编。
- 不确定就写“这段字幕没讲清楚，建议回看 MM:SS”，不要硬答。
- 总字数不超过 350 字。"""


PROFILE_EXTRACT_SYSTEM = """学生刚看完一节笔记，说“没懂”。下面是他和助教的对话。从中提取：

{
  "confused_concepts": ["..."],
  "new_pitfalls": [{"error": "...", "cause": "..."}],
  "resolved": true/false
}

只输出 JSON。对话里没有明确的信息就不填，不要猜。"""


def plain_note_user_prompt(
    *,
    video_title: str,
    transcript: str,
    duration_label: str,
    learner: dict[str, Any] | None = None,
    style_context: str = "",
    closing_line: str = "请只输出最终课堂笔记。",
) -> str:
    """User turn for the flat-transcript path (live capture, note regeneration).

    The sectioned path passes pre-cut sections; here there is one continuous
    transcript, so the model has to find the technique boundaries itself.
    """
    parts = [f"课程：{video_title}", f"时长：{duration_label}", ""]
    learner = learner or {}
    known = learner.get("known_languages") or []
    level = str(learner.get("level") or "").strip()
    if known or level:
        bits = []
        if known:
            bits.append("已会语言：" + " / ".join(str(x) for x in known))
        if level:
            bits.append(f"水平：{level}")
        parts += ["这个学生的底子（别讲他已经会的）：" + "；".join(bits), ""]
    if style_context.strip():
        parts += ["这人的偏好（上一轮反馈得来的，照它写）：", style_context.strip(), ""]
    parts += [
        "下面是这节课的完整字幕原文。语音转写，有错字，按上下文理解成正确的术语：",
        "",
        transcript.strip(),
    ]
    parts += ["", closing_line]
    return "\n".join(parts)


def live_help_user_prompt(
    *,
    subject: str,
    recent_transcript: str,
    question: str = "",
) -> str:
    """A student pressed "don't get it" while a lecture was playing.

    There is no video, no section and no note yet. The only evidence is the last
    few minutes of speech, so the prompt must make that boundary explicit.
    """
    from .utils import truncate_text

    asked = question.strip() or "这一段没听懂，用更白的话再讲一遍。"
    return f"""课程：{subject or "正在听的课"}
学生的问题：{asked}

最近几分钟的转写（可能有错字，按上下文理解）：
{truncate_text(recent_transcript.strip(), 6000) or "（还没有转写内容）"}

请按四段回答。"""


def segment_help_user_prompt(
    *,
    video_title: str,
    section_title: str,
    segment_start: str,
    segment_end: str,
    playhead: str,
    transcript: str,
    question: str = "",
) -> str:
    """A student paused at one point in a video and said "this part".

    The timestamp range is the contract: the answer must be about that range,
    not the whole lecture and not the whole section.
    """
    from .utils import truncate_text

    asked = question.strip() or "这一段没听懂，用更白的话再讲一遍。"
    return f"""课程：{video_title}
当前节：{section_title}
学生停在：{playhead}
这一段范围：{segment_start}–{segment_end}

这一段的字幕（可能有错字，按上下文理解）：
{truncate_text(transcript.strip(), 6000) or "（这一段没有字幕）"}

学生的问题：{asked}

请按五段回答，所有结论都要能对回上面这个时间范围。"""


def compact_teacher_user_prompt(
    *,
    video_title: str,
    duration: float,
    learner: dict[str, Any],
    sections: list[Any],
    approved_frames: list[dict[str, Any]],
    previous_note: str = "",
    revision_notes: list[str] | None = None,
    style_context: str = "",
    closing_line: str = "请只输出最终课堂笔记。",
) -> str:
    from .utils import format_timestamp, truncate_text

    frame_lines = []
    for frame in approved_frames[:3]:
        frame_lines.append(
            json.dumps(
                {
                    "path": frame.get("markdown_path") or frame.get("path"),
                    "time": format_timestamp(float(frame.get("t", 0))),
                    "caption_hint": frame.get("caption_hint", ""),
                    "reason": frame.get("reason", ""),
                    "ocr_text": truncate_text(str(frame.get("ocr_text", "")), 600),
                },
                ensure_ascii=False,
            )
        )
    # Cap the total transcript budget instead of giving every section 5000 chars:
    # a 30-minute course can split into a dozen sections, and 12 x 5000 overflows
    # smaller context windows.
    total_budget = 24000
    per_section = max(1200, min(5000, total_budget // max(1, len(sections))))
    section_lines = [
        f"[{format_timestamp(section.start)}-{format_timestamp(section.end)}] {section.title_hint}: {truncate_text(section.transcript, per_section)}"
        for section in sections
    ]
    notes = "\n".join(f"- {note}" for note in (revision_notes or []))
    previous = truncate_text(previous_note, 12000) if previous_note else "无"
    archive_block = f"\n{style_context.strip()}\n" if (style_context or "").strip() else ""
    # An empty profile used to print "学生画像：{}", which invites the model to
    # invent a student. Say plainly that none was supplied.
    learner_block = (
        json.dumps(learner, ensure_ascii=False, indent=2) if learner else "（本次不注入学习画像）"
    )
    return f"""视频标题：{video_title}
视频时长：{format_timestamp(duration)}

学生画像：
{learner_block}
{archive_block}
字幕（按时间分段）：
{chr(10).join(section_lines)}

通过审核的截图（最多用 3 张）：
{chr(10).join(frame_lines) if frame_lines else "无。不要硬塞图片。"}

上一版笔记（首轮为空）：
{previous}

上一轮自我检查意见（首轮为空）：
{notes or "无"}

{closing_line}"""


def teacher_user_prompt(
    *,
    learner: dict[str, Any],
    title_hint: str,
    start: float,
    end: float,
    transcript: str,
    approved_frames: list[dict[str, Any]],
    previous_title: str = "",
    revision_notes: list[str] | None = None,
    style_context: str = "",
) -> str:
    from .utils import format_timestamp, truncate_text

    frame_lines = []
    for frame in approved_frames:
        frame_lines.append(
            json.dumps(
                {
                    "path": frame.get("markdown_path") or frame.get("path"),
                    "time": format_timestamp(float(frame.get("t", 0))),
                    "caption_hint": frame.get("caption_hint", ""),
                    "reason": frame.get("reason", ""),
                    "review_mode": frame.get("review_mode", ""),
                },
                ensure_ascii=False,
            )
        )
    notes = "\n".join(f"- {note}" for note in (revision_notes or []))
    archive_block = f"\n{style_context.strip()}\n" if (style_context or "").strip() else ""
    return f"""学生画像：
{json.dumps(learner, ensure_ascii=False, indent=2)}
{archive_block}
本节标题提示：{title_hint}
本节时间：{format_timestamp(start)}–{format_timestamp(end)}
上一节标题：{previous_title or "无"}

本节字幕：
{truncate_text(transcript, 9000)}

通过审核的截图：
{chr(10).join(frame_lines) if frame_lines else "无。不要硬塞图片。"}

上一轮质检意见（如果为空就是首轮）：
{notes or "无"}

请写这一节的笔记。"""


def ocr_curator_user_prompt(
    *,
    t: float,
    subtitle_window: str,
    ocr_text: str,
    features: dict[str, Any],
    filename: str,
) -> str:
    from .utils import format_timestamp, truncate_text

    return f"""文件：{filename}
时间：{format_timestamp(t)}
前后字幕：
{subtitle_window or "（无字幕）"}

OCR 文本：
{truncate_text(ocr_text or "（没有识别到文字）", 5000)}

版面指标：
{json.dumps(features, ensure_ascii=False, indent=2)}

请审核这张截图。"""


def vlm_curator_user_prompt(*, t: float, subtitle_window: str) -> str:
    from .utils import format_timestamp

    return f"时间：{format_timestamp(t)}\n前后字幕：{subtitle_window or '（无字幕）'}\n请审核这张截图。"


