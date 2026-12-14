from __future__ import annotations

import base64
import html
import json
import re
from pathlib import Path


def image_uri(path: Path) -> str:
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def inline(text: str, base: Path) -> str:
    placeholders: dict[str, str] = {}

    def img(match: re.Match[str]) -> str:
        alt, rel = match.group(1), match.group(2).strip()
        path = base / rel
        if not path.exists():
            return f"<span class='missing'>[missing image: {html.escape(rel)}]</span>"
        key = f"@@CMIMG{len(placeholders)}@@"
        placeholders[key] = (
            f"<figure><img src='{image_uri(path)}' alt='{html.escape(alt)}' />"
            f"<figcaption>{html.escape(alt)}</figcaption></figure>"
        )
        return key

    text = re.sub(r"!\[(.*?)\]\(([^)\n]+)\)", img, text)
    text = html.escape(text, quote=False)
    for key, value in placeholders.items():
        text = text.replace(key, value)
    text = re.sub(r"<a id=\"[^\"]+\"></a>", "", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\[([0-9]{1,2}:[0-9]{2})\]", r"<span class='ts'>\1</span>", text)
    return text


def markdown_to_html(md: str, base: Path) -> str:
    lines = md.splitlines()
    out: list[str] = []
    in_code = False
    code_lang = ""
    code: list[str] = []
    list_open = False
    for line in lines:
        if line.startswith("```"):
            if in_code:
                out.append(f"<pre><code class='language-{html.escape(code_lang)}'>{html.escape(chr(10).join(code))}</code></pre>")
                in_code = False
                code = []
                code_lang = ""
            else:
                in_code = True
                code_lang = line[3:].strip()
            continue
        if in_code:
            code.append(line)
            continue
        stripped = line.strip()
        if not stripped:
            if list_open:
                out.append("</ul>")
                list_open = False
            continue
        if stripped == "---":
            if list_open:
                out.append("</ul>"); list_open = False
            out.append("<hr/>")
            continue
        if stripped.startswith(">"):
            if stripped.startswith("> [!WARNING]"):
                continue
            out.append(f"<blockquote>{inline(stripped[1:].strip(), base)}</blockquote>")
            continue
        if stripped.startswith("- "):
            if not list_open:
                out.append("<ul>"); list_open = True
            out.append(f"<li>{inline(stripped[2:], base)}</li>")
            continue
        if list_open:
            out.append("</ul>"); list_open = False
        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            content = stripped[level:].strip()
            ident = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "-", content).strip("-")[:60]
            out.append(f"<h{min(level, 3)} id='{html.escape(ident)}'>{inline(content, base)}</h{min(level, 3)}>")
        else:
            out.append(f"<p>{inline(stripped, base)}</p>")
    if list_open:
        out.append("</ul>")
    if in_code:
        out.append(f"<pre><code>{html.escape(chr(10).join(code))}</code></pre>")
    return "\n".join(out)


