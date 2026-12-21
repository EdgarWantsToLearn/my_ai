import clear_memory as cm
import pytest


@pytest.mark.parametrize("args", [[], ["--preview", "--all"], ["--nuclear"]])
def test_preview_is_offline_copy(tmp_path, monkeypatch, args):
    root = tmp_path / "db"
    root.mkdir()
    (root / "marker").write_text("private")
    monkeypatch.setattr(cm, "CHROMA_DIR", str(root))
    monkeypatch.setattr("sys.argv", ["clear_memory.py", *args])
    def check(path):
        from pathlib import Path
        from unittest.mock import Mock
        assert Path(path) != root
        client = Mock()
        client.get_or_create_collection.return_value.get.return_value = {"ids": []}
        return client
    monkeypatch.setattr(cm, "get_client", check)
    cm.main()
    assert (root / "marker").read_text() == "private"
