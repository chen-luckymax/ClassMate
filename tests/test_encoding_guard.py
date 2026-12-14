from pathlib import Path


def test_no_literal_question_mark_placeholders_in_user_facing_sources():
    root = Path(__file__).resolve().parent.parent
    for rel in ["ui/app.py", "classmate/curator.py", "scripts/export_preview.py"]:
        text = (root / rel).read_text(encoding="utf-8")
        assert "???" not in text, rel
