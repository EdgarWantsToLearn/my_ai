import shutil
from scripts import quality


def test_source_archive_has_digest_without_git(tmp_path, monkeypatch):
    for name in ("config.py", "server.py", "ingest.py"):
        shutil.copy(quality.ROOT / name, tmp_path)
    monkeypatch.setattr(quality, "ROOT", tmp_path)
    first = quality.metadata()
    assert first["commit"] is None and first["dirty"] is None
    (tmp_path / "server.py").write_text("# changed")
    assert quality.metadata()["backend_sha256"] != first["backend_sha256"]
