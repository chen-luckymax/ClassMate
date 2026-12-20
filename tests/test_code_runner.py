import tempfile
from pathlib import Path
import shutil

import pytest

from classmate.code_runner import (
    _can_run,
    _persistent_go_cache,
    _safe_env,
    append_go_outputs,
)


def test_can_run_rejects_unsafe_imports():
    ok, reason = _can_run(
        'package main\nimport (\n"fmt"\n"os"\n)\nfunc main(){ fmt.Println("x"); os.Remove("x") }\n'
    )
    assert ok is False
    assert "import" in reason


@pytest.mark.parametrize(
    "clause",
    [
        'import o "os"',
        'import . "os"',
        'import _ "os"',
        'import h "net/http"',
        'import e "os/exec"',
        "import `os`",
    ],
    ids=["alias", "dot", "blank", "http", "exec", "raw-string"],
)
def test_can_run_rejects_aliased_and_disguised_imports(clause):
    """The old line regex only saw `import "x"`, so aliases emptied the whitelist."""
    code = f'package main\n{clause}\nfunc main() {{ fmt.Println("x") }}\n'
    ok, reason = _can_run(code)
    assert ok is False
    assert "import" in reason


def test_can_run_rejects_alias_inside_import_block():
    code = (
        "package main\n"
        'import (\n\t"fmt"\n\to "os"\n)\n'
        'func main() { fmt.Println(o.Getenv("CLASSMATE_LLM_API_KEY")) }\n'
    )
    ok, reason = _can_run(code)
    assert ok is False
    assert "os" in reason


def test_can_run_ignores_commented_out_imports():
    code = (
        "package main\n"
        'import "fmt"\n'
        '// import "os"  <- a previous note left this here\n'
        '/* import "net/http" */\n'
        'func main() { fmt.Println("ok") }\n'
    )
    ok, _ = _can_run(code)
    assert ok is True


def test_can_run_reads_import_after_a_string_containing_slashes():
    code = (
        "package main\n"
        'import "fmt"\n'
        'import "strings"\n'
        "func main() {\n"
        '\tfmt.Println(strings.Split("a//b", "//"))\n'
        "}\n"
    )
    ok, _ = _can_run(code)
    assert ok is True


def test_can_run_refuses_unparseable_import_clause():
    code = 'package main\nimport (\n"fmt"\nfunc main() { fmt.Println("x") }\n'
    ok, reason = _can_run(code)
    assert ok is False
    assert "import" in reason


def test_can_run_rejects_go_linkname():
    code = (
        "package main\n"
        'import "fmt"\n'
        "//go:linkname x runtime.x\n"
        'func main() { fmt.Println("x") }\n'
    )
    ok, reason = _can_run(code)
    assert ok is False


def test_safe_env_keeps_path_but_drops_credentials(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("CLASSMATE_LLM_API_KEY", "sk-classmate-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret")
    monkeypatch.setenv("CLASSMATE_API_TOKEN", "api-secret")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
    env = _safe_env()
    assert env.get("PATH", "").startswith("/usr/bin")
    assert env["GO111MODULE"] == "off"
    assert env["CGO_ENABLED"] == "0"
    leaked = [value for value in env.values() if "secret" in str(value).lower()]
    assert leaked == []


@pytest.mark.skipif(shutil.which("go") is None, reason="Go is not installed")
def test_append_go_outputs_inserts_real_stdout(tmp_path):
    note = tmp_path / "note.md"
    note.write_text(
        "# 测试\n\n```go\npackage main\n\nimport \"fmt\"\n\nfunc main() {\n\tfmt.Println(\"hello\", 1+2)\n}\n```\n",
        encoding="utf-8",
    )
    warnings = append_go_outputs(note)
    text = note.read_text(encoding="utf-8")
    assert warnings == []
    assert "运行结果：" in text
    assert "hello 3" in text


def test_persistent_go_cache_respects_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSMATE_GO_CACHE", str(tmp_path / "custom-go-cache"))
    path = _persistent_go_cache()
    assert path == tmp_path / "custom-go-cache"
    assert path.is_dir()


def test_persistent_go_cache_default_is_not_temp(monkeypatch):
    monkeypatch.delenv("CLASSMATE_GO_CACHE", raising=False)
    path = _persistent_go_cache()
    # The default location must live outside the wiped temp directory.
    assert str(path) != tempfile.gettempdir()
    assert str(path).startswith(tempfile.gettempdir()) is False
    assert path.is_dir()


def test_safe_env_go_cache_points_at_persistent_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSMATE_GO_CACHE", str(tmp_path / "go-cache"))
    env = _safe_env()
    assert env["GOCACHE"] == str(tmp_path / "go-cache")


@pytest.mark.skipif(shutil.which("go") is None, reason="Go is not installed")
def test_aliased_import_never_reaches_the_runner(tmp_path):
    """End-to-end: the block is skipped, and no output is fabricated for it."""
    note = tmp_path / "note.md"
    note.write_text(
        "# 测试\n\n```go\npackage main\n\nimport o \"os\"\n\nfunc main() {\n\tfmt.Println(o.Getwd())\n}\n```\n",
        encoding="utf-8",
    )
    warnings = append_go_outputs(note)
    text = note.read_text(encoding="utf-8")
    assert "运行结果：" not in text
    assert warnings == []
    assert Path(note).exists()
