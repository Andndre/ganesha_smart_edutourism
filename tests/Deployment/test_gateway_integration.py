"""Opt-in Docker test: DEPLOY_DOCKER_TESTS=1 python3 -m unittest discover ..."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPMessage, HTTPResponse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import uuid
from typing import cast

from scripts import deploy

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.environ.get("DEPLOY_DOCKER_TESTS") == "1", "Docker integration requires DEPLOY_DOCKER_TESTS=1")
class GatewayIntegrationTests(unittest.TestCase):
    def docker(self, *args: str) -> str:
        return subprocess.check_output(["docker", *args], text=True).strip()

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.project = "deploy-test-" + uuid.uuid4().hex[:10]
        self.containers: list[str] = []
        self.addCleanup(self.cleanup)
        self.docker("network", "create", self.project)
        (self.root / "shared").mkdir(mode=0o777)
        (self.root / "scripts").mkdir()
        shutil.copyfile(ROOT / "scripts/deploy-gateway.Caddyfile", self.root / "scripts/deploy-gateway.Caddyfile")
        self.subject = deploy.Deployment(self.root)
        self.subject.project = self.project
        self.subject.state.update(active="blue", slots={slot: deploy.Release(
            release=slot, image="fixture", environment="/fixture/.env",
            fingerprints={"web": "fixture", "backend": "fixture", "reverb": "fixture"},
        ) for slot in ("blue", "green")})
        (self.subject.directory / "assets").mkdir()
        (self.subject.directory / "assets/old.css").write_text("old")
        (self.subject.directory / "assets/new.css").write_text("new")
        deploy.atomic_write(self.subject.directory / "gateway/Caddyfile", self.subject.gateway_config("penglipuran-blue"))
        for slot in ("blue", "green"):
            self.start(slot, "python:3.13-alpine", [
                "-e", "RELEASE=" + slot, "-v", str(ROOT / "tests/Deployment/fixtures/backend.py") + ":/fixture.py:ro",
                "-v", str(self.root / "shared") + ":/shared",
            ], ["python", "/fixture.py"])
        self.start("gateway", "caddy:2-alpine", [
            "-p", "127.0.0.1::80", "-v", str(self.subject.directory / "gateway") + ":/etc/caddy:ro",
            "-v", str(self.subject.directory / "assets") + ":/srv/assets:ro",
        ], [])
        port = self.docker("port", self.project + "-gateway", "80/tcp").rsplit(":", 1)[-1]
        self.url = "http://127.0.0.1:" + port
        self.subject.public_url = self.url
        deadline = time.monotonic() + 30
        while True:
            try:
                self.fetch("/up")
                break
            except (OSError, urllib.error.URLError):
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)

    def start(self, role: str, image: str, options: list[str], command: list[str]) -> None:
        name = self.project + "-" + role
        self.containers.append(name)
        self.docker("run", "-d", "--name", name, "--network", self.project,
                    "--network-alias", "penglipuran-" + role,
                    "--label", "com.docker.compose.project=" + self.project,
                    "--label", "com.docker.compose.service=penglipuran-" + role,
                    *options, image, *command)

    def cleanup(self) -> None:
        for container in reversed(self.containers):
            subprocess.run(["docker", "rm", "-fv", container], capture_output=True)
        subprocess.run(["docker", "network", "rm", self.project], capture_output=True)
        self.temporary.cleanup()

    def fetch(self, path: str, data: bytes | None = None, method: str | None = None,
              headers: dict[str, str] | None = None) -> tuple[int, HTTPMessage, bytes]:
        request = urllib.request.Request(self.url + path, data=data, method=method, headers=headers or {})
        with cast(HTTPResponse, urllib.request.urlopen(request, timeout=10)) as response:
            return response.status, response.headers, response.read()

    def wait_file(self, name: str) -> None:
        deadline = time.monotonic() + 10
        while not (self.root / "shared" / name).exists():
            if time.monotonic() > deadline:
                self.fail("Request did not reach the backend: " + name)
            time.sleep(0.05)

    def test_two_cutovers_preserve_http_uploads_assets_and_inflight_requests(self) -> None:
        stop = threading.Event()
        failures: list[str] = []
        responses: list[int] = []

        def traffic() -> None:
            while not stop.is_set():
                try:
                    status, headers, _ = self.fetch("/")
                    if status != 200 or headers.get("X-Deployment-Release") not in ("blue", "green"):
                        failures.append("unexpected response")
                    responses.append(status)
                except Exception as exception:
                    failures.append(str(exception))
                stop.wait(0.5)

        with ThreadPoolExecutor(max_workers=7) as executor:
            jobs = [executor.submit(traffic) for _ in range(5)]
            try:
                slow = executor.submit(self.fetch, "/slow")
                upload = executor.submit(self.fetch, "/upload", b"upload-content", "POST")
                self.wait_file("slow-started")
                self.wait_file("upload-started")
                self.fetch("/tus", b"first-", "PATCH")
                original = self.subject.verify_public
                def verify_release(release: str) -> None:
                    original(release, duration=2)

                with patch.object(self.subject, "verify_public", side_effect=verify_release):
                    self.subject.cutover("green")
                    self.assertEqual(b"blue", slow.result()[2])
                    self.assertEqual(200, upload.result()[0])
                    self.fetch("/tus", b"second", "PATCH")
                    self.fetch("/write", b"one", "POST")
                    self.assertIn("session=existing", self.fetch("/login")[1]["Set-Cookie"])
                    self.subject.cutover("blue")
                for name in ("old", "new"):
                    self.assertEqual(name.encode(), self.fetch("/build/assets/" + name + ".css")[2])
                self.assertEqual(206, self.fetch("/audio", headers={"Range": "bytes=0-3"})[0])
                self.assertEqual(b"first-second", (self.root / "shared/tus").read_bytes())
                self.assertEqual(b"upload-content", (self.root / "shared/upload").read_bytes())
                self.assertEqual(b"one\n", (self.root / "shared/writes").read_bytes())
                # A failed candidate must not replace the currently serving release.
                (self.root / "shared/fail-green").touch()
                result = self.subject.exec("penglipuran-green", "python", "-c",
                                           'import urllib.request; urllib.request.urlopen("http://127.0.0.1/up")', check=False)
                if result is None:
                    self.fail("Candidate container disappeared before its readiness check")
                self.assertNotEqual(0, result.returncode)
                self.assertEqual("blue", self.fetch("/up")[1]["X-Deployment-Release"])
            finally:
                stop.set()
                for job in jobs:
                    job.result()
        self.assertGreaterEqual(len(responses), 40)
        self.assertEqual([], failures)


if __name__ == "__main__":
    unittest.main()
