from classmate.config import Settings
from classmate.llm import LLMError
from classmate.models import SectionSpec
from classmate.prompts import EXERCISE_GRADE_SYSTEM
from classmate.scenarios import COURSE
from classmate.teacher import (
    GRADE_MAX_TOKENS_CAP,
    GRADE_TIMEOUT,
    Teacher,
    normalize_compact_note,
    normalize_teacher_markdown,
)
from classmate.utils import apply_term_fixes, short_course_title


def test_teacher_removes_images_when_no_frames_approved():
    section = SectionSpec(id="s", index=1, start=0, end=10, title_hint="t")
    md, _ = normalize_teacher_markdown("## T [00:00]\n\n![fake](images/fake.jpg)\n", section, [])
    assert "![fake]" not in md
    assert "images/fake.jpg" not in md


def test_compact_note_uses_short_lesson_title():
    md, title = normalize_compact_note("# 这节课在讲什么 课堂笔记\n\n## 1. 造对象\n", "15.结构体", [])
    assert title == "15.结构体"
    assert md.startswith("# 15.结构体")


def test_short_course_title_takes_numbered_lesson():
    assert short_course_title("8小时带你快速入门Go语言 p15 15.结构体") == "15.结构体"


def test_normalize_compact_note_forces_numbered_short_title():
    from classmate.teacher import normalize_compact_note

    md, title = normalize_compact_note(
        "# 16.结构体（继承和结构体指针干什么用的）\n\n## 1. 组合\n\n正文",
        "16.结构体（继承和结构体指针干什么用的）",
        [],
    )
    assert title == "16.结构体"
    assert md.startswith("# 16.结构体")


def test_term_fixes_correct_asr_names():
    assert apply_term_fixes("学生丰丰在吃饭", {"丰丰": "枫枫"}) == "学生枫枫在吃饭"


class _FakeChatClient:
    def __init__(self, reply: str, available: bool = True):
        self.reply = reply
        self._available = available
        self.messages = None
        self.kwargs: dict = {}

    def available(self) -> bool:
        return self._available

    def chat(self, messages, **kwargs):
        self.messages = messages
        self.kwargs = kwargs
        return self.reply


def test_synthesize_exercise_strips_outer_fence_and_passes_material(tmp_path):
    client = _FakeChatClient("```markdown\n## 练习\n\n只改一处。\n```")
    teacher = Teacher(Settings(data_dir=tmp_path / "d"), client)

    result = teacher.synthesize_exercise(
        video_title="15.结构体",
        material="### 结构体\nappend 复用底层数组。",
        learner={"known_languages": ["python"]},
        style_context="规则：每节短一点",
        scenario=COURSE,
    )

    assert result.startswith("## 练习")
    assert not result.startswith("```")
    user_content = client.messages[1]["content"]
    assert "append 复用底层数组" in user_content
    assert "每节短一点" in user_content


def test_synthesize_exercise_requires_a_model(tmp_path):
    teacher = Teacher(Settings(data_dir=tmp_path / "d"), None)
    try:
        teacher.synthesize_exercise(video_title="x", material="m", scenario=COURSE)
    except LLMError:
        pass
    else:  # pragma: no cover - defensive failure message
        raise AssertionError("expected LLMError when no client is configured")


GRADE_CODE = "package main\nfunc main() {\n\tx := 1\n\t_ = x\n}\n"


def test_grade_exercise_caps_tokens_uses_short_timeout_and_grading_prompt(tmp_path):
    client = _FakeChatClient('{"verdict":"correct","feedback":"改对了。","error_kind":"","cause":""}')
    settings = Settings(data_dir=tmp_path / "d")
    teacher = Teacher(settings, client)

    result = teacher.grade_exercise(
        question="题面",
        code=GRADE_CODE,
        exec_status="ok",
        stdout="1\n",
    )

    assert result.startswith('{"verdict":"correct"')
    kwargs = client.kwargs
    assert kwargs["max_tokens"] == min(GRADE_MAX_TOKENS_CAP, settings.teacher_max_tokens)
    assert kwargs["max_tokens"] <= 260
    assert kwargs["timeout"] == GRADE_TIMEOUT
    assert kwargs["timeout"] <= 30
    assert kwargs["retries"] == 0
    system_content = client.messages[0]["content"]
    assert system_content == EXERCISE_GRADE_SYSTEM
    assert "只输出一个 JSON 对象" in system_content
    assert "120 字" in system_content
    assert "50 字" in system_content

