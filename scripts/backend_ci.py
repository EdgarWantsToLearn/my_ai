"""Run one hosted group, reporting skipped cases in JUnit and failing on missing options."""
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET


def require_complete(path):
    report = ET.parse(path)
    if not report.findall(".//testcase") or report.findall(".//skipped"):
        raise RuntimeError("Missing or skipped cases, see pytest -ra and JUnit report")


if __name__ == "__main__":
    groups = {"fast": "not (chroma or optional or ollama)", "chroma": "chroma", "optional": "optional"}
    group = os.environ["GROUP"]
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-ra", "-m", groups[group],
                    "--junitxml=backend-results.xml"], check=False)
    cases = ET.parse("backend-results.xml").findall(".//testcase")
    summary = {k: [] for k in ("skipped", "failure", "error", "passed")}
    for case in cases:
        state = next((k for k in summary if case.find(k) is not None), "passed")
        summary[state].append(case.get("classname", "") + "." + case.get("name", "").split("[")[0])
    with open("backend-summary.json", "w", encoding="utf-8") as output:
        json.dump(summary, output, indent=2)
    result.check_returncode()
    if group != "fast":
        require_complete("backend-results.xml")
