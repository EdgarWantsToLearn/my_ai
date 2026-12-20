import pytest
from agent.core import _should_use_rag


@pytest.mark.parametrize("text,expected", [
    ("fait moi une fonction python pour calculer pi", False),
    ("What is 2 + 3? Number only.", False),
    ("Quel est mon code ?", True),
    ("Write my previous Python function", True),
    ("Quel port pour Orion ?", True),
])
def test_rag(text, expected):
    assert _should_use_rag(text) is expected
