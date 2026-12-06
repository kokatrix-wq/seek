import asyncio
import socket
import threading
import time
import webbrowser

import uvicorn

from backend.database.db import setting
from backend.main import app
from backend.services.offer_sync import stop_scans

HOST, PORT = "127.0.0.1", 8765
URL = f"http://{HOST}:{PORT}"


class BrowserWindows:
    """Track connected application pages on the server event loop."""
    def __init__(self, server, grace=5):
        self.server = server
        self.grace = grace
        self.count = 0
        self.timer = None

    def opened(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.count += 1

    def closed(self):
        self.count -= 1
        if not self.count and not self.server.should_exit:
            self.timer = asyncio.get_running_loop().call_later(self.grace, self.close)

    def close(self):
        if not self.count:
            self.server.should_exit = True


class DesktopServer(uvicorn.Server):
    async def shutdown(self, sockets=None):
        stop_scans()
        await super().shutdown(sockets=sockets)


def open_desktop():
    server = DesktopServer(
        uvicorn.Config(app, host=HOST, port=PORT, access_log=False, timeout_graceful_shutdown=5)
    )
    with socket.socket() as sock:
        try:
            sock.bind((HOST, PORT))
        except OSError:
            raise SystemExit(
                f"Le port {PORT} est déjà utilisé. Fermez l’autre instance ou libérez ce port."
            )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=False
        )
        thread.start()
        try:
            while not server.started and thread.is_alive():
                time.sleep(0.1)
            if not server.started:
                raise SystemExit("Impossible de démarrer le serveur.")
            if setting("ui_config")["use_pywebview"]:
                try:
                    import webview

                    webview.create_window("Seek", URL, width=1360, height=900)
                    webview.start(gui="edgechromium")
                    return
                except Exception:
                    print("Fenêtre dédiée indisponible. Ouverture du navigateur.")
            app.state.browser_windows = BrowserWindows(server)
            webbrowser.open(URL)
            while thread.is_alive():
                time.sleep(0.25)
        except KeyboardInterrupt:
            pass
        finally:
            server.should_exit = True
            thread.join()
            app.state.browser_windows = None


if __name__ == "__main__":
    open_desktop()
