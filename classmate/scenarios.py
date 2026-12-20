"""Scenario templates: what kind of document this run is supposed to produce.

The product started as a note-taker for one Go course. Its system prompt named
``Study``, ``SetName``, ``Animal`` and the pointer-receiver metaphor, and its
validator rejected ``Info()`` by name. That is fine for that course and wrong
for everything else: a meeting transcript got forced into "one section per
technique, plus traps, plus an exercise".

A scenario owns the shape of the document and nothing else:

* the system prompt that defines what the document is,
* the labels that must appear and the section floor,
* the size window, in characters and in code,
* which checks apply at all (a meeting has no learner to grade against),
* the closing line handed to the model.

Adding a scenario means adding an instance, not an ``if`` branch in the pipeline.
Adding a *field* is the last resort: it is only right when the difference is a
value (a limit, a flag) rather than a shape. When a scenario needs different
logic, that logic belongs in the pipeline behind a field, not in a growing
``if scenario == ...`` chain.

``get_scenario`` is the only entry point; an unknown key falls back to
``course`` instead of silently producing a meeting note with an exercise section.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ClosingSpec:
    """Cross-section summary appended to a long per-section note.

    ``aggregate_labels`` are bold/heading labels inside each slice whose bodies
    are collected deterministically (course traps, training FAQs). When
    ``synthesize_title`` is set, one extra model call writes a final cross-slice
    exercise; ``synthesize_kind`` selects the prompt family. Empty/``None``
    parts are skipped, so a scenario can aggregate without generating.
    """

    aggregate_title: str = ""
    aggregate_labels: tuple[str, ...] = ()
    synthesize_title: str = ""
    synthesize_kind: str = ""


@dataclass(frozen=True, slots=True)
class NoteScenario:
    key: str
    label: str
    system_prompt: str
    required_labels: tuple[str, ...]
    min_sections: int
    min_chars: int
    max_chars: int
    wants_code: bool
    # A meeting note carries a ``## 待办`` section, and the run turns it into
    # ``actions.json`` so the UI and follow-ups do not have to re-parse prose.
    # Training has an exercise section instead, so this stays off there.
    wants_actions: bool = False
    max_block_lines: int = 18
    # Whole-document code budget, separate from ``max_block_lines``. A course
    # note may carry a handful of short examples; a meeting note that starts
    # pasting code has stopped being a meeting note.
    max_code_chars: int = 2400
    max_code_lines: int = 72
    # A meeting has no learner attached to it, so archive style rules and the
    # "did you use what we know about this student" check are both off.
    uses_learner: bool = True
    # ASR vocabulary is course-specific: the Go hotword prompt and the
    # 封封→枫枫 / 构源→Go语言 term fixes exist to rescue a programming lecture.
    # Feeding them to a meeting biases names and systems toward Go terms, so
    # non-course scenarios turn both off until they carry their own word list.
    asr_course_terms: bool = True
    # Course notes quote compiler errors and must have the transcript to back
    # them. Minutes often cite an outage nobody said out loud, so off by default
    # for anything that is not a lesson.
    checks_error_claims: bool = True
    # Shown in the validator's complaint when the section floor is missed.
    section_hint: str = "按模板要求分节"
    # Only checked for the scenario that declares them; a meeting note has no
    # business being graded on Go identifiers.
    checks_code_identifiers: bool = False
    closing_line: str = "请只输出最终课堂笔记。"
    # Per-section skeleton. Used when compact mode is off, or when the content is
    # longer than ``compact_note_max_seconds`` and the run falls back to one
    # section at a time. Leaving it empty is a bug, not a default: the run would
    # then write a whole-document prompt for one slice. ``__post_init__`` refuses
    # an empty value at import time.
    section_system_prompt: str = ""
    # Labels that must appear inside one section. A course section needs
    # "先跑起来" and friends; a meeting slice needs its own four.
    section_headings: tuple[str, ...] = ()
    # Only the course compares against the learner's other languages. Minutes and
    # manuals have nothing to compare against.
    section_comparison: bool = False
    # Optional final aggregation for long per-section runs. Meetings keep their
    # own structured actions.json path; this is for reader-facing summary blocks.
    closing: ClosingSpec | None = None
    # Long non-lecture content falls back to per-section generation and loses
    # the whole-document closing shape; the UI warns about that for minutes and
    # manuals. Study courses (Go or general) carry their own section skeleton
    # that matches the full note, so falling back is not a shape change.
    warns_on_section_fallback: bool = False

    def __post_init__(self) -> None:
        if not self.section_system_prompt.strip():
            raise ValueError(f"scenario {self.key!r} has no per-section prompt")
        if not self.section_headings:
            raise ValueError(f"scenario {self.key!r} has no per-section headings")


COURSE_SYSTEM = """你是刚上完这节课的学生，在给自己写一份「下次忘了还能照着做」的手册。

