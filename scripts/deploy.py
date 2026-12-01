#!/usr/bin/env python3
"""Single-host deployment orchestration. Requires Python's standard library only."""

import argparse
import base64
from collections.abc import Sequence
import copy
import hashlib
from http.client import HTTPResponse
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import tarfile
import time
from typing import Any, Literal, NotRequired, TypedDict, cast, overload
import urllib.error
import urllib.request


class DeployError(RuntimeError):
    """An operational failure that stops deployment without hiding its outcome."""


class Fingerprints(TypedDict):
    web: str
    backend: str
    reverb: str


class Release(TypedDict):
    image: str
    release: str
    environment: str
    fingerprints: Fingerprints
    commit: NotRequired[str]


class ServiceRecord(TypedDict):
    image: str
    reference: str
    fingerprint: str


DeploymentTransition = TypedDict("DeploymentTransition", {"from": str | None, "to": str})


class DeploymentState(TypedDict):
    slots: dict[str, Release]
    services: dict[str, ServiceRecord]
    active: str | None
    previous: str | None
    previous_release: NotRequired[Release | None]
    transition: NotRequired[DeploymentTransition]
    project: NotRequired[str]
    key_hash: NotRequired[str]
    queue: NotRequired[Release]
    reverb: NotRequired[Release]
    last_successful_commit: NotRequired[str]


