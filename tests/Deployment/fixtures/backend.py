"""HTTP fixture for exercising the real Caddy gateway across releases."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections.abc import Mapping
import os
from pathlib import Path
import time

ROOT = Path("/shared")
RELEASE = os.environ["RELEASE"]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def send(self, body: bytes = b"ok", status: int = 200, headers: Mapping[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Deployment-Release", RELEASE)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/up":
            self.send(b'{"status":"up"}', 500 if (ROOT / ("fail-" + RELEASE)).exists() else 200)
        elif self.path == "/slow":
            (ROOT / "slow-started").touch()
            time.sleep(3)
            self.send(RELEASE.encode())
        elif self.path == "/audio":
            self.send(b"abcd", 206, {"Content-Range": "bytes 0-3/8", "Accept-Ranges": "bytes"})
        elif self.path == "/login":
            self.send(headers={"Set-Cookie": "session=existing; HttpOnly; Path=/"})
        else:
            self.send()

    def do_POST(self) -> None:
        content = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.path == "/upload":
            (ROOT / "upload-started").touch()
            time.sleep(3)
            (ROOT / "upload").write_bytes(content)
        if self.path == "/write":
            with (ROOT / "writes").open("ab") as stream:
                stream.write(b"one\n")
        self.send()

    def do_PATCH(self) -> None:
        content = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        with (ROOT / "tus").open("ab") as stream:
            stream.write(content)
        self.send(b"", 204, {"Upload-Offset": str((ROOT / "tus").stat().st_size)})

    def log_message(self, format: str, *args: object) -> None:
        """Silence per-request logs while the gateway test generates traffic."""
        return


if __name__ == "__main__":
    with ThreadingHTTPServer(("0.0.0.0", 80), Handler) as server:
        server.serve_forever()
