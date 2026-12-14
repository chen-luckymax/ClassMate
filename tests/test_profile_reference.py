"""Regression tests for learner-profile reference detection.

The old check was a bare ``ref in text`` substring test, so a learner whose
known languages included ``go`` got "引用了画像" from ordinary English words
such as ``algorithm`` / ``good``. Latin terms now match on word boundaries;
Chinese concepts keep substring matching because Chinese has no spaces.
"""

from classmate.critic import _mentions, check_profile_reference


def test_short_language_name_does_not_match_inside_english_words():
    assert _mentions("this algorithm is good and readable", "go") is False
    ok, detail = check_profile_reference(
        "This algorithm is good and readable.",
        {"known_languages": ["go"]},
    )
    assert ok is False
    assert "没有引用" in detail


def test_short_language_name_matches_as_a_whole_word():
    assert _mentions("we write it in go today", "go") is True
    # Identifier-adjacent punctuation is a boundary; underscore/alnum is not.
    assert _mentions("用 go 写一个服务", "go") is True
    assert _mentions("golang is different", "go") is False


def test_chinese_concept_uses_substring_match():
    ok, _ = check_profile_reference(
        "这一节讲结构体嵌入和方法集。",
        {"learned_concepts": ["结构体"]},
    )
    assert ok is True


def test_pitfall_strings_are_collected_from_profile():
    ok, _ = check_profile_reference(
        "报错 declared and not used: x 表示变量声明了却没用。",
        {"pitfalls_hit": [{"error": "declared and not used: x", "cause": "未使用"}]},
    )
    assert ok is True


def test_empty_profile_skips_the_check():
    ok, detail = check_profile_reference("任意笔记", {})
    assert ok is True
    assert "为空" in detail