# Compose/Docker expose extensible JSON documents; keep their flexible fields at
# the process boundary while deployment state and release records stay typed.
type JsonObject = dict[str, Any]
type Role = Literal["queue", "reverb"]


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def atomic_write(path: Path, content: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def fingerprints(root: Path) -> Fingerprints:
    paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode().split("\0")
    web: dict[str, str] = {}
    backend: dict[str, str] = {}
    reverb: dict[str, str] = {}
    for name in paths:
        if not name or name.startswith(("docs/", "tests/", ".github/", ".agents/", ".ai/")):
            continue
        if name.endswith(".md") or name.startswith("scripts/deploy") or name in (
            "deploy.sh", "docker-compose.yml", "docker-compose.production.yml",
            "docker-compose.override.yml", ".gitignore", ".editorconfig", "pyrightconfig.json",
        ):
            continue
        path = root / name
        if not path.is_file():
            continue
        value = hashlib.sha256(path.read_bytes()).hexdigest()
        web[name] = value
        if name.startswith(("app/", "bootstrap/", "config/", "routes/", "database/")) or name in (
            "composer.json", "composer.lock", "Dockerfile", "docker-entrypoint.sh", "Caddyfile",
        ):
            backend[name] = value
        if name.startswith(("bootstrap/", "config/", "app/Providers/")) or name in (
            "composer.json", "composer.lock", "Dockerfile", "docker-entrypoint.sh", "Caddyfile",
        ):
            reverb[name] = value
    environment = hashlib.sha256((root / ".env").read_bytes()).hexdigest()
    return {"web": digest([web, environment]), "backend": digest([backend, environment]),
            "reverb": digest([reverb, environment])}


def merge_assets(source: Path, destination: Path) -> None:
    """Never overwrite a hashed asset still referenced by an older page."""
    for path in Path(source).rglob("*"):
        if path.is_symlink():
            raise DeployError("Symlink tidak diizinkan pada aset build.")
        if not path.is_file():
            continue
        target = Path(destination) / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.read_bytes() != path.read_bytes():
            raise DeployError("Aset build dengan nama sama memiliki konten berbeda.")
        if not target.exists():
            temporary = target.with_name(target.name + ".deploy-tmp")
            shutil.copyfile(path, temporary)
            temporary.chmod(0o644)
            os.replace(temporary, target)


def http_available(url: str) -> bool:
    try:
        with cast(HTTPResponse, urllib.request.urlopen(url, timeout=3)) as response:
            return response.status == 200
    except (urllib.error.URLError, TimeoutError):
        return False


class Deployment:
    infrastructure = ("penglipuran-db", "penglipuran-redis", "penglipuran-ors", "penglipuran-libretranslate")

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.directory = self.root / ".deploy"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        self.state_path = self.directory / "state.json"
        self.state: DeploymentState = cast(DeploymentState, json.loads(self.state_path.read_text())) if self.state_path.exists() else {
            "slots": {}, "services": {}, "active": None, "previous": None,
        }
        self.model: JsonObject = {}
        self.project: str = ""
        self.public_url: str = ""

    def run(self, args: Sequence[str], *, visible: bool = False, check: bool = True,
            timeout: float = 900) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(args, cwd=self.root, text=True, encoding="utf-8",
                                stdout=None if visible else subprocess.PIPE,
                                stderr=None if visible else subprocess.PIPE, timeout=timeout)
        if check and result.returncode:
            # Compose arguments/configuration can contain credentials. Never echo them.
            raise DeployError("Perintah gagal: " + args[0] + ". Periksa log layanan terkait.")
        return result

    def docker(self, *args: str, visible: bool = False, check: bool = True,
               timeout: float = 900) -> subprocess.CompletedProcess[str]:
        return self.run(["docker", *args], visible=visible, check=check, timeout=timeout)

    def save(self) -> None:
        atomic_write(self.state_path, json.dumps(self.state, indent=2) + "\n")

    def render(self) -> None:
        environment = os.environ.copy()
        for slot, release in self.state["slots"].items():
            environment.update({f"DEPLOY_{slot.upper()}_IMAGE": release["image"],
                                f"DEPLOY_{slot.upper()}_ENV": release["environment"],
                                f"DEPLOY_{slot.upper()}_RELEASE": release["release"]})
        for role in ("queue", "reverb"):
            release = self.state.get(role)
            if release:
                environment[f"DEPLOY_{role.upper()}_IMAGE"] = release["image"]
                environment[f"DEPLOY_{role.upper()}_ENV"] = release["environment"]
        result = subprocess.run([
            "docker", "compose", "--profile", "*", "-f", "docker-compose.yml", "-f", "docker-compose.production.yml",
            "config", "--format", "json",
        ], cwd=self.root, env=environment, capture_output=True, text=True, encoding="utf-8")
        if result.returncode:
            raise DeployError("Konfigurasi Compose tidak valid; diperlukan Compose >= 2.24.4.")
        self.model = cast(JsonObject, json.loads(result.stdout))
        self.project = self.model["name"]
        previous_project = self.state.get("project")
        if previous_project and previous_project != self.project:
            raise DeployError("COMPOSE_PROJECT_NAME berbeda dari state deployment. Gunakan checkout terpisah untuk project lain.")
        self.state["project"] = self.project
        for name, record in self.state["services"].items():
            if name in self.model["services"]:
                self.model["services"][name]["image"] = record["image"]
        self.write_model()

    def write_model(self) -> None:
        # `compose config` already escapes literal dollars for a safe round trip.
        atomic_write(self.directory / "compose.json", json.dumps(self.model, indent=2))

    def configuration_fingerprints(self, source: Fingerprints) -> Fingerprints:
        def configuration(service: str) -> JsonObject:
            specification = cast(JsonObject, copy.deepcopy(self.model["services"][service]))
            for key in ("image", "build", "container_name", "profiles"):
                specification.pop(key, None)
            specification.get("environment", {}).pop("DEPLOY_RELEASE", None)
            for volume in specification.get("volumes", []):
                if volume["target"] in ("/var/www/.env", "/var/www/storage/framework"):
                    volume["source"] = volume["target"]
            return specification
        return {
            "web": digest([source["web"], configuration("penglipuran-blue"), configuration("penglipuran-green")]),
            "backend": digest([source["backend"], configuration("penglipuran-queue")]),
            "reverb": digest([source["reverb"], configuration("penglipuran-reverb")]),
        }

    def compose(self, *args: str, visible: bool = False, check: bool = True,
                timeout: float = 900) -> subprocess.CompletedProcess[str]:
        return self.docker("compose", "--project-directory", str(self.root), "-p", self.project,
                           "-f", str(self.directory / "compose.json"), *args,
                           visible=visible, check=check, timeout=timeout)

    def container(self, service: str) -> JsonObject | None:
        result = self.docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={self.project}",
                             "--filter", f"label=com.docker.compose.service={service}")
        ids = result.stdout.split()
        if len(ids) > 1:
            raise DeployError(f"Lebih dari satu container ditemukan untuk {service}.")
        return cast(JsonObject, json.loads(self.docker("inspect", ids[0]).stdout)[0]) if ids else None

    def up(self, service: str) -> None:
        self.compose("up", "-d", "--no-deps", "--no-build", "--pull", "never", service, visible=True)

    @overload
    def exec(self, service: str, *args: str, check: Literal[True] = True) -> subprocess.CompletedProcess[str]: ...

    @overload
    def exec(self, service: str, *args: str, check: Literal[False]) -> subprocess.CompletedProcess[str] | None: ...

    def exec(self, service: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str] | None:
        container = self.container(service)
        if not container or not container["State"]["Running"]:
            if check:
                raise DeployError(f"Container {service} belum berjalan.")
            return None
        return self.docker("exec", container["Id"], *args, check=check, timeout=30)

    def http(self, service: str, path: str = "/up") -> str | None:
        result = self.exec(service, "curl", "--fail", "--silent", "--max-time", "5",
                           "-H", "Accept: application/json", "-D", "-", "http://127.0.0.1" + path,
                           check=False)
        return result.stdout if result and result.returncode == 0 else None

    def ready(self, service: str, release: str | None = None, timeout: float = 120) -> None:
        deadline, successes = time.monotonic() + timeout, 0
        while time.monotonic() < deadline:
            response = self.http(service)
            healthy = response and (not release or f"x-deployment-release: {release}" in response.lower())
            if healthy:
                successes += 1
                if successes == 5:
                    return
            else:
                successes = 0
            time.sleep(2)
        raise DeployError(f"Pemeriksaan kesiapan {service} gagal.")

    def smoke(self, service: str) -> None:
        for path in ("/", "/login"):
            if not self.http(service, path):
                raise DeployError(f"Pemeriksaan halaman {path} gagal.")
        result = self.exec(service, "php", "-r",
                           '$m=json_decode(file_get_contents("public/build/manifest.json"),true,512,JSON_THROW_ON_ERROR);'
                           'foreach($m as $e){foreach(array_merge([$e["file"]],$e["css"]??[], $e["assets"]??[]) as $f)'
                           '{if(!is_file("public/build/".$f)){exit(1);}}}')
        if not result:
            raise DeployError("Manifest Vite tidak valid.")

    def publish_assets(self, container: str) -> None:
        with tempfile.TemporaryDirectory(dir=self.directory) as temporary:
            self.docker("cp", container + ":/var/www/public/build/assets/.", temporary)
            merge_assets(Path(temporary), self.directory / "assets")

    def gateway_config(self, service: str) -> str:
        return (self.root / "scripts/deploy-gateway.Caddyfile").read_text().replace("@UPSTREAM@", service)

    def reload(self, content: str) -> None:
        config = self.directory / "gateway/Caddyfile"
        old = config.read_text() if config.exists() else None
        atomic_write(config, content)
        try:
            self.exec("penglipuran-gateway", "caddy", "validate", "--config", "/etc/caddy/Caddyfile")
            self.exec("penglipuran-gateway", "caddy", "reload", "--config", "/etc/caddy/Caddyfile")
        except Exception:
            if old is not None:
                atomic_write(config, old)
            raise

    def reconcile(self) -> None:
        gateway = self.container("penglipuran-gateway")
        if not gateway or not gateway["State"]["Running"]:
            return
        result = self.exec("penglipuran-gateway", "wget", "-qO-", "http://127.0.0.1:2019/config/")
        config = result.stdout
        matches = [slot for slot in ("blue", "green") if f'penglipuran-{slot}:80' in config]
        if len(matches) != 1 or matches[0] not in self.state["slots"]:
            if self.state.get("active"):
                raise DeployError("State gateway tidak cocok; hentikan deploy dan periksa --status.")
            return
        active = matches[0]
        if active != self.state.get("active"):
            old = self.state.get("active")
            self.state["previous_release"] = copy.deepcopy(self.state["slots"].get(old)) if old else None
            self.state["previous"] = self.state.get("active")
            self.state["active"] = active
        self.state.pop("transition", None)
        self.save()
        # A crash may have happened between replacing the file and calling reload.
        atomic_write(self.directory / "gateway/Caddyfile", self.gateway_config("penglipuran-" + active))

    def verify_public(self, release: str, duration: float = 60) -> None:
        deadline = time.monotonic() + duration
        discover_deadline = time.monotonic() + 30
        discovered = False
        while True:
            request = urllib.request.Request(self.public_url.rstrip("/") + "/up",
                                             headers={"Accept": "application/json", "Cache-Control": "no-cache"})
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    matched = response.status == 200 and response.headers.get("X-Deployment-Release") == release
                    if not matched and (discovered or time.monotonic() >= discover_deadline):
                        raise DeployError("Domain publik belum melayani rilis yang diharapkan.")
                    if matched and not discovered:
                        discovered = True
                        deadline = time.monotonic() + duration
            except (urllib.error.URLError, TimeoutError) as exception:
                raise DeployError("Verifikasi domain publik gagal.") from exception
            if discovered and time.monotonic() >= deadline:
                return
            time.sleep(2)

    def cutover(self, slot: str) -> None:
        old = self.state.get("active")
        old_release = copy.deepcopy(self.state["slots"].get(old)) if old else None
        config_path = self.directory / "gateway/Caddyfile"
        old_config = config_path.read_text()
        self.state["transition"] = {"from": old, "to": slot}
        self.save()
        try:
            self.reload(self.gateway_config("penglipuran-" + slot))
            self.verify_public(self.state["slots"][slot]["release"])
        except Exception:
            self.reload(old_config)
            self.state.pop("transition", None)
            self.save()
            raise
        self.state.update(active=slot, previous=old, previous_release=old_release)
        self.state.pop("transition", None)
        self.save()

    def drain(self, service: str) -> bool:
        container = self.container(service)
        if not container or not container["State"]["Running"]:
            return True
        deadline, quiet = time.monotonic() + 300, 0
        while time.monotonic() < deadline:
            result = self.exec(service, "curl", "--fail", "--silent", "--max-time", "3",
                               "http://127.0.0.1:2019/metrics", check=False)
            if not result or result.returncode:
                print(f"Drain {service} tidak dapat dipastikan; container tetap hidup.", flush=True)
                return False
            values = [float(line.rsplit(" ", 1)[-1]) for line in result.stdout.splitlines()
                      if line.startswith("caddy_http_requests_in_flight{")]
            if not values:
                return False
            quiet = quiet + 1 if all(value == 0 for value in values) else 0
            if quiet == 3:
                self.docker("stop", "--time", "310", container["Id"])
                return True
            time.sleep(2)
        print(f"Request {service} belum selesai; container tetap hidup.", flush=True)
        return False

    def pin_service(self, service: str, specification: JsonObject) -> None:
        previous = self.state["services"].get(service)
        running = self.container(service)
        image_ref = specification["image"]
        if previous and previous["reference"] == image_ref:
            image = previous["image"]
        elif not previous and running:
            image = running["Image"]
        else:
            self.docker("pull", image_ref, visible=True)
            image = json.loads(self.docker("image", "inspect", image_ref).stdout)[0]["Id"]
        files: dict[str, str] = {}
        for volume in specification.get("volumes", []):
            if volume.get("type") == "bind" and volume.get("target", "").endswith("/config"):
                source = Path(volume["source"])
                for path in sorted(source.rglob("*")) if source.is_dir() else [source]:
                    if path.is_file():
                        files[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
        fingerprint = digest([specification, files])
        changed = not running or (previous and fingerprint != previous["fingerprint"])
        record: ServiceRecord = {"image": image, "reference": image_ref, "fingerprint": fingerprint}
        self.model["services"][service]["image"] = image
        self.write_model()
        if changed:
            print(f"Memperbarui {service}; restart infrastruktur dapat menimbulkan jeda.", flush=True)
            self.up(service)
        elif running and not running["State"]["Running"]:
            self.up(service)
        elif not previous:
            print(f"Mengadopsi {service} dan image yang sudah berjalan tanpa restart.", flush=True)
        self.wait_service(service)
        self.state["services"][service] = record
        self.save()

    def wait_service(self, service: str) -> None:
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            container = self.container(service)
            if container and container["State"]["Running"]:
                health = container["State"].get("Health")
                if health and health["Status"] == "healthy":
                    return
                if not health:
                    if service == "penglipuran-db":
                        result = self.exec(service, "mysqladmin", "ping", "--host=127.0.0.1", "--silent", check=False)
                        if result and result.returncode == 0:
                            return
                    elif service == "penglipuran-redis":
                        # AUTH is checked by Laravel readiness before traffic switches.
                        result = self.exec(service, "redis-cli", "ping", check=False)
                        if result and ("PONG" in result.stdout or "NOAUTH" in result.stdout):
                            return
                    elif service in ("penglipuran-ors", "penglipuran-libretranslate"):
                        networks = cast(dict[str, JsonObject], container["NetworkSettings"]["Networks"]).values()
                        address = next((network["IPAddress"] for network in networks if network["IPAddress"]), None)
                        port, path = (8082, "/ors/v2/health") if service.endswith("-ors") else (5000, "/health")
                        if http_available(f"http://{address}:{port}{path}"):
                            return
                    else:
                        return
            time.sleep(2)
        raise DeployError(f"Layanan {service} belum siap setelah 600 detik.")

    def preflight(self) -> None:
        if not (self.root / ".env").is_file():
            raise DeployError("Salin .env.example ke .env dan lengkapi konfigurasi produksi.")
        version = self.docker("compose", "version", "--short").stdout.strip().lstrip("v")
        numbers = tuple(int(value) for value in re.findall(r"\d+", version)[:3])
        if numbers < (2, 24, 4):
            raise DeployError("Docker Compose >= 2.24.4 diperlukan.")
        self.docker("info")
        if not hasattr(tarfile, "data_filter"):
            raise DeployError("Python perlu mendukung tarfile.data_filter; gunakan Python >= 3.12.")
        self.render()
        variables = self.docker("compose", "-f", "docker-compose.yml", "config", "--environment").stdout
        environment = dict(line.split("=", 1) for line in variables.splitlines() if "=" in line)
        self.public_url = environment.get("DEPLOY_PUBLIC_URL") or environment.get("APP_URL", "")
        if not self.public_url.startswith(("https://", "http://")):
            raise DeployError("APP_URL harus berisi URL publik yang dapat diverifikasi dari VPS.")
        key = environment.get("APP_KEY", "")
        if not key or key == "null":
            if self.state.get("active") or self.container("penglipuran-app"):
                raise DeployError("APP_KEY kosong pada instalasi aktif; key tidak boleh diganti otomatis.")
            key = "base64:" + base64.b64encode(secrets.token_bytes(32)).decode()
            content = (self.root / ".env").read_text()
            content, count = re.subn(r"(?m)^APP_KEY=.*$", "APP_KEY=" + key, content)
            atomic_write(self.root / ".env", content if count else content + "\nAPP_KEY=" + key + "\n")
        previous_key = self.state.get("key_hash")
        if previous_key and previous_key != digest(key):
            raise DeployError("APP_KEY berubah. Rotasi key harus dilakukan terpisah agar sesi tidak hilang.")
        self.state["key_hash"] = digest(key)
        if shutil.disk_usage(self.root).free < 5 * 1024 ** 3:
            raise DeployError("Deployment memerlukan minimal 5 GiB disk kosong.")
        memory = Path("/proc/meminfo")
        if memory.exists():
            available = re.search(r"MemAvailable:\s+(\d+)", memory.read_text())
            if available and int(available[1]) < 4 * 1024 ** 2:
                raise DeployError("Deployment memerlukan minimal 4 GiB RAM tersedia untuk build dan dua versi.")
        self.reconcile()

    def prepare_maps(self) -> None:
        for directory in ("config", "graphs", "files", "logs"):
            (self.root / "openrouteservice" / directory).mkdir(parents=True, exist_ok=True)
        target = self.root / "openrouteservice/files/bali.osm.pbf"
        if target.exists() and target.stat().st_size >= 10_000_000:
            return
        print("Mengunduh peta Bali untuk OpenRouteService...", flush=True)
        temporary = target.with_suffix(".download")
        with urllib.request.urlopen("https://download.openstreetmap.fr/extracts/asia/indonesia/bali-latest.osm.pbf", timeout=60) as response:
            with temporary.open("wb") as stream:
                shutil.copyfileobj(response, stream)
        if temporary.stat().st_size < 10_000_000:
            raise DeployError("Unduhan peta tidak valid; peta sebelumnya tetap dipertahankan.")
        os.replace(temporary, target)

    def update_role(self, role: Role, release: Release) -> None:
        self.state[role] = release.copy()
        self.render()
        service = "penglipuran-" + role
        self.up(service)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            container = self.container(service)
            if not container or container["RestartCount"]:
                break
            process = self.exec(service, "cat", "/proc/1/comm", check=False)
            if process and process.returncode == 0 and process.stdout.strip() == "php":
                if role == "reverb":
                    port = self.exec(service, "php", "-r", '$s=@fsockopen("127.0.0.1",8081);exit($s?0:1);', check=False)
                    if not port or port.returncode:
                        time.sleep(2)
                        continue
                self.save()
                return
            time.sleep(2)
        raise DeployError(f"Web aktif, tetapi pembaruan {role} gagal. Jalankan deploy lagi.")

    def deploy(self, seed: bool = False) -> None:
        self.preflight()
        current = self.configuration_fingerprints(fingerprints(self.root))
        active = self.state.get("active")
        legacy = self.container("penglipuran-app")
        if seed and (active or legacy):
            raise DeployError("--seed hanya boleh digunakan pada instalasi pertama.")
        changed = not active or current["web"] != self.state["slots"][active]["fingerprints"]["web"]
        slot = active if active is not None and not changed else ("green" if active == "blue" else "blue")
        if changed:
            if not self.drain("penglipuran-" + slot):
                raise DeployError("Slot tujuan masih melayani request; coba lagi setelah drain selesai.")
            self.state["slots"][slot] = self.build_release(current)
            self.save()
        release = self.state["slots"][slot]
        self.render()
        # Save desired specs before replacing image references with immutable IDs.
        desired = self.source_specs()
        self.prepare_maps()
        for service in self.infrastructure:
            self.pin_service(service, desired[service])
        self.render()
        service = "penglipuran-" + slot
        print("Menjalankan migrasi pending secara otomatis...", flush=True)
        self.compose("run", "--rm", "--no-deps", "-e", "DEPLOY_PREPARE=false", service,
                     "php", "artisan", "migrate", "--force", "--no-interaction", visible=True)
        if seed:
            self.compose("run", "--rm", "--no-deps", "-e", "DEPLOY_PREPARE=false", service,
                         "php", "artisan", "db:seed", "--force", "--no-interaction", visible=True)
        running = self.container(service)
        if changed or not running or not running["State"]["Running"]:
            self.up(service)
        self.ready(service, release["release"])
        self.smoke(service)
        running = self.container(service)
        if running is None:
            raise DeployError(f"Container {service} hilang setelah pemeriksaan kesiapan.")
        self.publish_assets(running["Id"])
        if not (self.directory / "gateway/Caddyfile").exists():
            if legacy:
                self.publish_assets(legacy["Id"])
            initial = "penglipuran-" + active if active else (
                "penglipuran-app" if legacy and legacy["State"]["Running"] else service)
            atomic_write(self.directory / "gateway/Caddyfile", self.gateway_config(initial))
        self.pin_service("penglipuran-gateway", desired["penglipuran-gateway"])
        # Template changes can be applied by reload without recreating the gateway.
        if changed:
            self.cutover(slot)
        else:
            self.reload(self.gateway_config(service))
            self.verify_public(release["release"], duration=0)
        previous = self.state.get("previous")
        if previous:
            self.drain("penglipuran-" + previous)
        if legacy and legacy["State"]["Running"]:
            self.drain("penglipuran-app")
        updates: tuple[tuple[Role, Literal["backend", "reverb"]], ...] = (("queue", "backend"), ("reverb", "reverb"))
        for role, kind in updates:
            old = self.state.get(role)
            if not old or old["fingerprints"][kind] != current[kind]:
                worker_release = copy.deepcopy(release)
                worker_release["fingerprints"] = current.copy()
                self.update_role(role, worker_release)
        self.state["last_successful_commit"] = self.run(["git", "rev-parse", "HEAD"]).stdout.strip()
        self.save()
        print(f"Deployment berhasil. Aktif: {slot}, rilis {release['release']}.", flush=True)

    def build_release(self, current: Fingerprints) -> Release:
        commit = self.run(["git", "rev-parse", "HEAD"]).stdout.strip()
        release_id = commit[:12] + "-" + time.strftime("%Y%m%d%H%M%S", time.gmtime()) + "-" + secrets.token_hex(2)
        image = f"{self.project}-release:{release_id}"
        directory = self.directory / "releases" / release_id
        directory.mkdir(parents=True)
        atomic_write(directory / ".env", (self.root / ".env").read_text())
        # Build from committed source; discard the temporary build context afterwards.
        with tempfile.TemporaryDirectory(prefix="build-", dir=self.directory) as temporary:
            build = Path(temporary)
            archive = build / "source.tar"
            self.run(["git", "archive", "--format=tar", "--output", str(archive), commit])
            with tarfile.open(archive) as source:
                source.extractall(build / "source", filter="data")
            print("Membangun image aplikasi (cache dependency tetap digunakan)...", flush=True)
            self.docker("build", "--load", "--tag", image, str(build / "source"), visible=True, timeout=1800)
        image_id = json.loads(self.docker("image", "inspect", image).stdout)[0]["Id"]
        return {"image": image_id, "release": release_id, "commit": commit,
                "environment": str(directory / ".env"), "fingerprints": current}

    def source_specs(self) -> dict[str, JsonObject]:
        # Render once without pinning to detect intentional image/config changes.
        records = self.state["services"]
        try:
            self.state["services"] = {}
            self.render()
            return cast(dict[str, JsonObject], copy.deepcopy(self.model["services"]))
        finally:
            self.state["services"] = records
            self.render()

    def rollback(self) -> None:
        self.preflight()
        target = self.state.get("previous")
        release = self.state.get("previous_release")
        if not target or not release:
            raise DeployError("Tidak ada rilis sebelumnya yang dapat dipulihkan.")
        if not self.drain("penglipuran-" + target):
            raise DeployError("Slot rollback masih melayani request; coba kembali setelah drain selesai.")
        self.state["slots"][target] = copy.deepcopy(release)
        self.save()
        self.render()
        self.up("penglipuran-" + target)
        self.ready("penglipuran-" + target, release["release"])
        self.smoke("penglipuran-" + target)
        self.cutover(target)
        for role in ("queue", "reverb"):
            self.update_role(role, release)
        previous = self.state["previous"]
        if previous:
            self.drain("penglipuran-" + previous)
        print("Rollback aplikasi berhasil; database tidak dibalikkan.", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Deployment otomatis: aplikasi blue-green, migrasi pending, dan layanan yang berubah.")
    command = parser.add_mutually_exclusive_group()
    command.add_argument("--status", action="store_true")
    command.add_argument("--rollback", action="store_true")
    command.add_argument("--seed", action="store_true")
    options = parser.parse_args()
    deployment = Deployment(Path(__file__).resolve().parent.parent)
    try:
        if options.status:
            deployment.render()
            status: dict[str, object] = {key: deployment.state.get(key) for key in ("active", "previous", "transition", "last_successful_commit")}
            active = deployment.state["active"]
            release = deployment.state["slots"].get(active) if active else None
            status["release"] = release["release"] if release else None
            print(json.dumps(status, indent=2))
            deployment.compose("ps", "--all", visible=True)
        elif options.rollback:
            deployment.rollback()
        else:
            deployment.deploy(seed=options.seed)
    except (DeployError, subprocess.TimeoutExpired, OSError, ValueError) as exception:
        print(f"Deployment gagal: {exception}", file=sys.stderr)
        print("Perubahan database/infrastruktur yang sudah diterapkan tidak dibalikkan otomatis. Periksa --status sebelum mencoba kembali.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
