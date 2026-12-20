from unittest.mock import patch
from agent.tools import search_web


def test_web_evidence():
    with patch("agent.tools.requests.get") as get:
        for response in ({}, {"Answer":"unsupported"}):
            get.return_value.json.return_value = response
            result = search_web("sample")
            assert not result["success"] and result["status"] == "no_evidence"
        get.return_value.json.return_value = {"AbstractText":"answer","AbstractURL":"https://example.org"}
        assert search_web("sample")["source"] == "https://example.org"
