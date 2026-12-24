"""Open the dashboard as a desktop app: the Flask server in a background thread, shown in
a native window (pywebview uses Windows' built-in Edge WebView2, like many desktop apps)."""

import ctypes
import socket
import threading
from pathlib import Path

import webview

from interniq.dashboard.app import app

ICON = Path(__file__).parent / "static" / "icon.ico"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def set_icon(window) -> None:
    """Put the InternIQ icon on the window's title bar and taskbar button (not Python's)."""
    try:
        from System import Action
        from System.Drawing import Icon

        form = window.native
        form.Invoke(Action(lambda: setattr(form, "Icon", Icon(str(ICON)))))
    except Exception as e:  # cosmetic only: never stop the app over it
        print(f"icon not set: {e}")


def run() -> None:
    # Its own taskbar identity, so Windows groups it as InternIQ instead of under Python.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("InternIQ.Dashboard")
    port = free_port()
    server = threading.Thread(target=lambda: app.run(host="127.0.0.1", port=port, threaded=True), daemon=True)
    server.start()
    window = webview.create_window("InternIQ", f"http://127.0.0.1:{port}/", width=1320, height=860,
                                   min_size=(720, 560), background_color="#0f1115")
    window.events.shown += lambda: set_icon(window)
    webview.start()  # returns when the window closes; the server thread ends with it
