"""Exercise real Octane workers using disposable SQLite/Redis test data."""
import base64
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPResponse
import http.cookiejar
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from typing import cast
import unittest
from unittest.mock import patch
import urllib.request
import uuid

from scripts import deploy

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.environ.get("DEPLOY_APPLICATION_IMAGE"), "Requires a built DEPLOY_APPLICATION_IMAGE")
class ApplicationIntegrationTests(unittest.TestCase):
    def docker(self, *args: str) -> str:
        return subprocess.check_output(["docker", *args], text=True).strip()

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ganesha-app-simulation-")
        self.root = Path(self.temporary.name)
        self.project = "app-deploy-test-" + uuid.uuid4().hex[:10]
        self.image = os.environ["DEPLOY_APPLICATION_IMAGE"]
        self.containers: list[str] = []
        self.volumes: list[str] = []
        self.succeeded = False
        self.addCleanup(self.cleanup)
        self.docker("network", "create", self.project)
        for suffix in ("storage", "blue", "green", "queue", "reverb", "wrong-queue", "wrong-reverb"):
            name = self.project + "-" + suffix
            self.docker("volume", "create", "--label", "ganesha.deployment-test=" + self.project, name)
            self.volumes.append(name)
        (self.root / "scripts").mkdir()
        for file in ("docker-compose.yml", "docker-compose.production.yml"):
            shutil.copyfile(ROOT / file, self.root / file)
        shutil.copyfile(ROOT / "scripts/deploy-gateway.Caddyfile", self.root / "scripts/deploy-gateway.Caddyfile")
        routes = (ROOT / "routes/web.php").read_text(encoding="utf-8")
        routes += r'''
\Illuminate\Support\Facades\Route::get('/__deploy_test/session', function () {
    if (! session()->has('deployment_probe')) {
        session()->put('deployment_probe', bin2hex(random_bytes(16)));
    }
    return response()->json(['value' => session('deployment_probe')]);
});
\Illuminate\Support\Facades\Route::get('/__deploy_test/slow', function () {
    file_put_contents(storage_path('slow-started'), 'yes');
    sleep(3);
    return response('finished');
});
'''
        (self.root / "web.php").write_text(routes, encoding="utf-8")
        self.subject = deploy.Deployment(self.root)
        self.subject.project = self.project
        self.subject.state.update(active="blue", slots={slot: deploy.Release(
            release=slot, image=self.image, environment=str(self.root / ".env"),
            fingerprints={"web": "simulation", "backend": "simulation", "reverb": "simulation"},
        ) for slot in ("blue", "green")})
        (self.subject.directory / "assets").mkdir()
        deploy.atomic_write(self.subject.directory / "gateway/Caddyfile", self.subject.gateway_config("penglipuran-blue"))
        self.start("gateway", "caddy:2-alpine", [
            "-p", "127.0.0.1::80", "--memory", "64m",
            "-v", str(self.subject.directory / "gateway") + ":/etc/caddy:ro",
            "-v", str(self.subject.directory / "assets") + ":/srv/assets:ro",
        ])
        port = self.docker("port", self.project + "-gateway", "80/tcp").rsplit(":", 1)[-1]
        self.url = "http://127.0.0.1:" + port
        self.subject.public_url = self.url
        environment = {
            "APP_NAME": "DeploymentSimulation", "APP_ENV": "production", "APP_DEBUG": "false",
            "APP_KEY": "base64:" + base64.b64encode(secrets.token_bytes(32)).decode(),
            "APP_URL": self.url, "DB_CONNECTION": "sqlite", "DB_DATABASE": "/var/www/storage/simulation.sqlite",
            "CACHE_STORE": "redis", "SESSION_DRIVER": "redis", "SESSION_SECURE_COOKIE": "false",
            "SESSION_COOKIE": "deployment_simulation_session", "QUEUE_CONNECTION": "sync",
            "REDIS_CLIENT": "phpredis", "REDIS_HOST": "penglipuran-redis", "REDIS_PASSWORD": "null",
            "REDIS_PREFIX": self.project + "_", "BROADCAST_CONNECTION": "log", "MAIL_MAILER": "log",
            "OCTANE_WORKERS": "1", "OCTANE_STATE_FILE": "/tmp/octane-server-state.json",
            "DEPLOYMENT_HEALTH_CHECKS": "true",
        }
        (self.root / ".env").write_text("\n".join(key + "=" + value for key, value in environment.items()) + "\n")
        with patch.dict(os.environ, {"COMPOSE_PROJECT_NAME": self.project}):
            self.subject.render()
        self.start("redis", "redis:7-alpine", ["--memory", "96m"], ["redis-server", "--save", "", "--appendonly", "no"])
        self.subject.wait_service("penglipuran-redis")
        subprocess.run([
            "docker", "run", "--rm", "--network", self.project,
            "--env-file", str(self.root / ".env"), "--memory", "256m",
            "-v", str(self.root / ".env") + ":/var/www/.env:ro",
            "-v", self.project + "-storage:/var/www/storage", self.image,
            "sh", "-c", "touch storage/simulation.sqlite && php artisan migrate --force --no-interaction",
        ], check=True)
        for slot in ("blue", "green"):
            self.start(slot, self.image, [
                "--memory", "384m", "--env-file", str(self.root / ".env"),
                "-e", "DEPLOY_PREPARE=true", "-e", "DEPLOY_RELEASE=" + slot,
                "-v", str(self.root / ".env") + ":/var/www/.env:ro",
                "-v", str(self.root / "web.php") + ":/var/www/routes/web.php:ro",
                "-v", self.project + "-storage:/var/www/storage",
                "-v", self.project + "-" + slot + ":/var/www/storage/framework",
            ])
            self.subject.ready("penglipuran-" + slot, slot)
            self.subject.smoke("penglipuran-" + slot)
        container = self.subject.container("penglipuran-blue")
        if container is None:
            self.fail("Blue application container disappeared")
        self.subject.publish_assets(container["Id"])

    def start(self, role: str, image: str, options: list[str], command: list[str] | None = None) -> None:
        name = self.project + "-" + role
        self.containers.append(name)
        self.docker("run", "-d", "--name", name, "--network", self.project,
                    "--network-alias", "penglipuran-" + role,
                    "--label", "com.docker.compose.project=" + self.project,
                    "--label", "com.docker.compose.service=penglipuran-" + role,
                    *options, image, *(command or []))

    def cleanup(self) -> None:
        if not self.succeeded:
            for name in self.containers:
                if name.endswith(("-blue", "-green")):
                    logs = subprocess.run(["docker", "logs", "--tail", "40", name], capture_output=True, text=True)
                    print(f"{name}:\n{logs.stdout}{logs.stderr}")
        for name in reversed(self.containers):
            subprocess.run(["docker", "rm", "-fv", name], capture_output=True)
        subprocess.run(["docker", "network", "rm", self.project], capture_output=True)
        for name in self.volumes:
            subprocess.run(["docker", "volume", "rm", name], capture_output=True)
        self.temporary.cleanup()

    def fetch(self, path: str) -> tuple[int, str, bytes]:
        with cast(HTTPResponse, urllib.request.urlopen(self.url + path, timeout=15)) as response:
            return response.status, response.headers.get("X-Deployment-Release", ""), response.read()

    def start_worker(self, role: deploy.Role, command: list[str] | None = None) -> str:
        name = role if command is None else "wrong-" + role
        service = self.subject.model["services"]["penglipuran-" + role]
        health = cast(list[str], service["healthcheck"]["test"])
        self.assertEqual("CMD", health[0])
        self.start(name, self.image, [
            "--memory", "256m", "--env-file", str(self.root / ".env"),
            "-e", "DEPLOY_PREPARE=true", "-e", "QUEUE_CONNECTION=redis",
            "-e", "REVERB_APP_ID=simulation", "-e", "REVERB_APP_KEY=simulation-key",
            "-e", "REVERB_APP_SECRET=simulation-secret",
            "--health-cmd", shlex.join(health[1:]), "--health-interval", "1s",
            "--health-timeout", "5s", "--health-retries", "1", "--health-start-period", "5s",
            "-v", str(self.root / ".env") + ":/var/www/.env:ro",
            "-v", self.project + "-storage:/var/www/storage",
            "-v", self.project + "-" + name + ":/var/www/storage/framework",
        ], command if command is not None else cast(list[str], service["command"]))
        return self.project + "-" + name

    def wait_health(self, name: str, status: str) -> None:
        deadline = time.monotonic() + 45
        state: deploy.JsonObject = {}
        while time.monotonic() < deadline:
            state = json.loads(self.docker("inspect", name))[0]["State"]
            if state.get("Health", {}).get("Status") == status:
                self.assertTrue(state["Running"])
                return
            time.sleep(0.5)
        self.fail(f"{name} did not become {status}: {state}")

    def test_role_healthchecks_accept_real_workers_and_reject_wrong_commands_or_ports(self) -> None:
        for role in ("queue", "reverb"):
            self.wait_health(self.start_worker(role), "healthy")
        wrong_queue = self.start_worker("queue", ["php", "-r", "sleep(120);"])
        wrong_reverb = self.start_worker("reverb", [
            "php", "artisan", "reverb:start", "--host=0.0.0.0", "--port=8082",
        ])
        for name, role in ((wrong_queue, "queue"), (wrong_reverb, "reverb")):
            self.wait_health(name, "unhealthy")
            health = cast(list[str], self.subject.model["services"]["penglipuran-" + role]["healthcheck"]["test"])
            result = subprocess.run(["docker", "exec", name, *health[1:]], capture_output=True)
            self.assertNotEqual(0, result.returncode)
        self.succeeded = True
        print("Queue/Reverb role healthchecks: real workers healthy; wrong command and wrong port unhealthy.")

    def test_real_workers_preserve_sessions_and_requests_across_two_cutovers(self) -> None:
        client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

        def session_value() -> str:
            with cast(HTTPResponse, client.open(self.url + "/__deploy_test/session", timeout=15)) as response:
                return str(json.loads(response.read())["value"])

        original_session = session_value()
        self.assertEqual(200, self.fetch("/login")[0])
        stop = threading.Event()
        errors: list[str] = []
        responses: list[str] = []

        def traffic() -> None:
            while not stop.is_set():
                try:
                    status, release, _ = self.fetch("/up")
                    if status != 200 or release not in ("blue", "green"):
                        errors.append("unexpected response")
                    responses.append(release)
                except Exception as exception:
                    errors.append(str(exception))
                stop.wait(0.25)

        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=6) as executor:
            jobs = [executor.submit(traffic) for _ in range(5)]
            try:
                slow = executor.submit(self.fetch, "/__deploy_test/slow")
                deadline = time.monotonic() + 10
                while True:
                    result = self.subject.exec("penglipuran-blue", "php", "-r",
                                               'exit(is_file("storage/slow-started")?0:1);', check=False)
                    if result is not None and result.returncode == 0:
                        break
                    if time.monotonic() > deadline:
                        self.fail("Slow request did not reach the real worker")
                    time.sleep(0.1)
                original_verify = self.subject.verify_public

                def verify(release: str) -> None:
                    original_verify(release, duration=2)

                with patch.object(self.subject, "verify_public", side_effect=verify):
                    self.subject.cutover("green")
                    self.assertEqual("blue", slow.result()[1])
                    self.assertEqual(original_session, session_value())
                    self.assertTrue(self.subject.drain("penglipuran-blue"))
                    self.docker("start", self.project + "-blue")
                    self.subject.ready("penglipuran-blue", "blue")
                    self.subject.cutover("blue")
                    self.assertEqual(original_session, session_value())
            finally:
                stop.set()
                for job in jobs:
                    job.result()
        self.assertGreaterEqual(len(responses), 40)
        self.assertEqual([], errors)
        self.assertIn("green", responses)
        self.succeeded = True
        print(f"Real Octane simulation: {len(responses)} HTTP requests in {time.monotonic()-started:.1f}s; "
              "0 failed; two cutovers, shared Redis session, and graceful drain passed.")


if __name__ == "__main__":
    unittest.main()
