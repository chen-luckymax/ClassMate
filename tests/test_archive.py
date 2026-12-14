"""Archive tests.

Two things matter here: the slice given to the model stays small and only
contains what the learner actually expressed, and a broken archive degrades the
note instead of killing the run.
"""

from classmate.archive import Archive, render_teaching_context
from classmate.config import Settings


def _settings(tmp_path):
    return Settings(data_dir=tmp_path)


def _archive(tmp_path):
    return Archive(_settings(tmp_path), path=tmp_path / "classmate.db")


def test_schema_is_idempotent(tmp_path):
    path = tmp_path / "classmate.db"
    for _ in range(3):
        with Archive(_settings(tmp_path), path=path) as arc:
            assert arc.available()
    assert path.exists()


def test_feedback_is_stored_with_dimension(tmp_path):
    with _archive(tmp_path) as arc:
        fid = arc.add_feedback(
            run_id="run1",
            section_key="06_2",
            quote="这一节解决什么问题：数组下标从 0 开始……",
            comment="铺垫太长了，直接给我代码",
            dimension="layout",
        )
        assert fid > 0
        rows = arc.feedback_by_id([fid])
        assert rows[0]["comment"] == "铺垫太长了，直接给我代码"
        assert rows[0]["dimension"] == "layout"


def test_unknown_dimension_falls_back_to_other(tmp_path):
    with _archive(tmp_path) as arc:
        fid = arc.add_feedback(comment="说不上来哪里怪", dimension="vibes")
        assert arc.feedback_by_id([fid])[0]["dimension"] == "other"


def test_pending_rule_is_not_injected_until_activated(tmp_path):
    with _archive(tmp_path) as arc:
        rid = arc.add_rule("结论先行，每段不超过三句", dimension="layout", status="pending")
        assert arc.active_rules() == []
        assert arc.set_rule_status(rid, "active") is True
        active = arc.active_rules()
        assert len(active) == 1
        assert active[0]["rule"] == "结论先行，每段不超过三句"


def test_active_rules_respect_scope_and_limit(tmp_path):
    with _archive(tmp_path) as arc:
        arc.add_rule("全局规则一", dimension="tone", status="active", strength=0.9)
        arc.add_rule("全局规则二", dimension="depth", status="active", strength=0.7)
        arc.add_rule("Go 课专用", dimension="focus", scope="course:Go 并发", status="active", strength=0.95)
        global_only = arc.active_rules(scope="global", limit=6)
        assert {r["rule"] for r in global_only} == {"全局规则一", "全局规则二"}
        with_course = arc.active_rules(scope="course:Go 并发", limit=6)
        assert "Go 课专用" in {r["rule"] for r in with_course}
        assert len(arc.active_rules(limit=1)) == 1


def test_new_active_rule_weakens_old_one_in_same_dimension(tmp_path):
    with _archive(tmp_path) as arc:
        first = arc.add_rule("要点列表，不要段落", dimension="layout", status="active", strength=0.8)
        arc.add_rule("还是段落更好，但每段要短", dimension="layout", status="active", strength=0.6)
        rows = {r["id"]: r for r in arc.all_rules()}
        assert rows[first]["strength"] < 0.8


def test_rules_keep_evidence_ids(tmp_path):
    with _archive(tmp_path) as arc:
        f1 = arc.add_feedback(comment="太啰嗦", dimension="length")
        f2 = arc.add_feedback(comment="这段可以删", dimension="length")
        arc.add_rule("每节正文不超过 400 字", dimension="length", status="active", evidence_ids=[f1, f2])
        rule = arc.active_rules()[0]
        assert rule["evidence_ids"] == [f1, f2]


def test_pitfall_matching_prefers_relevant(tmp_path):
    with _archive(tmp_path) as arc:
        arc.add_pitfall("invalid character U+FF0C", cause="中文逗号", concept="语法")
        arc.add_pitfall("declared and not used: x", cause="变量造了不用", concept="变量")
        hits = arc.related_pitfalls("逗号", limit=2)
        assert hits[0]["error"] == "invalid character U+FF0C"
        assert hits[0]["hit_count"] == 1


