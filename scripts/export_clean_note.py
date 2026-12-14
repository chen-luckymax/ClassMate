from __future__ import annotations

import argparse
import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from export_preview import markdown_to_html


def export(note_path: Path, output: Path) -> None:
    note_path = note_path.resolve()
    body = markdown_to_html(note_path.read_text(encoding="utf-8"), note_path.parent)
    title = note_path.stem
    page = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>{html.escape(title)}</title>
<style>
:root{{--ink:#18201e;--muted:#69736d;--paper:#f4f0e7;--card:#fffdf8;--line:#ddd5c7;--accent:#c74b2d;--teal:#116b63}}
*{{box-sizing:border-box}} body{{margin:0;background:radial-gradient(circle at 15% 0%,#fffaf0 0,#f4f0e7 45%,#ece6d9 100%);color:var(--ink);font-family:'Microsoft YaHei','Noto Sans SC',sans-serif;line-height:1.85}}
.wrap{{max-width:1040px;margin:0 auto;padding:44px 24px 80px}}
.note{{background:var(--card);border:1px solid var(--line);border-radius:22px;padding:48px 64px;box-shadow:0 24px 70px rgba(64,50,30,.10)}}
h1{{font-family:'Noto Serif SC','Microsoft YaHei',serif;font-size:42px;line-height:1.15;margin:0 0 28px;letter-spacing:-.03em}}
p{{margin:15px 0}} strong{{color:#111614}} code{{font-family:Consolas,'Microsoft YaHei',monospace;background:#f1ebdf;padding:2px 6px;border-radius:5px;font-size:.94em}}
img{{display:block;width:100%;height:auto;margin:24px auto 10px;border:1px solid var(--line);border-radius:14px;box-shadow:0 14px 32px rgba(40,30,15,.10)}}
ul{{padding-left:1.4em}} li{{margin:9px 0}} a{{color:var(--teal);text-decoration:none;border-bottom:1px dashed var(--teal)}}
blockquote{{margin:26px 0 0;padding:14px 18px;border-left:4px solid var(--accent);background:#fff6e9;color:#6f5a3c;border-radius:0 12px 12px 0;font-size:14px}}
hr{{border:0;border-top:1px solid var(--line);margin:30px 0}}
.missing{{color:#a33}} .ts{{color:var(--accent);font-weight:700}}
@media(max-width:720px){{.note{{padding:28px 22px;border-radius:16px}} h1{{font-size:30px}}}}
</style></head><body><div class="wrap"><article class="note">{body}</article></div></body></html>"""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(page, encoding="utf-8")
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="导出干净的、自包含图片的课堂笔记 HTML。")
    parser.add_argument("note")
    parser.add_argument("output", nargs="?")
    args = parser.parse_args()
    note = Path(args.note)
    out = Path(args.output) if args.output else note.with_suffix(".html")
    export(note, out)