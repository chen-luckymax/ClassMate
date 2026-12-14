from __future__ import annotations

from pathlib import Path

from PIL import Image

from classmate.code_image import extract_first_code_block, render_code_image
from scripts.compose_process_image import compose


def test_extract_first_code_block() -> None:
    note = "# 标题\n\n```go\npackage main\n```\n"
    lang, code = extract_first_code_block(note, "go")
    assert lang == "go"
    assert code == "package main"


def test_render_code_image_creates_readable_png(tmp_path: Path) -> None:
    output = tmp_path / "code.png"
    code = 'package main\n\nimport "fmt"\n\nfunc main() {\n\tfmt.Println("你好", 1)\n}\n'
    render_code_image(code, output, title="map_demo.go", language="go", font_size=18)
    assert output.exists()
    assert output.stat().st_size > 1000
    with Image.open(output) as image:
        assert image.format == "PNG"
        assert image.width >= 700
        assert image.height >= 180


def test_compose_process_images(tmp_path: Path) -> None:
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    Image.new("RGB", (800, 300), (255, 255, 255)).save(first)
    Image.new("RGB", (800, 300), (240, 240, 240)).save(second)
    output = tmp_path / "process.jpg"
    compose([first, second], ["定义", "取值与输出"], output, title="完整过程", width=800)
    assert output.exists()
    with Image.open(output) as image:
        assert image.height > 700
        assert image.width > 800