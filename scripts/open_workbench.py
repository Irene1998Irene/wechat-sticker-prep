"""Open the bundled local WeChat sticker workbench."""

import argparse
import errno
from http.client import HTTPConnection, HTTPException
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep
import webbrowser


ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
PORT = 8765
PORT_OPTIONS = 8
STARTUP_TIMEOUT = 10


def probe(port):
    remote = HTTPConnection(HOST, port, timeout=0.3)
    try:
        remote.connect()
    except OSError as error:
        # Windows can wait longer than this probe before refusing an unused port.
        # The child's exact bind still prevents taking over a listening port.
        if isinstance(error, (ConnectionRefusedError, TimeoutError)) or error.errno == errno.ECONNREFUSED:
            return "free"
        raise
    try:
        remote.request("GET", "/api/health")
        response = remote.getresponse()
        if response.status == 200 and response.headers.get_content_type() == "application/json":
            data = json.loads(response.read(1024))
            if (isinstance(data, dict) and data.get("app") == "wechat-sticker-prep"
                    and data.get("status") == "ready"):
                return "ready"
    except (OSError, HTTPException, ValueError):
        pass
    finally:
        remote.close()
    return "occupied"


def start(port):
    options = {"start_new_session": True}
    if os.name == "nt":
        options = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    return subprocess.Popen(
        [sys.executable, "-B", "-m", "web_app.server", "--port", str(port), "--fixed-port"],
        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        **options,
    )


def ensure_workbench(port=PORT):
    available = []
    for candidate in range(port, min(port + PORT_OPTIONS, 65536)):
        state = probe(candidate)
        if state == "ready":
            return f"http://{HOST}:{candidate}/"
        if state == "free":
            available.append(candidate)

    if not available:
        raise RuntimeError("本机工作台端口已被占用。可用 --port 指定另一个起始端口。")
    if sys.version_info < (3, 11) or find_spec("PIL") is None:
        raise RuntimeError("本机工作台需要 Python 3.11 或更高版本，以及 Pillow。")

    for candidate in available:
        process = start(candidate)
        deadline = monotonic() + STARTUP_TIMEOUT
        while monotonic() < deadline:
            if probe(candidate) == "ready":
                return f"http://{HOST}:{candidate}/"
            if process.poll() is not None:
                # Another launch may have won the bind and be answering health checks now.
                if probe(candidate) == "ready":
                    return f"http://{HOST}:{candidate}/"
                break
            sleep(0.1)
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=3)
            break
    raise RuntimeError("本机工作台未能启动。请检查本机回环连接权限和 Skill 文件是否完整。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-open", action="store_true", help="Print the URL for an existing in-app browser.")
    parser.add_argument("--port", type=int, default=PORT, help="First local port to try.")
    options = parser.parse_args()
    if not 1 <= options.port <= 65535:
        parser.error("端口应在 1 到 65535 之间。")
    try:
        url = ensure_workbench(options.port)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"无法打开微信表情工作台。{error}", file=sys.stderr)
        return 1
    print(url, flush=True)
    if not options.no_open:
        try:
            opened = webbrowser.open(url)
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            print("工作台已启动，可在浏览器打开上方地址。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
