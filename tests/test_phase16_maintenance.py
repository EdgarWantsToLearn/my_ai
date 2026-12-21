from pathlib import Path
import os
import shutil
import subprocess
import sys

import pytest


@pytest.mark.ollama
def test_offsite_maintenance(tmp_path):
    """Run real entry points against disposable data, never the active DB."""
    import requests
    from config import OLLAMA_BASE_URL
    try:
        requests.get(OLLAMA_BASE_URL.rstrip("/") + "/api/tags", timeout=3).raise_for_status()
    except requests.ConnectionError:
        pytest.skip("Local Ollama is offline")
    root = Path(__file__).resolve().parents[1]
    app = tmp_path / "backend copy"
    caller = tmp_path / "operator"
    caller.mkdir()
    app.mkdir()
    for path in root.glob("*.py"):
        shutil.copy(path, app)
    for folder in ("agent", "scripts"):
        (app / folder).mkdir()
        for path in (root / folder).glob("*.py"):
            shutil.copy(path, app / folder)
    marker = caller / "data/chroma_db/marker"
    marker.parent.mkdir(parents=True)
    marker.write_bytes(b"untouched")

    def run(*args):
        env = dict(os.environ, PYTHONUTF8="1", PYTHON_DOTENV_DISABLED="1")
        env.pop("PYTHONPATH", None)
        proc = subprocess.run([sys.executable, *args], cwd=caller, env=env,
                              capture_output=True, text=True, encoding="utf8", timeout=150)
        assert proc.returncode == 0, proc.stderr[-1500:]
        assert marker.read_bytes() == b"untouched"
        assert {f for f in caller.rglob("*") if f.is_file()} == {marker}
        return proc.stdout

    helper = app / "fixture.py"
    helper.write_text(
        "from pathlib import Path\n"
        "from scripts.restore_cycles import seed, check\n"
        "import sys\n"
        "db = Path(__file__).parent / 'data/chroma_db'\n"
        "(seed if sys.argv[1] == 'seed' else check)(db)\n", encoding="utf8")
    run(helper, "seed")
    backup = app / "backup.py"
    cleanup = app / "clear_memory.py"
    db = app / "data/chroma_db"
    assert (db / "chroma.sqlite3").exists()
    assert "1 matched" in run(cleanup, "--preview")
    assert "1 matched" in run(cleanup, "--all")
    assert "[]" in run(app / "ingest.py", "--preview-duplicates")
    run(backup, "backup")
    assert "backup_" in run(backup, "list")
    assert "1 deleted" in run(cleanup, "--apply")
    assert "0 matched" in run(cleanup)
    assert "forgotten" in run(backup, "restore", "1")
    assert "1 matched" in run(cleanup)
    assert "No pending" in run(backup, "recover")
    result = run(helper, "check")
    assert "verified 9402 9347 UNKNOWN" in result
    print(result)
