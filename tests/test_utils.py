from __future__ import annotations

import json
from pathlib import Path

from classmate.utils import chat_link, escape_model_html, extract_json_object, format_timestamp, parse_timestamp, normalize_compare_text, sanitize_html


def test_timestamp_roundtrip():
    assert format_timestamp(332) == "05:32"
    assert parse_timestamp("05:32") == 332
    assert format_timestamp(3723) == "01:02:03"


def test_extract_json_from_fence():
    assert extract_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json_object('prefix {"a": {"b": 2}} suffix') == {"a": {"b": 2}}


def test_escape_model_html_keeps_markdown_syntax():
    escaped = escape_model_html('<script>alert(1)</script> **bold** [05:32]')
    assert "<script>" not in escaped
    assert "&lt;script>" in escaped
    assert "**bold**" in escaped


def test_normalize_compare_text():
    assert normalize_compare_text(" Hello   World ") == "helloworld"


def test_sanitize_html_allowlists_generated_markup():
    raw = (
        '<p>hello <strong>world</strong>'
        '<script>alert(1)</script>'
        '<img src="data:image/png;base64,AAAA" alt="a" onerror="x" />'
        '<a href="javascript:alert(1)" class="ts">bad</a>'
        '<span class="ts" style="color:red">ok</span></p>'
    )
    out = sanitize_html(raw)
    assert "hello world" in out
    assert "alert(1)" not in out
    assert '<img src="data:image/png;base64,AAAA" alt="a" />' in out
    assert "onerror" not in out
    assert '<a class="ts">bad</a>' in out
    assert '<span class="ts">ok</span>' in out
    assert "style=" not in out


def test_sanitize_html_keeps_escaped_model_text():
    raw = "&lt;script&gt;alert(1)&lt;/script&gt; **bold** [05:32]"
    out = sanitize_html(raw)
    assert out == raw


def test_chat_link_escapes_html_and_links_timestamps():
    out = chat_link("<img src=x onerror=alert(1)> 看 [05:32]", "run-1")
    assert "<img" not in out
    assert "&lt;img" in out
    assert '<a class="ts" href="?run=run-1&amp;t=332">05:32</a>' in out


def test_chat_link_escapes_run_id_in_href():
    out = chat_link("[00:01]", 'run" onclick="bad')
    assert ' onclick="' not in out
    assert "&quot;" in out


