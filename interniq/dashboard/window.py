"""Open the dashboard as a desktop app: the Flask server in a background thread, shown in
a native window (pywebview uses Windows' built-in Edge WebView2, like many desktop apps)."""

import socket
import threading

import webview

from interniq.dashboard.app import app


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run() -> None:
    port = free_port()
    server = threading.Thread(target=lambda: app.run(host="127.0.0.1", port=port, threaded=True), daemon=True)
    server.start()
    webview.create_window("InternIQ", f"http://127.0.0.1:{port}/", width=1320, height=860, min_size=(720, 560),
                          background_color="#0f1115")
    webview.start()  # returns when the window closes; the server thread ends with it
