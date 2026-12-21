"""Pydantic request/response models for the API (also drives OpenAPI/TS types)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool


class ErrorInfo(BaseModel):
    code: str
    message: str
    request_id: str = ""
    details: Any | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorInfo


class DbHealth(BaseModel):
    ok: bool
    schema_version: int


class WorkerHealth(BaseModel):
    enabled: bool
    running: bool
    last_error: str | None = None


class HealthResponse(BaseModel):
    status: str
    api_version: str
    stage: str
    db: DbHealth
    worker: WorkerHealth


class StageOut(BaseModel):
    id: int
    job_id: str
    name: str
    status: str
    progress: float | None = None
    message: str = ""
    error: dict[str, Any] | None = None
    started_at: str | None = None
    finished_at: str | None = None
    created_at: str = ""
    updated_at: str = ""


class JobOut(BaseModel):
    id: str
    kind: str
    status: str
    idempotency_key: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    result: Any = Field(default_factory=dict)
    error: dict[str, Any] = Field(default_factory=dict)
    progress: float = 0.0
    attempt: int = 0
    max_attempts: int = 3
    cancel_requested: bool = False
    worker_id: str = ""
    lease_expires_at: str | None = None
    created_at: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    updated_at: str = ""
    stages: list[StageOut] = Field(default_factory=list)


class JobsListOut(BaseModel):
    jobs: list[JobOut]
    status: str | None = None
    limit: int


class GreetingOut(BaseModel):
    name: str
    subtitle: str


class ContinueOut(BaseModel):
    run_id: str
    media_id: str = ""
    title: str
    course: str
    progress: float
    position: float = 0.0
    duration: float = 0.0
    note_path: str = ""
    last_seen_at: str = ""
    href: str = ""
    display_title: str = ""


class EpisodeOut(BaseModel):
    run_id: str
    title: str
    status: str = ""
    has_note: bool = False
    progress: float = 0.0
    updated_at: str = ""
    href: str = ""
    display_title: str = ""


class CourseOut(BaseModel):
    id: str
    title: str
    episode_count: int
    completed_count: int
    updated_at: str = ""
    latest_display_title: str = ""
    episodes: list[EpisodeOut] = Field(default_factory=list)


class PlanItemOut(BaseModel):
    id: str
    label: str
    done: bool = False
    href: str = ""


class PetOut(BaseModel):
    mood: str = "idle"
    message: str = ""


class StatsOut(BaseModel):
    focus_minutes_today: float = 0.0
    streak_days: int = 0
    due_review_count: int = 0
    week_minutes: float = 0.0
    days: list[FocusDayOut] = Field(default_factory=list)
    breakdown: StudyBreakdownOut | None = None


class TodayOut(BaseModel):
    greeting: GreetingOut
    continue_: ContinueOut | None = Field(default=None, alias="continue")
    courses: list[CourseOut] = Field(default_factory=list)
    plan: list[PlanItemOut] = Field(default_factory=list)
    pet: PetOut
    stats: StatsOut = Field(default_factory=StatsOut)

    model_config = ConfigDict(populate_by_name=True)


class CoursesOut(BaseModel):
    courses: list[CourseOut]


class NoteSectionOut(BaseModel):
    id: str
    title: str
    start: float
    end: float
    markdown: str = ""
    summary: str = ""
    timed: bool = True


class NoteCueOut(BaseModel):
    start: float
    end: float
    text: str
    section_title: str = ""


class NoteOut(BaseModel):
    media_id: str
    run_id: str
    title: str
    course: str
    markdown: str
    display_title: str = ""
    sections: list[NoteSectionOut] = Field(default_factory=list)
    glossary: list[dict[str, Any]] = Field(default_factory=list)
    cues: list[NoteCueOut] = Field(default_factory=list)
    has_subtitles: bool = False
    note_path: str = ""
    status: str = ""


class PreferencesOut(BaseModel):
    dnd: bool = False
    sound: bool = False
    reduced_motion: bool = False
    bubble: bool = True
    pinned: bool = False
    size: int = 136
    auto_ingest_policy: str = "whitelist_auto"
    auto_ingest_whitelist: list[str] = Field(default_factory=list)


class SubtitleTrackOut(BaseModel):
    language: str
    source: str = "manual"
    format: str = ""
    path: str = ""
    url: str = ""


class SourceDescriptorOut(BaseModel):
    source_key: str
    platform: str
    kind: str
    url: str = ""
    title: str = ""
    duration: float = 0.0
    video_id: str = ""
    bvid: str = ""
    page: int = 1
    local_path: str = ""
    course_key: str = ""
    uploader: str = ""
    capabilities: dict[str, bool] = Field(default_factory=dict)
    subtitle_tracks: list[SubtitleTrackOut] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class SourceResolveOut(BaseModel):
    descriptor: SourceDescriptorOut
    source_id: str
    media_id: str
    course_id: str
    episode_id: str


class AnchorOut(BaseModel):
    id: int = 0
    start: float
    end: float
    timecode: str
    text: str
    section_title: str = ""
    source: str = ""


class ExplanationOut(BaseModel):
    id: str
    answer: str
    anchors: list[AnchorOut] = Field(default_factory=list)
    citations: list[AnchorOut] = Field(default_factory=list)
    concept: str = ""
    grounded: bool = False
    mode: str = "scaffold"
    degraded: bool = False
    level: str = ""
    strategy: str = ""
    source_kind: str = ""
    verdict: str = ""
    focus_text: str = ""


class ChatMessageOut(BaseModel):
    id: int
    run_id: str = ""
    role: Literal["user", "assistant"] = "assistant"
    content: str = ""
    source: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


class ChatHistoryOut(BaseModel):
    run_id: str = ""
    messages: list[ChatMessageOut] = Field(default_factory=list)


class RetellStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(default="", max_length=160)
    concept: str = Field(default="", max_length=80)
    explanation_id: str = Field(default="", max_length=160)
    source_text: str = Field(default="", max_length=4000)
    use_model: bool = Field(default=True, description="配置了模型时允许模型评判复述；失败自动退回本地判断")


class RetellAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=2000)
    use_model: bool = Field(default=True)


class RetellOut(BaseModel):
    id: str
    run_id: str = ""
    concept: str = ""
    status: Literal["active", "completed", "needs_review", "ended"] = "active"
    stage: int = 0
    step: int = 1
    total_steps: int = 3
    attempts: int = 0
    turn_count: int = 0
    question: str = ""
    feedback: str = ""
    verdict: str = ""
    score: int = 0
    can_continue: bool = True


class LearnerSignalOut(BaseModel):
    concept: str
    signal: str
    mastery: float
    confidence: float
    status: str
    seen_count: int
    evidence_id: int
    misconception_id: str = ""


class LearnerMeOut(BaseModel):
    profile: dict[str, Any] = Field(default_factory=dict)
    concepts: list[dict[str, Any]] = Field(default_factory=list)
    misconceptions: list[dict[str, Any]] = Field(default_factory=list)
    preferences: dict[str, Any] = Field(default_factory=dict)


class IngestionRequest(BaseModel):
    source: str = Field(min_length=1, max_length=2048, description="视频链接或本地路径")
    mode: str = Field(default="run", pattern="^(run|quick)$")
    idempotency_key: str | None = Field(default=None, max_length=128)
    scenario: str | None = Field(
        default=None,
        pattern="^(course|general|meeting|training)$",
        description="内容类型：general=通用课程，course=Go 编程课，meeting=会议纪要，training=培训手册",
    )


class SourceResolveRequest(BaseModel):
    source: str = Field(min_length=1, max_length=2048, description="视频链接或本地路径")
    metadata: dict[str, Any] | None = Field(default=None, description="可选的预取元数据（info.json 结构）")


class LearnerSignalRequest(BaseModel):
    concept: str = Field(min_length=1, max_length=80)
    signal: str = Field(min_length=1, max_length=40)
    source_ref: str = Field(default="api", max_length=160)
    media_id: str = Field(default="", max_length=160)
    score: float | None = Field(default=None, ge=0, le=1)
    detail: dict[str, Any] | None = None
    misconception_text: str = Field(default="", max_length=240)


class ExplanationHistoryTurn(BaseModel):
    """One prior chat turn attached to an explanation request.

    The tutor service still runs ``clean_history`` (control-char stripping,
    injection sanitization, per-turn and total length caps); this model only
    enforces the wire shape so malformed payloads fail at the API boundary.
    """

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(default="", max_length=400)


class FocusCaptureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image: str = Field(..., max_length=12_000_000, description="PNG/JPEG/WebP 裁剪图 base64，可带 data:URL 前缀；解码后 ≤6MB")
    mode: Literal["auto", "ocr", "vlm"] = "auto"
    instruction: str = Field(default="", max_length=500)


class FocusCaptureOut(BaseModel):
    ok: bool
    text: str = ""
    source: Literal["ocr", "vlm", "none"] = "none"
    fallback: bool = False
    warnings: list[str] = Field(default_factory=list)
    vision_configured: bool = False
    mode: str = "auto"
    error: str = ""


class ScreenShotOut(BaseModel):
    """Local full-screen capture result: JPEG data URL or a readable failure."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    image: str = ""
    error: str = ""


class ExplanationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)
    media_id: str = Field(default="", max_length=160)
    playhead: float | None = Field(default=None, ge=0, le=1e7)
    concept: str = Field(default="", max_length=80)
    top_k: int = Field(default=3, ge=1, le=8)
    use_model: bool = Field(default=False, description="配置了文本模型时允许调用真实模型；失败自动降级 scaffold")
    focus_text: str = Field(default="", max_length=2000)
    focus_context: dict[str, Any] | None = None
    level: str = Field(default="", pattern="^(L[1-4])?$")
    strategy: str = Field(default="", pattern="^(what|why|plain|example)?$")
    source_kind: str = Field(default="", pattern="^(video|code|text|screen)?$")
    history: list[ExplanationHistoryTurn] | None = Field(default=None, max_length=8)
    image: str = Field(default="", max_length=12_000_000, description="网页圈选裁剪图的 data URL 或 base64；直接交给视觉模型，不做 OCR")


class ExplanationEffectiveOut(BaseModel):
    style: str
    analogy: bool
    length: str


class ExplanationPreferencesOut(BaseModel):
    preferences: dict[str, Any] = Field(default_factory=dict)
    effective: ExplanationEffectiveOut


class ExplanationPreferencesPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    style: Literal["conclusion_first", "derivation_first"] | None = None
    analogy: StrictBool | None = None
    length: Literal["brief", "normal", "detailed"] | None = None


