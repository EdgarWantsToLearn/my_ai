from agent.core import _file_action_steps, parse_memory_intent

def test_save_file():
    for text in ("Save output.md with exactly RESULT", "Enregistre AUDIT-783 dans synthese.txt", "Corrige le code qui est dans utils.py"):
        assert not parse_memory_intent(text)
        assert any("Write" in step for step in _file_action_steps(text))
