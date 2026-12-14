"""Vision wiring tests at the HTTP payload level.

These tests do not mock our own client class: they run the real request-building
code against an httpx MockTransport and inspect what would actually be sent to
the provider (model id, image_url parts, JSON contract).
"""

import json

import httpx
import numpy as np
import pytest

from classmate.config import Settings
from classmate.critic import Critic
from classmate.llm import OpenAICompatibleClient
from classmate.models import SectionDraft, SectionSpec, SubtitleCue
from classmate.teacher import Teacher
from classmate.utils import imwrite_unicode


def _settings(tmp_path, **overrides):
    base = dict(
        data_dir=tmp_path,
        llm_base_url="http://text.local/v1",
        llm_api_key="text-key",
        text_model="text-model",
        vision_base_url="http://vision.local/v1",
        vision_api_key="vision-key",
        vision_model="doubao-seed-1-6-vision-250815",
        enable_vision=True,
    )
    base.update(overrides)
    return Settings(**base)


def _image(tmp_path):
    path = tmp_path / "frame.png"
    image = np.full((240, 480, 3), 250, dtype=np.uint8)
    image[40:200, 40:440] = 20
    assert imwrite_unicode(path, image)
    return str(path)


def test_vision_base_falls_back_to_text_endpoint(tmp_path):
    settings = _settings(tmp_path, vision_base_url="", vision_api_key="")
    assert settings.vision_base == "http://text.local/v1"
    assert settings.vision_key == "text-key"
    assert settings.vision_configured is True
    assert settings.vision_shared_with_text is True


def test_vision_base_can_point_elsewhere(tmp_path):
    settings = _settings(tmp_path)
    assert settings.vision_base == "http://vision.local/v1"
    assert settings.vision_shared_with_text is False


def test_teacher_sends_real_image_parts_when_vision_configured(tmp_path):
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "# Go map 课堂笔记\n\n**一句话**\n用 map 存键值对。"}}]})

    settings = _settings(tmp_path)
    text_client = OpenAICompatibleClient(settings, transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    vision_client = OpenAICompatibleClient.for_vision(settings, transport=httpx.MockTransport(handler))
    teacher = Teacher(settings, text_client, vision_client)
    frame = {"path": _image(tmp_path), "markdown_path": "images/frame.png", "t": 12, "time": "00:12", "caption_hint": "map 初始化"}
    section = SectionSpec(id="s1", index=1, start=0, end=60, title_hint="map", cues=[SubtitleCue(0, 5, "map 是什么")])
    teacher.generate_compact(video_title="Go map", duration=60, sections=[section], approved_frames=[frame], learner={})

    payload = captured["payload"]
    assert payload["model"] == "doubao-seed-1-6-vision-250815"
    content = payload["messages"][1]["content"]
    assert isinstance(content, list), "多模态消息必须是 content 数组"
    kinds = [part.get("type") for part in content]
    assert "image_url" in kinds
    image_part = next(part for part in content if part.get("type") == "image_url")
    assert image_part["image_url"]["url"].startswith("data:image/")
    assert "images/frame.png" in json.dumps(content, ensure_ascii=False)


def test_teacher_does_not_attach_images_without_vision(tmp_path):
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "# t\n\n**一句话**\nx"}}]})

    settings = _settings(tmp_path, enable_vision=False)
    text_client = OpenAICompatibleClient(settings, transport=httpx.MockTransport(handler))
    teacher = Teacher(settings, text_client, None)
    frame = {"path": _image(tmp_path), "markdown_path": "images/frame.png", "t": 12}
    section = SectionSpec(id="s1", index=1, start=0, end=60, title_hint="map", cues=[SubtitleCue(0, 5, "map")])
    teacher.generate_compact(video_title="Go map", duration=60, sections=[section], approved_frames=[frame], learner={})

    payload = captured["payload"]
    assert payload["model"] == "text-model"
    assert isinstance(payload["messages"][1]["content"], str)


def _draft(image_markdown: str) -> SectionDraft:
    return SectionDraft(id="s1", index=1, title="t", start=0, end=60, markdown=image_markdown)


def test_caption_check_flags_mismatch_via_vlm(tmp_path):
    image_path = _image(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["model"] == "doubao-seed-1-6-vision-250815"
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"match": False, "reason": "图里是终端报错，不是代码编辑器"}, ensure_ascii=False)}}]})

    settings = _settings(tmp_path)
    vision_client = OpenAICompatibleClient.for_vision(settings, transport=httpx.MockTransport(handler))
    critic = Critic(settings, vision_client)
    markdown = "**会踩的坑**\n无害\n\n![这是代码编辑器截图](images/frame.png)\n"
    frame_evidence = [{"markdown_path": "images/frame.png", "path": image_path, "caption_hint": "terminal", "ocr_text": "panic: x"}]
    report = critic.review(_draft(markdown), SectionSpec(id="s1", index=1, start=0, end=60, title_hint="t", cues=[]), {}, frame_evidence=frame_evidence)
    assert report["checks"]["images_match_text"] is False
    assert report["checks"]["images_match_mode"] == "vlm"
    assert any("不符" in issue for issue in report["issues"])


def test_caption_check_without_vision_is_labelled_heuristic(tmp_path):
    settings = _settings(tmp_path, enable_vision=False)
    critic = Critic(settings, None)
    markdown = "**会踩的坑**\n无害\n\n![terminal 报错截图](images/frame.png)\n"
    frame_evidence = [{"markdown_path": "images/frame.png", "path": _image(tmp_path), "caption_hint": "terminal 报错截图", "ocr_text": "panic: x"}]
    report = critic.review(_draft(markdown), SectionSpec(id="s1", index=1, start=0, end=60, title_hint="t", cues=[]), {}, frame_evidence=frame_evidence)
    assert report["checks"]["images_match_mode"] == "heuristic"
    assert any("启发式" in warning for warning in report["warnings"])


def test_caption_check_failure_does_not_fail_note_but_warns(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "quota"})

    settings = _settings(tmp_path)
    vision_client = OpenAICompatibleClient.for_vision(settings, transport=httpx.MockTransport(handler))
    critic = Critic(settings, vision_client)
    markdown = "**会踩的坑**\n无害\n\n![代码截图](images/frame.png)\n"
    frame_evidence = [{"markdown_path": "images/frame.png", "path": _image(tmp_path), "caption_hint": "代码", "ocr_text": "func main"}]
    report = critic.review(_draft(markdown), SectionSpec(id="s1", index=1, start=0, end=60, title_hint="t", cues=[]), {}, frame_evidence=frame_evidence)
    assert report["checks"]["images_match_text"] is True
    assert any("视觉核对请求失败" in warning for warning in report["warnings"])