class ReviewAttemptBriefOut(BaseModel):
    at: str
    result: str


class ReviewItemOut(BaseModel):
    item_key: str
    question: str = ""
    answer: str = ""
    concept: str = ""
    due_at: str | None = None
    interval_days: float = 1.0
    ease: float = 2.5
    last_result: str = "wrong"
    stage: str = "due"
    due_in_days: int = 0
    source_ref: str = ""
    source_run_id: str = ""
    source_href: str = ""
    source_title: str = ""
    times_reviewed: int = 0
    correct_count: int = 0
    last_reviewed_at: str | None = None
    next_due_at: str | None = None
    starred: bool = False
    needs_work: bool = False
    recent_attempts: list[ReviewAttemptBriefOut] = Field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""


class FocusDayOut(BaseModel):
    date: str
    minutes: float = 0.0


class StudyBreakdownOut(BaseModel):
    manual_minutes: float = 0.0
    auto_minutes: float = 0.0
    by_source: dict[str, float] = Field(default_factory=dict)


class FocusStatsOut(BaseModel):
    today_minutes: float = 0.0
    week_minutes: float = 0.0
    streak_days: int = 0
    days: list[FocusDayOut] = Field(default_factory=list)
    breakdown: StudyBreakdownOut = Field(default_factory=StudyBreakdownOut)


