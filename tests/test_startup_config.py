"""Keep the launch path, proxy, and smoke clients on one backend endpoint."""
from pathlib import Path

from config import SERVER_HOST, SERVER_PORT, SERVER_RELOAD


def test_backend_launch_uses_embedded_storage_and_configured_server():
    root = Path(__file__).resolve().parents[1]
    launcher = (root / "start-supervised.ps1").read_text(encoding="utf-8")
    assert "python server.py" in launcher
    assert "docker run" not in launcher
    assert "my_ai_chroma" not in launcher
    assert SERVER_HOST == "127.0.0.1"
    assert SERVER_PORT == 8001
    assert SERVER_RELOAD is False


def test_proxy_and_smoke_clients_use_backend_port():
    root = Path(__file__).resolve().parents[1]
    proxy = (root / "deploy/reverse-proxy/nginx.conf").read_text(encoding="utf-8")
    assert "http://127.0.0.1:8001/health" in proxy
    assert "http://127.0.0.1:8001/ws" in proxy
    for name in ("test_ws.py", "test_ws2.py"):
        assert "ws://localhost:8001/ws" in (root / "tests" / name).read_text(encoding="utf-8")
