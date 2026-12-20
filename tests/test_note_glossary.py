"""Glossary extraction: clean terms, short explanations, mastery merge."""

from __future__ import annotations

from classmate.note_glossary import build_glossary

NOTE = """# 17.结构体tag

一句话：学完这几招，能把一个 Go 结构体转成前端要的 JSON。

## 1. 把结构体转成 JSON

怎么写：先建一个结构体变量，再调 `json.Marshal`，它把结构体变成一串字节，第二个返回值是出错信息。

## 2. 用 tag 改 JSON 里的字段名

怎么写：在字段后面加反引号，里面写 `json:"name"`。

## 3. 用 `-` 让某个字段不转出去

怎么写：tag 里写 `json:"-"`，一个减号，打包机直接跳过这个字段。

## 4. 用 `omitempty` 丢掉空值

怎么写：在 tag 里名字后面加逗号，再写 `omitempty`，比如 `json:"age,omitempty"`。
"""


def test_glossary_collects_code_terms_and_chinese_terms():
    glossary = build_glossary(NOTE)
    terms = [item["term"] for item in glossary]
    assert "json.Marshal" in terms
    assert 'json:"-"' in terms
    assert "omitempty" in terms
    assert "结构体 tag" in terms
    # No ASR sentence, no filler, no quiz title in the term list.
    for term in terms:
        assert "怎么写" not in term
        assert "对吧" not in term
        assert len(term) <= 24


def test_glossary_explanations_are_short_and_from_note():
    glossary = build_glossary(NOTE)
    by_term = {item["term"]: item for item in glossary}
    marshal = by_term["json.Marshal"]
    assert marshal["explanation"]
    assert len(marshal["explanation"]) <= 60
    assert "字节" in marshal["explanation"]
    dash = by_term['json:"-"']
    assert "减号" in dash["explanation"] or "跳过" in dash["explanation"]
    # Mixed CJK+latin label gets a deterministic explanation from prose.
    assert by_term["结构体 tag"]["explanation"]
    for item in glossary:
        assert len(item["explanation"]) <= 60


def test_glossary_merges_mastery_and_defaults_to_zero():
    glossary = build_glossary(NOTE, mastery_by_term={"json.Marshal": 0.72, "omitempty": 0.4})
    by_term = {item["term"]: item for item in glossary}
    assert by_term["json.Marshal"]["mastery"] == 0.72
    assert by_term["omitempty"]["mastery"] == 0.4
    assert by_term["结构体 tag"]["mastery"] == 0.0


def test_glossary_empty_note_yields_empty_list():
    assert build_glossary("") == []
    assert build_glossary("# 只有标题\n") == []


def test_glossary_drops_field_names_and_demo_values():
    note = """## 1. 示例

把 `Name` 改成 `name`，tag 写成 `json:"张三"`，再调用 `u.Name`。
"""
    glossary = build_glossary(note)
    terms = [item["term"] for item in glossary]
    assert "Name" not in terms
    assert "name" not in terms
    assert "u.Name" not in terms
    assert not any("张三" in term for term in terms)
