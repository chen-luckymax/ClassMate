from pathlib import Path

import pytest

if not __import__("importlib").util.find_spec("streamlit"):
    pytest.skip("streamlit not installed in this interpreter", allow_module_level=True)

from streamlit.testing.v1 import AppTest


def test_ui_renders_empty_state(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSMATE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CLASSMATE_ENABLE_OCR", "false")
    app = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "ui" / "app.py"), default_timeout=30)
    app.run()
    assert not app.exception
    text = " ".join(str(x.value) for x in app.markdown)
    assert "ClassMate" in text or "ClassMate" in " ".join(str(x.value) for x in app.caption)