def test_pitfall_hit_count_increments(tmp_path):
    with _archive(tmp_path) as arc:
        arc.add_pitfall("undefined: fmt.Println", concept="import")
        arc.add_pitfall("undefined: fmt.Println", concept="import")
        rows = arc.related_pitfalls("undefined", limit=1)
        assert rows[0]["hit_count"] == 2


def test_concept_strength_is_clamped(tmp_path):
    with _archive(tmp_path) as arc:
        arc.upsert_concept("map", status="learned", delta=5.0)
        arc.upsert_concept("map", status="learned", delta=5.0)
        rows = arc.related_concepts(["map"])
        assert rows[0]["strength"] == 1.0
        assert rows[0]["seen_count"] == 2


def test_context_slice_is_small_and_structured(tmp_path):
    with _archive(tmp_path) as arc:
        for i in range(20):
            arc.add_feedback(comment=f"意见 {i}", dimension="layout", sentiment="dislike")
        for i in range(12):
            arc.add_rule(f"规则 {i}", dimension="layout", status="active", strength=0.3 + i * 0.05)
        arc.upsert_concept("slice", status="learning")
        ctx = arc.context_for_section(video_id="bv1", section_key="03_1", concepts=["slice"])
        assert len(ctx["rules"]) <= 6
        assert len(ctx["pitfalls"]) <= 4
        assert len(ctx["recent_feedback"]) <= 5
        assert ctx["concepts"][0]["name"] == "slice"


def test_render_context_includes_rules_and_recent_complaints(tmp_path):
    with _archive(tmp_path) as arc:
        fid = arc.add_feedback(quote="先跑起来：a := 1", comment="这段代码注释太多", dimension="layout")
        arc.add_rule("代码块里只留关键注释", dimension="layout", status="active", evidence_ids=[fid])
        arc.add_pitfall("cannot use nil as int value", cause="零值判断", concept="nil")
        ctx = arc.context_for_section(concepts=["nil"])
        text = render_teaching_context(ctx)
        assert "代码块里只留关键注释" in text
        assert "cannot use nil as int value" in text
        assert "这段代码注释太多" in text


def test_render_context_degrades_when_empty(tmp_path):
    with _archive(tmp_path) as arc:
        text = render_teaching_context(arc.context_for_section())
        assert "默认风格" in text


def test_broken_path_does_not_raise(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    with Archive(_settings(tmp_path), path=blocker / "classmate.db") as arc:
        assert arc.available() is False
        assert arc.add_feedback(comment="x") == 0
        assert arc.active_rules() == []
        assert arc.context_for_section()["rules"] == []
        arc.upsert_concept("x")  # must not raise
        arc.add_pitfall("y")
        assert arc.style_digest()["active"] == []


def test_style_digest_is_readable(tmp_path):
    with _archive(tmp_path) as arc:
        arc.add_rule("用表格对比 Python 和 Go", dimension="layout", status="active")
        arc.add_rule("先给结论再解释", dimension="tone", status="pending")
        arc.upsert_concept("指针", status="confused")
        digest = arc.style_digest()
        assert [r["rule"] for r in digest["active"]] == ["用表格对比 Python 和 Go"]
        assert [r["rule"] for r in digest["pending"]] == ["先给结论再解释"]
        assert digest["concepts_confused"][0]["name"] == "指针"


def test_video_and_sections_round_trip(tmp_path):
    with _archive(tmp_path) as arc:
        arc.record_video("BV1xx", title="数组", course="Go 并发", episode=6, duration=600, source="local")
        arc.record_sections("BV1xx", [{"section_key": "06_2", "title": "下标从 0 开始", "start": 328, "end": 365}])
        arc.record_sections("BV1xx", [{"section_key": "06_2", "title": "下标从 0 开始", "start": 328, "end": 366}])
        rows = arc._query("SELECT * FROM sections WHERE video_id = ?", ("BV1xx",))
        assert len(rows) == 1
        assert rows[0]["end"] == 366
