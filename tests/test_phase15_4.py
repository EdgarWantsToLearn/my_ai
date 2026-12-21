from unittest.mock import patch
from scripts.quality import passed, scrub, run
from scripts.quality_cases import cases


def test_gate():
    report = dict(status="complete", skipped=[], scenarios=[
        dict(id=x.key, integrity=False, defect=i<5) for i,x in enumerate(cases())])
    assert passed(report, 50)
    report["scenarios"][0]["integrity"] = True
    assert not passed(report, 50)
    report["scenarios"][0]["integrity"] = False
    report["scenarios"][5]["defect"] = True
    assert not passed(report, 50)


def test_redaction():
    assert "private" not in str(scrub({"path": r"C:\Users\private\foo", "token":"private",
                                      "value":"Bearer private", "text":"/tmp/private"}))


def test_stop(tmp_path):
    with patch("scripts.quality.metadata", return_value={}), patch("scripts.quality.isolated"), \
            patch("scripts.quality.execute") as execute, patch("scripts.quality.score") as score:
        execute.return_value = [dict(reason="timeout", calls=[], total_ms=100)]
        for incident, count in [(False, 2), (True, 1)]:
            score.return_value = dict(defect="fault", integrity=incident)
            report = run(cases(), tmp_path/"out.json")
            assert report["status"] == "stopped" and len(report["skipped"]) == 50-count
