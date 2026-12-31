"""
Main entry point for Lyric Video Maker by Shawn.

Starts the local HTTP studio server on an available loopback port and opens
a dedicated desktop-style window (via Microsoft Edge App Mode when available,
falling back to the default system browser).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from core.config import APP_NAME, APP_VERSION
from core.server import start_server


def _find_edge_or_chrome() -> str | None:
    """Locate Microsoft Edge or Google Chrome for clean app-mode window launch."""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if Path(path).exists():
            return path
    for cmd in ("msedge", "chrome"):
        found = shutil.which(cmd)
        if found:
            return found
    return None


def open_app_window(url: str) -> None:
    """Open the studio UI in a standalone desktop-like app window."""
    browser_exe = _find_edge_or_chrome()
    if browser_exe:
        try:
            subprocess.Popen(
                [
                    browser_exe,
                    f"--app={url}",
                    "--window-size=1420,900",
                    "--disable-extensions",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except Exception:
            pass
    webbrowser.open(url)


def main() -> None:
    no_browser = "--no-browser" in sys.argv
    port = 0
    for arg in sys.argv[1:]:
        if arg.startswith("--port="):
            try:
                port = int(arg.split("=", 1)[1])
            except ValueError:
                pass

    server, actual_port, _ctx = start_server(host="127.0.0.1", port=port)
    url = f"http://127.0.0.1:{actual_port}/"

    print("=" * 60)
    print(f"  {APP_NAME} v{APP_VERSION}")
    print(f"  本地工作台地址: {url}")
    print("  提示: 关闭软件前请保持此窗口运行，或在界面右上角点击退出。")
    print("=" * 60)

    if not no_browser:
        threading.Timer(0.4, open_app_window, args=(url,)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