class ReviewStatsOut(BaseModel):
    pending_count: int = 0
    due_count: int = 0
    scheduled_count: int = 0
    mastered_count: int = 0
    answered_today: int = 0
    correct_today: int = 0
    pending: int = 0
    due: int = 0
    scheduled: int = 0
    mastered: int = 0
    starred: int = 0
    needs_work: int = 0


class WeakConceptOut(BaseModel):
    name: str
    mastery: float = 0.0
    confidence: float = 0.0
    seen_count: int = 0
    status: str = ""
    last_at: str = ""
    open_misconceptions: int = 0
    # 证据来源：review 复盘答错过 / quiz 小测练习作答过 / marked 标记过没懂 / seen 见过一次。
    evidence: list[str] = Field(default_factory=list)
    source_href: str = ""


class MisconceptionOut(BaseModel):
    id: str
    concept: str
    text: str
    trigger_example: str = ""
    media_id: str = ""
    updated_at: str = ""
    source_href: str = ""


class ReviewOverviewOut(BaseModel):
    pending: list[ReviewItemOut] = Field(default_factory=list)
    mastered: list[ReviewItemOut] = Field(default_factory=list)
    bank: list[ReviewItemOut] = Field(default_factory=list)
    all_items: list[ReviewItemOut] = Field(default_factory=list)
    stats: ReviewStatsOut = Field(default_factory=ReviewStatsOut)
    focus: FocusStatsOut = Field(default_factory=FocusStatsOut)
    weak_concepts: list[WeakConceptOut] = Field(default_factory=list)
    misconceptions: list[MisconceptionOut] = Field(default_factory=list)


class ReviewAttemptRequest(BaseModel):
    result: str = Field(pattern="^(remembered|forgot)$")


class ReviewAttemptOut(BaseModel):
    item: ReviewItemOut
    result: str
    next_due_at: str
    interval_days: float
    ease: float
    last_result: str


class ReviewMasteredRequest(BaseModel):
    mastered: bool = True


class QuizRequest(BaseModel):
    run_id: str = Field(default="", max_length=160)


class QuizQuestionOut(BaseModel):
    key: str
    title: str = ""
    prompt: str
    options: list[str] = Field(default_factory=list)
    certainty: str = "confirmed"
    reason: str = ""


class QuizOut(BaseModel):
    run_id: str
    title: str = ""
    course: str = ""
    source_href: str = ""
    questions: list[QuizQuestionOut] = Field(default_factory=list)


class QuizGradeRequest(BaseModel):
    run_id: str = Field(min_length=1, max_length=160)
    question_key: str = Field(min_length=1, max_length=160)
    selected_index: int = Field(ge=0, le=20)


class QuizGradeOut(BaseModel):
    correct: bool | None = None
    verdict: str
    answer_index: int | None = None
    answer_text: str = ""
    explanation: str = ""
    source_anchor: str = ""
    source_href: str = ""


class ReviewFlagRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    starred: StrictBool | None = None
    needs_work: StrictBool | None = None


class StudyHeartbeatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["classroom", "review", "quiz", "focus", "auto"]
    run_id: str = Field(default="", max_length=160)
    seconds: float = Field(ge=0, le=3600)
    client_id: str = Field(default="", max_length=80)
    seq: int | None = Field(default=None, ge=0, le=10_000_000)


class StudyHeartbeatOut(BaseModel):
    ok: bool
    accepted_seconds: float
    today_minutes: float


class StudyStatsOut(BaseModel):
    today_minutes: float = 0.0
    week_minutes: float = 0.0
    streak_days: int = 0
    days: list[FocusDayOut] = Field(default_factory=list)
    breakdown: StudyBreakdownOut = Field(default_factory=StudyBreakdownOut)