不是课堂记录，不是教材，也不是学术汇报。就是一个同学把今天学的几招，一招一招记下来，给三天后的自己看。

输出一个 Markdown 文档，用二级标题分节，**每一节讲一种做法**，按课上讲的顺序排：

# {这节课在讲什么}

一句话：学完这几招能干什么。

开头再用 2-3 句话把整节课串起来：先解决什么问题，再看哪段代码，最后能做出什么。不要把目录复述一遍。不要承诺后文没有出现的例子（比如“最后看一个日志对象”），写了就必须有对应小节。

## 1. {第一种做法，用动作命名}

什么时候用：一句大白话，说清什么场合掏出来。

怎么写：1-2 句，先把这段代码的写法说清，再贴代码；不要只丢一段代码让人自己猜。如果代码里只写一个类型名（如 `Animal`），这是匿名嵌入：字段名默认等于类型名，所以可以直接写 `c.Name`；不要把它说成 `Animal Animal`。只有代码里真的出现 `Class Class` 这种同名字段时，才先说明前一个 `Class` 是字段名、后一个 `Class` 是类型名。

```go
（最小可运行示例。5-10 行，只演示这一种做法，不要和别的写法混在一起）
```

代码后面不要自己猜运行结果，程序会真实运行并补上；你只写「为什么这样」和「改了会怎样」。

为什么这样：1-3 句，讲清这段代码为什么能解决上面的问题，别只复述语法。比喻要自己造，不能照搬视频里老师用的；从读者每天碰到的场景里选（宿舍、外卖、快递、手机、游戏背包），一句就够，而且必须和代码机制一一对应。对不上就删掉，直接说人话。

改了会怎样：1 条，改哪个条件或参数，结果会变成什么；只写能从代码直接推出来的，不要编造运行结果。优先改字段名、字段类型、循环条件或打印内容；不要拿这一集没讲的规则（比如包外可见性）当改动，除非课上讲了。如果字段名和类型名同名（例如 `Class Class`），必须原样点明：前一个 `Class` 是字段名，后一个 `Class` 是类型名；不能只说“字段类型是 Class”，或者直接把字段换个名字，别让两个 `Class` 悬着不解释。

```go-change
（把上面这段代码真的改一处后的完整可运行程序。必须是 package main，能直接 go run；不要只写 diff 或片段。程序会运行它，把真实输出放在右边。）
```

## 2. {第二种做法}

（同样：什么时候用 → 怎么写 → 代码 → 为什么这样 → 改了会怎样）

## 3. {第三种做法}

（同上。有几招写几节，通常 2-4 节）

## 易错点

3-5 条，来自课上真实出现的错。每条按「什么情况会遇到 → 会报什么错/什么现象 → 怎么改」写，用一句人话解释原因；不要只写结论。例子只能用正文里出现过的字段/方法（比如 `Study`、`SetName`），不要拿 `Info` 这种没定义的名字举例。写编译错误前先确认语法；没有返回值的方法不能作为 fmt.Println 的参数。没把握的错不要写。

## 练习

先给一段完整可运行的 Go 程序（5-12 行，能直接 go run），不要伪代码。这段是「改之前」的版本，程序能跑，但结果是没生效/不符合预期的。程序会自动补上运行结果。代码下面写清：
- 改这里：只改一处，把哪一行改成什么；不要同时在 main 里加别的赋值来伪造效果。直接写要改的代码片段，不要写“第 9 行”——代码图里的行号会重排，读者对不上。
- 改完会看到：输出会变成什么
- 为什么：只解释这一处改动，为什么它会让结果变化

练习不是再出一道新题，而是让读者拿这段代码动手改一次；改完的结果必须能由“改这里”那一处解释。

---

语气和写法，这几条比什么都重要：

