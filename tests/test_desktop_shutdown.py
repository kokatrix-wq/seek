import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.desktop_launcher import BrowserWindows
from backend.main import app


def test_last_tab_grace_survives_reload():
    async def verify():
        server = SimpleNamespace(should_exit=False)
        windows = BrowserWindows(server, grace=0.01)
        windows.opened()
        windows.opened()
        windows.closed()
        await asyncio.sleep(0.03)
        assert not server.should_exit
        windows.closed()
        windows.opened()
        await asyncio.sleep(0.03)
        assert not server.should_exit
        windows.closed()
        await asyncio.sleep(0.03)
        assert server.should_exit

    asyncio.run(verify())


def test_window_connection_only_tracks_local_desktop(store_db, monkeypatch):
    windows = BrowserWindows(SimpleNamespace(should_exit=False))
    with TestClient(app) as client:
        with client.websocket_connect("/desktop/window", headers={"origin": "http://testserver"}) as ws:
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_text()
            assert closed.value.code == 1000
        monkeypatch.setattr(app.state, "browser_windows", windows, raising=False)
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/desktop/window", headers={"origin": "https://example.org"}):
                pass
        assert windows.count == 0 and windows.timer is None
        with client.websocket_connect("/desktop/window", headers={"origin": "http://testserver"}):
            assert windows.count == 1
        assert windows.count == 0
