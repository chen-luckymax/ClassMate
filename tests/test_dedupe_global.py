"""Regression tests for global duplicate detection.

The old implementation compared each frame only with the previous kept frame,
so an A -> B -> A screen switch never matched. These tests build real images
and assert the actual behaviour instead of mocking it.
"""

import cv2
import numpy as np

from classmate.models import FrameCandidate
from classmate.scanner import _dhash, _hamming, quality_and_dedupe, text_similarity
from classmate.utils import imread_unicode, imwrite_unicode


def _slide(path, lines, box=(40, 30, 600, 330)):
    image = np.full((360, 640, 3), 250, dtype=np.uint8)
    x0, y0, x1, y1 = box
    cv2.rectangle(image, (x0, y0), (x1, y1), (20, 20, 20), 2)
    for index, text in enumerate(lines):
        cv2.putText(image, text, (x0 + 20, y0 + 40 + index * 34), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (10, 10, 10), 2, cv2.LINE_AA)
    assert imwrite_unicode(path, image)
    return str(path)


def test_dhash_is_stable_for_near_identical_frames(tmp_path):
    a = cv2.cvtColor(imread_unicode(_slide(tmp_path / "a.jpg", ["map[int]string", "m := make(...)"])), cv2.COLOR_BGR2GRAY)
    b = cv2.cvtColor(imread_unicode(_slide(tmp_path / "b.jpg", ["map[int]string", "m := make(...)"])), cv2.COLOR_BGR2GRAY)
    assert _hamming(_dhash(a), _dhash(b)) <= 2


def test_a_b_a_switch_is_detected_as_duplicate(tmp_path):
    a = _slide(tmp_path / "a.jpg", ["package main", "func main() {", "print(1)", "}"])
    b = _slide(tmp_path / "b.jpg", ["type User struct {", "Name string", "Age int", "}"])
    a_again = _slide(tmp_path / "a_again.jpg", ["package main", "func main() {", "print(1)", "}"])
    candidates = [
        FrameCandidate(path=a, t=10),
        FrameCandidate(path=b, t=40),
        FrameCandidate(path=a_again, t=70),
    ]
    result = quality_and_dedupe(candidates)
    by_name = {c.path: c for c in result}
    assert by_name[a].kept is True
    assert by_name[b].kept is True
    assert by_name[a_again].kept is False, "A->B->A 回切必须判为重复"
    assert by_name[a_again].duplicate_of == a


def test_slide_with_new_lines_is_not_killed_by_global_dedupe(tmp_path):
    base = ["func main() {", "m := make(map[int]string)"]
    a = _slide(tmp_path / "base.jpg", base)
    grown = _slide(tmp_path / "grown.jpg", base + ["m[1] = \"a\"", "m[2] = \"b\"", "delete(m, 1)", "fmt.Println(m)"])
    candidates = [FrameCandidate(path=a, t=10), FrameCandidate(path=grown, t=60)]
    result = quality_and_dedupe(candidates)
    # No OCR available here: the gray zone must fall back to keeping the frame.
    assert all(c.kept for c in result), [c.prefilter_reason for c in result]


def test_three_identical_frames_keep_only_first(tmp_path):
    paths = [_slide(tmp_path / f"dup_{i}.jpg", ["same slide", "same body"]) for i in range(3)]
    result = quality_and_dedupe([FrameCandidate(path=p, t=i * 30) for i, p in enumerate(paths)])
    assert [c.kept for c in result] == [True, False, False]
    assert result[2].duplicate_of == paths[0]


def test_text_similarity_separates_same_page_from_new_page():
    page_a = "func main() { m := make(map[int]string) m[1] = \"a\" fmt.Println(m) }"
    page_a_again = "func main() { m := make(map[int]string) m[1] = \"a\" fmt.Println(m) }"
    page_b = "type User struct { Name string Age int } func (u User) Hello() string { return u.Name }"
    assert text_similarity(page_a, page_a_again) == 1.0
    assert text_similarity(page_a, page_b) < 0.5


def test_ocr_text_decides_duplicate_even_when_layout_is_identical(tmp_path):
    """Two different slides with the same layout must both survive."""

    class FakeOCR:
        available = True

        def __init__(self, texts):
            self.texts = texts

        def run(self, path):
            text = self.texts.get(str(path), "")
            return text, [l for l in text.splitlines() if l], 0.9, ""

    a = _slide(tmp_path / "a.jpg", ["package main", "func main() {"])
    b = _slide(tmp_path / "b.jpg", ["type User struct {", "Name string"])
    a_again = _slide(tmp_path / "a_again.jpg", ["package main", "func main() {"])
    fake = FakeOCR(
        {
            a: "package main\nfunc main() {",
            b: "type User struct {\nName string",
            a_again: "package main\nfunc main() {",
        }
    )
    result = quality_and_dedupe([FrameCandidate(path=p, t=i * 30) for i, p in enumerate([a, b, a_again])], ocr=fake)
    assert result[0].kept is True
    assert result[1].kept is True, "同版式的不同页不能被判重"
    assert result[2].kept is False, "同内容的回切必须判重"
    assert result[2].duplicate_of == a


def test_ocr_growth_rescues_slide_with_new_lines(tmp_path):
    class FakeOCR:
        available = True

        def __init__(self, texts):
            self.texts = texts

        def run(self, path):
            text = self.texts.get(str(path), "")
            return text, [l for l in text.splitlines() if l], 0.9, ""

    base_lines = ["func main() {", "m := make(map[int]string)"]
    grown_lines = base_lines + ["m[1] = \"a\"", "delete(m, 1)", "fmt.Println(m)"]
    base = _slide(tmp_path / "base.jpg", base_lines)
    grown = _slide(tmp_path / "grown.jpg", grown_lines)
    fake = FakeOCR({base: "\n".join(base_lines), grown: "\n".join(grown_lines)})
    result = quality_and_dedupe([FrameCandidate(path=base, t=10), FrameCandidate(path=grown, t=50)], ocr=fake)
    assert all(c.kept for c in result), [c.prefilter_reason for c in result]
