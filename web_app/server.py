"""Serve the WeChat sticker workbench on this computer."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, quote, urlsplit
import webbrowser

from .workspace import Workspace


HOST = "127.0.0.1"
PORT = 8765
UPLOAD_LIMIT = 64 * 1024 * 1024
JSON_LIMIT = 256 * 1024
STATIC_ROOT = Path(__file__).resolve().parent
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


class RequestError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class WorkbenchHandler(BaseHTTPRequestHandler):
    def reply(self, body, content_type, status=200, *, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if attachment:
            self.send_header("Content-Disposition", "attachment; filename=wechat-stickers.zip; "
                             f"filename*=UTF-8''{quote(attachment)}")
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, payload, status=200):
        self.reply(json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", status)

    def check_origin(self):
        port = self.server.server_port
        host = self.headers.get("Host")
        if host not in (f"{HOST}:{port}", f"localhost:{port}"):
            raise RequestError(403, "请从本机工作台地址打开页面。")
        origin = self.headers.get("Origin")
        if origin is not None and origin != f"http://{host}":
            raise RequestError(403, "此工作台仅接受同一个本机页面的请求。")

    def payload(self, content_type, limit):
        if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != content_type:
            raise RequestError(415, "请求格式无法识别。")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise RequestError(411, "请求缺少文件长度。") from None
        if length <= 0:
            raise RequestError(400, "请求内容为空。")
        if length > limit:
            raise RequestError(413, f"内容超过 {limit // 1024 // 1024} MB。" if limit == UPLOAD_LIMIT
                               else "处理计划过大。")
        data = self.rfile.read(length)
        if len(data) != length:
            raise RequestError(400, "文件传输未完成，请重新添加。")
        return data

    def settings(self):
        try:
            data = json.loads(self.payload("application/json", JSON_LIMIT))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise RequestError(400, "处理计划无法读取。") from None
        if not isinstance(data, dict):
            raise RequestError(400, "处理计划格式不正确。")
        return data

    def do_GET(self):
        try:
            self.check_origin()
            path = urlsplit(self.path).path
            if path in STATIC:
                filename, content_type = STATIC[path]
                self.reply((STATIC_ROOT / filename).read_bytes(), content_type)
                return
            if path == "/api/health":
                self.reply_json({"app": "wechat-sticker-prep", "status": "ready"})
                return
            if path.startswith("/media/"):
                media = self.server.workspace.media(path.removeprefix("/media/"))
                if media is not None:
                    file, content_type = media
                    self.reply(file.read_bytes(), content_type)
                    return
            raise RequestError(404, "找不到请求的内容。")
        except RequestError as error:
            self.reply_json({"error": str(error)}, error.status)
        except FileNotFoundError:
            self.reply_json({"error": "文件已不存在，请重新上传。"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        try:
            self.check_origin()
            request = urlsplit(self.path)
            workspace = self.server.workspace
            if request.path == "/api/upload":
                names = parse_qs(request.query).get("name", [])
                if len(names) != 1:
                    raise RequestError(400, "请选择有文件名的图片。")
                data = self.payload("application/octet-stream", UPLOAD_LIMIT)
                self.reply_json(workspace.upload(names[0], data))
            elif request.path == "/api/preview":
                self.reply_json(workspace.preview(self.settings()))
            elif request.path == "/api/export":
                archive = workspace.export(self.settings())
                self.reply(archive, "application/zip", attachment="微信表情素材.zip")
            else:
                raise RequestError(404, "找不到请求的功能。")
        except RequestError as error:
            self.reply_json({"error": str(error)}, error.status)
        except (ValueError, KeyError) as error:
            self.reply_json({"error": str(error)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except TimeoutError:
            self.reply_json({"error": "文件传输超时，请重新添加。"}, 408)
        except OSError:
            self.reply_json({"error": "无法读取或写入本地素材，请检查可用空间后重试。"}, 500)

    def log_message(self, message, *args):
        # Uploaded filenames can appear in request URLs.
        pass


class WorkbenchServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, root, port):
        self.workspace = Workspace(Path(root))
        super().__init__((HOST, port), WorkbenchHandler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(45)
        return connection, address


def make_server(root, port=PORT):
    return WorkbenchServer(root, port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=PORT, type=int, help="Local port, or 0 to choose an available port.")
    parser.add_argument("--fixed-port", action="store_true", help="Fail if the specified port is unavailable.")
    parser.add_argument("--open", action="store_true", help="Open the workbench in the default browser.")
    options = parser.parse_args()
    if not 0 <= options.port <= 65535:
        parser.error("端口应在 0 到 65535 之间。")
    with TemporaryDirectory(prefix="wechat-sticker-web-") as root:
        try:
            server = make_server(root, options.port)
        except OSError as error:
            busy = getattr(error, "winerror", None) == 10048 or error.errno in (48, 98)
            if options.fixed_port or not busy:
                raise
            server = make_server(root, 0)
        with server:
            url = f"http://{HOST}:{server.server_port}/"
            print(f"微信表情工作台 {url}", flush=True)
            if options.open:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