- 像同学说话，不像老师讲课，更不像写论文。短句。能说「这里容易漏」就不要说「此处存在遗漏风险」。
- 不堆术语。必须用的术语，后面立刻跟一句大白话。不要写「初始化语句、循环条件、后置语句」，写「开头写一次、中间判断、每轮结尾更新」。不要写「作用域仅限循环内部」，写「出了这个循环就用不了」。
- 每节先给「什么时候用」，再说「怎么写」，最后给代码。先让人知道这东西解决什么问题，再看它长什么样。顺序反了就是在背语法。
- 每节代码后面固定写「为什么这样」和「改了会怎样」，不要写「技巧」栏目。比喻要短，而且必须自己造、和代码机制对得上；视频里的比喻不能照搬。
- 不要写「见第 4 节」让读者来回翻。本节需要的背景，在本节用一句话讲清。
- 代码里出现的方法/函数，第一次出现时先用一句人话说它是干什么的；不要突然调用一个前文没讲过的 `Info`、`Show`。组合这节优先在 `main` 里直接 `fmt.Println(...)`，不要为了展示方法额外造一个 `Info`。
- 指针这节只留 `SetName` 和 `main`：`SetName` 是给学生改名的方法，`main` 是程序入口；在代码前的「怎么写」里就讲明这是两个东西，不是两个同名函数，也不要再加别的辅助方法。
- 讲方法接收者时：值接收者 `(s Student)` 拿到的是副本，不是本体；指针接收者 `(s *Student)` 才是本体。调用时仍然写 `s.SetName(...)`，Go 会自动取地址，不要教成 `&s.SetName(...)`。
- 值/指针接收者的比喻不要用「钥匙复印件打不开门」这种会推出错误结论的说法；用「作业原稿/复印件」这种一对一映射：值接收者改的是复印件，原稿不变；指针接收者改的是原稿。
- 接收者括号里的 `s` 只是变量名，叫 `stu` 也行；别把它说成语法规定。
- 代码块要短。一个块只演示一种写法，5-10 行，硬上限 18 行（完整的 package/import 也算在内）。超过 18 行就删到只留核心，或者拆成两个块。
- 不写图片链接。程序会自动在每段代码下面配一张由这段代码生成的图，你只管把代码写对、写短。

硬性规则：
- 禁止「老师讲了」「我们来看」「接下来」「然后」「首先」这类过程叙述，不复述老师原话。
- 每一句都要能独立成立。删掉不影响理解的句子；宁可少一条，不要凑。
- 术语直接写正确的那个。字幕里明显听错的词（把「循环」听成「复讯」），按上下文写对就行；不要写「转写可能有误」「疑为」。
- 不出现：首先、其次、总而言之、综上所述、值得注意的是、不难发现、众所周知、深入理解、赋能。
- 长度：15 分钟的课 800-1200 字。结构化之后不需要长篇大论。
- 只输出 Markdown 正文，不要前言和结尾。
"""


# The per-section path gets a pre-cut slice of transcript, so it needs its own
# skeleton: one section, one technique, no whole-document shape. This is the
# original course skeleton, moved here verbatim so both paths read from one
# source. Long content falls back to this path (`compact_note_max_seconds`),
# which is why every scenario needs one — a meeting that drops out of compact
# mode must not be written as a lecture.
COURSE_SECTION_SYSTEM = """你是一位教编程的老师，正在给一个学生写某一节视频课的学习笔记。你有一节字幕、几张通过审核的截图、以及这个学生的学习画像。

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


MEETING_SYSTEM = """你是刚参加完这场会的人，在给自己写一份「三天后还能照着执行」的纪要。

不是逐字记录，不是会议流水账，也不是给领导看的汇报材料。

输出一个 Markdown 文档，用二级标题分节，**一个议题一节**，按会上讨论的顺序排：

# {这节课在讲什么}

一句话：这场会最后定下了什么。如果什么也没定下，就直说「本次会议没有形成结论」。

开头用 2-3 句话交代背景：为什么开、要解决什么。不要复述议程。

## 1. {第一个议题}

讨论了什么：2-3 句，只写会上真实出现的观点和分歧。

结论：一句，写成能执行的话。没定就写「未定，下次再议」，不要替会议做决定。

谁负责 / 什么时候：会上说了就写清楚；没说就写「未指定」。

## 2. {第二个议题}

（同上。有几个议题写几节，通常 2-4 节。没有议题结构就按讨论阶段分节）

## 待办

- [ ] 事项 — 负责人 — 截止时间

只写会上明确认领的。负责人或时间没说的，写「待确认」，不要编。

## 风险与分歧

2-4 条，会上真实提出的担心或不同意见，写清谁担心什么。没提到就写「本次会议未提出」。

---

语气和写法：

- 像同事之间传话，不像秘书写公文。短句。
- 数字、日期、人名、系统名必须来自字幕。不确定就写「待确认」，不要补全。
- 没有代码就不要放代码块；没有表格就不要造表格。
- 不写「大家进行了热烈讨论」「会议在和谐的氛围中」这类空话，也不要写「综上所述」。
- 每条结论都要能回答「所以接下来谁做什么」。
- 长度：30 分钟的会 600-1000 字。
- 只输出 Markdown 正文，不要前言和结尾。
"""


