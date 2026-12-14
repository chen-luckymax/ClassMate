from pathlib import Path

from classmate.models import CurationDecision, FrameCandidate
from classmate.orchestrator import Orchestrator


def test_retry_same_basename_keeps_distinct_sources(tmp_path):
    work = tmp_path / "run"
    work.mkdir()
    d1 = work / "retry_1"
    d2 = work / "retry_2"
    d1.mkdir(); d2.mkdir()
    p1 = d1 / "retry_000.jpg"
    p2 = d2 / "retry_000.jpg"
    p1.write_bytes(b"first")
    p2.write_bytes(b"second")
    decisions = [
        CurationDecision(frame="retry_000.jpg", t=1, verdict="keep", source_path=str(p1), caption_hint="one"),
        CurationDecision(frame="retry_000.jpg", t=2, verdict="keep", source_path=str(p2), caption_hint="two"),
    ]
    approved = Orchestrator._materialize_approved(object(), work, decisions, [])
    assert len(approved) == 2
    assert approved[0]["path"] != approved[1]["path"]
    assert approved[0]["source_path"] == str(p1)
    assert approved[1]["source_path"] == str(p2)
    assert approved[0]["sha256"] != approved[1]["sha256"]
    assert approved[0]["t"] == 1
    assert approved[1]["t"] == 2


def test_note_audit_removes_all_images_when_none_approved():
    note = "## T\n\n![fake](images/fake.jpg)\n"
    assert "images/fake.jpg" not in Orchestrator._audit_note_images(object(), note, [])
