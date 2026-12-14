from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from classmate.code_image import extract_first_code_block, render_code_image


def main() -> int:
    parser = argparse.ArgumentParser(description="把 Markdown 笔记中的代码块渲染成 PNG，不需要视觉模型。")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--note", help="包含 fenced code block 的 Markdown 文件")
    source.add_argument("--code-file", help="直接指定代码文件")
    parser.add_argument("--output", required=True, help="输出 PNG 路径")
    parser.add_argument("--source-out", help="可选：同时保存一份可复制源码")
    parser.add_argument("--language", default="go")
    parser.add_argument("--title", default="code")
    parser.add_argument("--font-size", type=int, default=24)
    args = parser.parse_args()

    code: str
    if args.note:
        note = Path(args.note).read_text(encoding="utf-8")
        language, code = extract_first_code_block(note, args.language)
        if language:
            args.language = language
    else:
        code = Path(args.code_file).read_text(encoding="utf-8")

    output = Path(args.output)
    render_code_image(code, output, title=args.title, language=args.language, font_size=args.font_size)
    if args.source_out:
        source_out = Path(args.source_out)
        source_out.parent.mkdir(parents=True, exist_ok=True)
        source_out.write_text(code.rstrip() + "\n", encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "image": str(output.resolve()),
        "bytes": output.stat().st_size,
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "language": args.language,
        "source": args.source_out or "",
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())