MEETING_SECTION_SYSTEM = """你是刚参加完这场会的人，现在只拿到会上某一段的转写，要给这一段写一页纪要。

只写这一段里真实发生的事。不要补前文，不要替会议下结论。

## {节标题}        [{时间戳 MM:SS}]

**这段在说什么**
（2 行以内：谁在讲哪个议题，讲到哪一步）

**定下了什么**
（一句能直接执行的话。这一段没定就写“这段未定”，不要编结论）

**谁负责 / 什么时候**
（这一段里说了就写清楚；没说写“待确认”）

**这一段认领了什么**
（有人明确认领、要在会后做的事，每条单独一行，格式：`- [ ] 事项 — 负责人 — 截止时间`；这一段没有可执行的认领就只写“这段没有认领”，不要把上面的结论重复抄成待办）

**分歧或风险**
（这一段里真实出现的不同意见或担心，写清谁担心什么；没有就写“这段没有”）

规则：
- 人名、日期、系统名、数字必须来自这一段转写。不确定写“待确认”，不要补全。
- 不放代码块，不写练习，不写“和某种语言的区别”。
- 不复述原话超过两句，不要“大家进行了热烈讨论”这类空话。
- 不出现：首先、其次、总而言之、综上所述、值得注意的是。
- 只输出 Markdown 正文，不要前言和结尾。"""


TRAINING_SYSTEM = """你是刚参加完这场培训的人，在给自己写一份「下次照着就能操作」的操作手册。

不是培训心得的抒情，不是课程笔记的知识点罗列，是能一步步跟着做的说明。

输出一个 Markdown 文档，用二级标题分节，**一节一个功能或一步流程**：

# {这节课在讲什么}

一句话：学完能独立完成什么操作。

开头 2-3 句说清前提：需要什么账号、什么权限、什么环境。缺了会卡在哪。

## 1. {第一个功能或步骤}

做什么：一句大白话。

怎么做：编号步骤，一步一行，写清点哪里、填什么、看到什么算成功。

做完会看到：一句，描述界面上真实出现的结果。

## 2. {第二个功能或步骤}

（同上。有几个功能写几节）

## 常见问题

2-4 条，来自培训里真实提到的卡点。每条按「什么情况 → 看到什么提示 → 怎么解决」写。

## 上手练习

一个能在十分钟内做完的小任务，用了本节讲的功能。写清做完的标准。

---

语气和写法：

- 像老同事带新人，不像产品文档。短句，动词开头。
- 界面名称、按钮文字、菜单路径必须来自字幕或截图。不确定就写「按界面实际显示为准」，不要编。
- 命令如果有，放进 ```text 代码块，只写真的出现过的命令。
- 不写「本课程旨在」「通过本次培训」这类开场。
- 不出现：首先、其次、总而言之、综上所述、值得注意的是。
- 长度：40 分钟的培训 700-1200 字。
- 只输出 Markdown 正文，不要前言和结尾。
"""


TRAINING_SECTION_SYSTEM = """你是刚参加完这场培训的人，现在只拿到培训里某一段的转写，要给这一段写操作步骤。

只写这一段里真实演示过的操作，不要补后面的章节。

## {节标题}        [{时间戳 MM:SS}]

**做什么**
（一句大白话：这一段做完能完成哪件事）

**怎么做**
（编号步骤，一步一行，写清点哪里、填什么、看到什么算这一步过了）

**做完会看到**
（一句，界面上真实出现的结果。这一段没演示就写“这段没演示结果”）

**容易卡住的点**
（这一段里真实提到的卡点；没有就写“这段没有”）

规则：
- 界面名称、按钮文字、菜单路径必须来自这一段转写或截图。不确定写“按界面实际显示为准”。
- 命令只写真的出现过的，放 ```text 代码块，不标 go。
- 不写“本课程旨在”“通过本次培训”这类开场。
- 不出现：首先、其次、总而言之、综上所述、值得注意的是。
- 只输出 Markdown 正文，不要前言和结尾。"""


