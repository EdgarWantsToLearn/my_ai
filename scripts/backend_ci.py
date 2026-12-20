"""Run one hosted group, reporting skipped cases in JUnit and failing on missing options."""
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
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-ra", "-m", groups[group],
                    "--junitxml=backend-results.xml", "--ignore=test_ws.py", "--ignore=test_ws2.py"], check=True)
    if group != "fast":
        require_complete("backend-results.xml")
