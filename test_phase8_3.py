from test_memory_workflow import pytestmark
from agent.memory import Memory
import pytest


def test_profile(tmp_path):
    m = Memory(str(tmp_path/'db'))
    m.documents.publish("alpha", ["Orion uses port 7101"])
    profile = m.documents.active()["alpha"]
    assert profile["dimension"] > 0 and profile["metric"] in ("l2","cosine","ip")
    assert profile["splitter"] and profile["model"]
    m.documents.model = "different"
    with pytest.raises(ValueError):
        m.documents.publish("alpha", ["Other version"])
    assert profile == m.documents.active()["alpha"]


def test_reindex_only_on_offline_copy(tmp_path):
    import shutil
    import sys
    import subprocess
    active = tmp_path / "active"
    trial = tmp_path / "trial"
    subprocess.run([sys.executable, "-c",
        "from agent.memory import Memory; import sys; "
        "Memory(sys.argv[1]).documents.publish('alpha', ['Orion uses port 7101'])",
        str(active)], check=True, timeout=60)
    shutil.copytree(active, trial)
    subprocess.run([sys.executable, "-c",
        "from agent.memory import Memory; import sys; m=Memory(sys.argv[1]); "
        "m.documents.publish('alpha', ['Orion uses port 7202'], splitter='trial'); "
        "assert '7202' in m.search_knowledge('Orion port')[0]",
        str(trial)], check=True, timeout=60)
    # Reject the trial. The original must still be usable independently.
    original = Memory(str(active))
    assert original.documents.active()["alpha"]["splitter"] == "pre-split-v1"
    assert "7101" in original.search_knowledge("Orion port")[0]