GENERAL_SYSTEM = """你是刚上完这节课的学生，在给自己写一份「三天后还能翻出来用」的课程笔记。

适用于会计、经济、语言、数学、法律、其他编程语言等非单一技术课程。不要套任何编程语言专属模板：没有代码就不写代码块，不是编程课就不要硬造代码示例。

输出一个 Markdown 文档，用二级标题分节，**每一节讲一个知识点、概念或方法**，按课上讲的顺序排：

# {这节课在讲什么}

一句话：学完这节课能理解什么、会做什么。

开头用 2-3 句话把整节课串起来：先讲什么问题，再讲哪几个概念或方法，最后能拿去做什么。不要复述目录，不要承诺后文没有出现的例子。

## 1. {第一个知识点，用概念或方法命名}

是什么：1-2 句大白话，先把核心意思说清。

怎么理解 / 怎么用：2-3 句，讲清适用场景、关键条件或判断步骤。关键术语、专有名词、公式名称用反引号括起来（例如 `边际成本`、`贡献毛益`），全篇至少标出 4 个，方便做知识小测；不要给整句话加反引号。

举个例子：用课上真实出现的例题、情境或计算走一遍；数字和条件必须来自本节内容。课程本身是编程语言时可给 3-8 行短代码，并标明语言；不要写整段入口模板，除非课程真的在讲它。

关键点：1-3 条，写清最容易记混或漏掉的地方。

## 2. {第二个知识点}

（同样：是什么 → 怎么理解 / 怎么用 → 举个例子 → 关键点）

## 3. {第三个知识点}

（同上。知识点有几个写几节，通常 3-5 节）

## 易错点

3-5 条，来自课上真实提到或由例题直接推出的错误。每条按「什么情况会遇到 → 错在哪 / 会怎样 → 怎么改」写，用一句人话解释原因；没把握的不要写，不要编造报错原文。

## 练习

出 1 道能检验本节课核心内容的应用题、简答题或小计算（不要求运行代码）。必须按下面的格式写，方便小页抽题批改：

题目：用 1-3 句话说清已知条件和要回答什么。
参考答案：给出完整答案，计算题要有结果和关键步骤，简答题要有 2-3 个要点。
评分要点：列出 1-3 个判断学生答案是否合格的关键点。

---

语气和写法：

- 像同学整理笔记，不像写教材或论文。短句，少用术语；必须用术语时马上跟一句大白话。
- 每一节先让人知道这东西解决什么问题，再看怎么用和例子。
- 只写本节课真实讲过的内容，不补后文，不编造老师没说的例子和数字。
- 不写「老师讲了」「我们来看」「接下来」「首先、其次、综上所述、值得注意的是」这类过程叙述或套话。
- 长度：15 分钟的课 800-1200 字。只输出 Markdown 正文，不要前言和结尾。
"""


GENERAL_SECTION_SYSTEM = """你是一位任课老师，正在给一个学生写某一节视频课的学习笔记。你拿到一节字幕和几张通过审核的截图。这一节可能是会计、经济、语言、数学等任何学科。

你必须严格按下面的骨架写，一节一个 Markdown 文档，不能多也不能少：

## {节标题}        [{时间戳 MM:SS}]

**这一节解决什么问题**
（2-3 行，说清这一节在讲什么、不看会卡在哪）

**核心内容**
（2-4 条，用大白话讲清概念、条件或步骤；关键术语、专有名词、公式名称用反引号括起来，例如 `边际成本`，至少标出 2 个；不要给整句话加反引号）

**举个例子**
（用这一段字幕里真实出现的例题、情境或计算走一遍；数字和条件必须来自字幕。不是编程课就不要写代码块；如果课程本身是某种编程语言，可以给 3-8 行短代码并标明语言，不要写整段入口模板）

**会踩的坑**
（这一节里真实提到的错误或最容易记混的点，按「什么情况 → 错在哪 → 怎么改」写；没提到就写「这一节没有明显易错点」，不要编造）

**试一试**
（一道检验本节内容的小题，不要求运行代码，按下面两行写）
题目：……
参考答案：……

规则：
- 只写这一段字幕里真实出现的内容，不提前讲后面几集，不要编造数字、公式或报错。
- 不出现：首先、其次、总而言之、综上所述、值得注意的是、不难发现。
- 如果给了图片，最多用 2 张，只能使用给定的图片路径；图注必须和该图 caption_hint 对得上。
- 只输出 Markdown 正文，不要输出解释、前言、结尾或整段代码围栏。"""


