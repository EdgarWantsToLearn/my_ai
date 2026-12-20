from unittest.mock import patch

from agent.tools import SecurityManager


def test_security_unknown_tool_rejected():
    manager = SecurityManager()
    result = manager.call("does_not_exist")
    assert result["success"] is False
    assert "Unknown tool" in result["error"]


def test_security_path_sandbox_rejects_outside_project():
    manager = SecurityManager()
    result = manager.call("read_file", path="/etc/passwd")
    assert result["success"] is False
    assert "outside the project directory" in result["error"]


def test_security_dangerous_tool_denied_when_manual_mode():
    with patch("agent.tools.AUTO_RUN_DANGEROUS_TOOLS", False):
        manager = SecurityManager()
        manager.interactive_confirmation = True
        with patch.object(manager, "_confirm", return_value=False) as confirm_mock:
            result = manager.call("run_code", code="print(1)")
            assert result["success"] is False
            assert result["error"] == "Execution denied by user."
            confirm_mock.assert_called_once()


def test_backend_does_not_prompt_on_terminal_for_dangerous_tool():
    with patch("agent.tools.AUTO_RUN_DANGEROUS_TOOLS", False):
        manager = SecurityManager()
        with patch.object(manager, "_confirm") as confirm_mock:
            result = manager.call("write_file", path="checklist.md", content="changed")
        assert result["success"] is False
        assert "unavailable" in result["error"]
        confirm_mock.assert_not_called()


def test_security_dangerous_tool_executes_in_auto_mode():
    with patch("agent.tools.AUTO_RUN_DANGEROUS_TOOLS", True):
        manager = SecurityManager()
        manager.register("danger_stub", lambda: {"success": True, "output": "ok"}, dangerous=True)
        result = manager.call("danger_stub")
        assert result["success"] is True
        assert result["output"] == "ok"

