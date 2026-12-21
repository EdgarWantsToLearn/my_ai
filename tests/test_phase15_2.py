from collections import Counter
import pytest
from scripts.quality_cases import cases
from scripts.quality import expected_terminal


def test_catalogue():
    ids = set()
    for i in range(4):
        batch = cases(i)
        assert Counter(x.category for x in batch) == dict(simple=8, files=10, mixed=6, multi=8, memory=10, incident=8)
        for case in batch:
            assert case.key not in ids
            ids.add(case.key)
            for a, b in zip(case.turns, case.turns[1:]):
                if b.get("write") or b.get("checklist"):
                    assert expected_terminal(a) == "needs_input" and a.get("approve")
    assert len(ids) == 200 and cases(0) == cases(0)
    with pytest.raises(ValueError):
        cases(4)