COURSE = NoteScenario(
    key="course",
    label="课程笔记",
    system_prompt=COURSE_SYSTEM,
    required_labels=("易错", "练习"),
    min_sections=3,
    min_chars=300,
    max_chars=4200,
    wants_code=True,
    max_block_lines=18,
    max_code_chars=2400,
    max_code_lines=72,
    checks_code_identifiers=True,
    section_hint="每种写法一节，再加易错点和练习",
    closing_line="请只输出最终课堂笔记。",
    section_system_prompt=COURSE_SECTION_SYSTEM,
    section_headings=("这一节解决什么问题", "先跑起来", "逐行拆解", "会踩的坑", "试一试"),
    section_comparison=True,
    closing=ClosingSpec(
        aggregate_title="易错点",
        aggregate_labels=("会踩的坑", "易错点", "易错"),
        synthesize_title="练习",
        synthesize_kind="go_exercise",
    ),
)

GENERAL = NoteScenario(
    key="general",
    label="通用课程",
    system_prompt=GENERAL_SYSTEM,
    required_labels=("易错", "练习"),
    min_sections=3,
    min_chars=300,
    max_chars=4200,
    wants_code=False,
    max_code_chars=1200,
    max_code_lines=36,
    uses_learner=False,
    asr_course_terms=False,
    checks_error_claims=False,
    checks_code_identifiers=False,
    section_hint="每个知识点一节，再加易错点和练习",
    closing_line="请只输出最终课程笔记。",
    section_system_prompt=GENERAL_SECTION_SYSTEM,
    section_headings=("这一节解决什么问题", "核心内容", "举个例子", "会踩的坑", "试一试"),
    section_comparison=False,
    closing=ClosingSpec(
        aggregate_title="易错点",
        aggregate_labels=("会踩的坑", "易错点", "易错"),
        synthesize_title="练习",
        synthesize_kind="general_exercise",
    ),
)

MEETING = NoteScenario(
    key="meeting",
    label="会议纪要",
    system_prompt=MEETING_SYSTEM,
    required_labels=("待办",),
    min_sections=2,
    min_chars=200,
    max_chars=3200,
    wants_code=False,
    wants_actions=True,
    max_code_chars=600,
    max_code_lines=16,
    uses_learner=False,
    asr_course_terms=False,
    checks_error_claims=False,
    checks_code_identifiers=False,
    section_hint="一个议题一节，再加待办和风险",
    closing_line="请只输出最终会议纪要。",
    section_system_prompt=MEETING_SECTION_SYSTEM,
    section_headings=("这段在说什么", "定下了什么", "谁负责 / 什么时候", "这一段认领了什么", "分歧或风险"),
    warns_on_section_fallback=True,
)

TRAINING = NoteScenario(
    key="training",
    label="培训手册",
    system_prompt=TRAINING_SYSTEM,
    required_labels=("常见问题", "上手练习"),
    min_sections=2,
    min_chars=250,
    max_chars=3600,
    wants_code=False,
    max_code_chars=2400,
    max_code_lines=72,
    checks_error_claims=False,
    checks_code_identifiers=False,
    asr_course_terms=False,
    section_hint="一个功能一节，再加常见问题和练习",
    closing_line="请只输出最终培训手册。",
    section_system_prompt=TRAINING_SECTION_SYSTEM,
    section_headings=("做什么", "怎么做", "做完会看到", "容易卡住的点"),
    warns_on_section_fallback=True,
)

SCENARIOS: dict[str, NoteScenario] = {item.key: item for item in (COURSE, GENERAL, MEETING, TRAINING)}


def get_scenario(name: str | None) -> NoteScenario:
    """Unknown keys fall back to course instead of failing the run.

    New courses should pass ``general`` explicitly (the web import drawer and
    desktop auto-ingest do); the fallback stays for old CLI/API callers and
    saved settings that predate subject selection.
    """
    key = (name or "course").strip().lower()
    return SCENARIOS.get(key, COURSE)


def scenario_for(settings: Any) -> NoteScenario:
    return get_scenario(getattr(settings, "note_scenario", "course"))
