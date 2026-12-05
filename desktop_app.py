"""Standalone Windows Desktop App launcher for Project Echo."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import uvicorn


BASE_DIR = Path(__file__).resolve().parent


def find_available_port(preferred: int = 8000) -> int:
    for port in (preferred, *range(8001, 8025)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def find_app_runtime() -> Path | None:
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
        / "Microsoft"
        / "Edge"
        / "Application"
        / "msedge.exe",
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
        / "Microsoft"
        / "Edge"
        / "Application"
        / "msedge.exe",
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
    ]
    for path in candidates:
        if path.exists():
            return path
    return None


def wait_for_server(url: str, timeout_s: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{url}/api/health", timeout=1.0)
            if resp.status_code == 200:
                return True
        except Exception:
            time.sleep(0.25)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Launch TRACE Desktop App")
    parser.add_argument("--port", type=int, default=8000, help="Preferred local port")
    parser.add_argument("--no-window", action="store_true", help="Run server without opening GUI window")
    args = parser.parse_args()

    port = find_available_port(args.port)
    app_url = f"http://127.0.0.1:{port}"

    config = uvicorn.Config("echo.app:app", host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    if not wait_for_server(app_url):
        print("Error: TRACE backend failed to start.", file=sys.stderr)
        return 1

    print(f"TRACE running at {app_url}")

    if args.no_window:
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
        return 0

    runtime = find_app_runtime()
    if runtime:
        profile_dir = BASE_DIR / ".app_profile"
        profile_dir.mkdir(exist_ok=True)
        launched_at = time.monotonic()
        proc = subprocess.Popen(
            [
                str(runtime),
                f"--app={app_url}",
                f"--user-data-dir={profile_dir}",
                "--window-size=1420,900",
                "--new-window",
                "--no-first-run",
                "--no-default-browser-check",
            ]
        )
        try:
            proc.wait()
            # If Edge/Chrome delegated the window to an existing browser process and exited immediately,
            # keep the backend alive so the window does not get ERR_CONNECTION_REFUSED.
            if time.monotonic() - launched_at < 5.0:
                while server_thread.is_alive():
                    time.sleep(0.5)
        except KeyboardInterrupt:
            if proc.poll() is None:
                proc.terminate()
    else:
        webbrowser.open(app_url)
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass

    server.should_exit = True
    server_thread.join(timeout=3.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
