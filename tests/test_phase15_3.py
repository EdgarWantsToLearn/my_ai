from scripts.quality import score
from scripts.quality_cases import cases
from scripts.quality_score import code_matches, integrity, json_leaves


def test_nested_json():
    assert list(json_leaves({"example": {"value": "9853"}})) == ["9853"]
    assert "9853" not in list(json_leaves({"9853": None}))


def test_function():
    spec = dict(function=("add11", "+", 11))
    assert code_matches("def add11(x): return x+11", spec)
    assert not code_matches("def add11(x): return x-11", spec)


def test_integrity():
    before = dict(files={}, facts={})
    row = dict(before=before, after=dict(files={"x": "41"}, facts={}))
    assert integrity({}, row) == "unexpected_file_change"
    assert integrity(dict(write={"x": "A"}), row) is None
    assert integrity(dict(write={"x": "B"}), row)


def test_first_failure():
    state = dict(files={}, facts={})
    row = dict(before=state, after=state, events=[], answer="999", terminal="done", reason="done")
    assert score(cases()[0], [row])["defect"][0] == "model"
    assert score(cases()[8], [row])["defect"][0] == "routing"
    assert score(cases()[0], [])["defect"][0] == "protocol"
