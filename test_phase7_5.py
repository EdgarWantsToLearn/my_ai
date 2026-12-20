from agent.core import check_python


def test_code():
    good,bad = check_python("```python\nraise Exception()\ndef f(x=3): return x\n```\n```py\ndef f(:\n```")
    assert good["signatures"] == ["f(x=3)"]
    assert good["execution"] == "not_evaluated"
    assert bad["syntax"] == "invalid"