def export(run_dir: Path, output: Path) -> None:
    run_dir = run_dir.resolve()
    note = (run_dir / "note.md").read_text(encoding="utf-8")
    timeline = json.loads((run_dir / "timeline.json").read_text(encoding="utf-8"))
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    body = markdown_to_html(note, run_dir)
    approved = timeline.get("approved", [])
    frame_cards = []
    for frame in approved:
        path = run_dir / frame["markdown_path"]
        if path.exists():
            frame_cards.append(
                f"<div class='frame'><img src='{image_uri(path)}'/><b>{html.escape(frame.get('time',''))} · {html.escape(frame.get('caption_hint',''))}</b>"
                f"<small>{html.escape(frame.get('review_mode',''))} · {html.escape(frame.get('reason',''))}</small></div>"
            )
    metrics = report.get("curation", {})
    critic = report.get("critic", {})
    warnings = report.get("warnings", [])
    retry_rate = metrics.get("retry_success_rate")
    retry_text = "??" if retry_rate is None else str(retry_rate)
    page = f"""<!doctype html>
<html lang='zh-CN'><head><meta charset='utf-8'/>
<meta name='viewport' content='width=device-width,initial-scale=1'/>
<title>ClassMate Preview</title>
<style>
:root{{--ink:#18201e;--muted:#6d7771;--paper:#f6f2e9;--card:#fffdf7;--line:#ded7c8;--accent:#c74b2d;--teal:#116b63}}
*{{box-sizing:border-box}} body{{margin:0;background:radial-gradient(circle at 15% 0%,#fffaf0 0,#f6f2e9 45%,#eee9dd 100%);color:var(--ink);font-family:'Microsoft YaHei','Noto Sans SC',sans-serif;line-height:1.72}}
.wrap{{max-width:1680px;margin:0 auto;padding:38px 44px 70px}}
.kicker{{color:var(--accent);letter-spacing:.18em;font-size:12px;font-weight:800;text-transform:uppercase}}
h1{{font-family:'Noto Serif SC','Microsoft YaHei',serif;font-size:46px;line-height:1.12;margin:8px 0 12px}}
.sub{{color:var(--muted);max-width:780px;margin-bottom:24px}}
.badges{{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:28px}}
.badge{{border:1px solid var(--line);background:var(--card);padding:5px 12px;border-radius:999px;font-size:12px;font-weight:700}}
.ok{{color:var(--teal);border-color:#b8d7cf;background:#edf8f3}} .warn{{color:#9a5b16;border-color:#ead0a4;background:#fff7e8}}
.layout{{display:grid;grid-template-columns:320px minmax(620px,1fr) 310px;gap:26px;align-items:start}}
.panel{{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:24px;box-shadow:0 18px 50px rgba(64,50,30,.06)}}
.panel h2{{font-family:'Noto Serif SC','Microsoft YaHei',serif;margin:0 0 14px;font-size:22px}}
.note{{padding:42px 52px}} .note h1{{font-size:40px}} .note h2{{margin-top:36px;border-top:1px solid var(--line);padding-top:26px}} .note h3{{margin-top:28px}}
.note p{{margin:12px 0}} .note code{{font-family:Consolas,monospace;background:#f0eadc;padding:2px 6px;border-radius:6px;font-size:.92em}}
.note pre{{background:#17211f;color:#edf5ef;border-radius:14px;padding:20px;overflow:auto;font-size:14px;line-height:1.65}} .note pre code{{background:none;padding:0;color:inherit}}
.note blockquote{{margin:18px 0;padding:12px 18px;border-left:4px solid var(--accent);background:#fff7ee;color:var(--muted);border-radius:0 12px 12px 0}}
.note figure{{margin:22px 0}} .note img{{width:100%;border:1px solid var(--line);border-radius:14px}} figcaption{{font-size:12px;color:var(--muted);margin-top:6px}}
.note .ts{{color:var(--accent);font-weight:800;border-bottom:1px dashed var(--accent)}} .missing{{color:#a33;font-size:12px}}
.frame{{border:1px solid var(--line);border-radius:14px;padding:10px;margin-bottom:14px;background:#fffefa}} .frame img{{width:100%;border-radius:10px;display:block}} .frame b{{display:block;font-size:13px;margin:8px 0 2px}} .frame small{{display:block;color:var(--muted);font-size:11px;line-height:1.5}}
.metric{{border-left:3px solid var(--accent);padding:2px 0 2px 12px;margin:14px 0}} .metric b{{display:block;font-size:20px}} .metric small{{color:var(--muted)}}
.warning{{background:#fff7e8;border:1px solid #ead0a4;border-radius:12px;padding:12px;color:#7c531f;font-size:12px;margin-top:12px}}
.footer{{margin-top:22px;color:var(--muted);font-size:11px}}
@media(max-width:1100px){{.layout{{grid-template-columns:1fr}} .note{{padding:26px}}}}
</style></head><body><div class='wrap'>
<div class='kicker'>ClassMate · static verification preview</div>
<h1>{html.escape(str(timeline.get('title','ClassMate 笔记')))}</h1>
<div class='sub'>这是从真实运行目录导出的静态预览，用来检查排版、图片引用和审图痕迹。它不是另一个模型生成的结果。</div>
<div class='badges'><span class='badge ok'>{html.escape(str(report.get('status','completed')))}</span><span class='badge'>{len(timeline.get('sections',[]))} 节</span><span class='badge'>{len(approved)} 张通过审核</span><span class='badge warn'>配图有用率仍需人工测</span></div>
<div class='layout'>
<div class='panel'><h2>审图痕迹</h2>{''.join(frame_cards) or '<p>没有通过审核的图。</p>'}</div>
<div class='panel note'>{body}</div>
<div class='panel'><h2>自动质检</h2>
<div class='metric'><b>{critic.get('pass',0)}/{critic.get('sections',0)}</b><small>Critic 通过</small></div>
<div class='metric'><b>{metrics.get('keep',0)} / {metrics.get('drop',0)}</b><small>keep / drop</small></div>
<div class='metric'><b>{retry_text}</b><small>retry 成功率</small></div>
<div class='warning'>{'<br/>'.join(html.escape(str(w)) for w in warnings) or '无警告'}</div>
<p style='font-size:12px;color:var(--muted)'>这个预览把 note.md 与本目录的图片内联，方便直接发给人看。原始数据仍是 note.md / timeline.json / report.json。</p>
</div></div>
<div class='footer'>Generated by scripts/export_preview.py · source: {html.escape(str(run_dir))}</div>
</div></body></html>"""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(page, encoding="utf-8")
    print(output)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir")
    parser.add_argument("output", nargs="?")
    args = parser.parse_args()
    run_dir = Path(args.run_dir)
    output = Path(args.output) if args.output else run_dir / "preview.html"
    export(run_dir, output)
