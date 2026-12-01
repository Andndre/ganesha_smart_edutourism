import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from scripts import deploy


ROOT = Path(__file__).resolve().parents[2]


class ChangeDetectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True)
        for name in ("resources/views/home.blade.php", "resources/css/app.css", "app/Http/Controller.php",
                     "composer.lock", "config/reverb.php", "README.md", "tests/example.php", "pyrightconfig.json", ".env"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("original")
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        self.original = deploy.fingerprints(self.root)

    def change(self, name: str) -> deploy.Fingerprints:
        (self.root / name).write_text("changed")
        return deploy.fingerprints(self.root)

    def test_blade_and_css_change_only_the_web_release(self) -> None:
        for name in ("resources/views/home.blade.php", "resources/css/app.css"):
            changed = self.change(name)
            self.assertNotEqual(self.original["web"], changed["web"])
            self.assertEqual(self.original["backend"], changed["backend"])
            self.assertEqual(self.original["reverb"], changed["reverb"])

    def test_backend_changes_update_the_queue(self) -> None:
        changed = self.change("app/Http/Controller.php")
        self.assertNotEqual(self.original["backend"], changed["backend"])
        self.assertEqual(self.original["reverb"], changed["reverb"])

    def test_dependency_and_configuration_changes_update_reverb(self) -> None:
        for name in ("composer.lock", "config/reverb.php", ".env"):
            self.assertNotEqual(self.original["reverb"], self.change(name)["reverb"])

    def test_documentation_and_test_changes_do_not_build_images(self) -> None:
        self.change("README.md")
        self.change("pyrightconfig.json")
        self.assertEqual(self.original, self.change("tests/example.php"))

    def test_unknown_runtime_files_are_not_silently_skipped(self) -> None:
        (self.root / "custom-runtime.php").write_text("<?php")
        subprocess.run(["git", "add", "custom-runtime.php"], cwd=self.root, check=True)
        self.assertNotEqual(self.original["web"], deploy.fingerprints(self.root)["web"])


class ReleaseSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.subject = deploy.Deployment(self.root)
        (self.root / "scripts").mkdir()
        (self.root / "scripts/deploy-gateway.Caddyfile").write_text("reverse_proxy @UPSTREAM@:80\n")
        self.old: deploy.Release = {"image": "sha256:old", "release": "old", "environment": "/old/.env",
                                   "fingerprints": {"web": "old", "backend": "old", "reverb": "old"}}
        self.new: deploy.Release = {"image": "sha256:new", "release": "new", "environment": "/new/.env",
                                   "fingerprints": {"web": "new", "backend": "new", "reverb": "new"}}
        self.subject.state.update(active="blue", previous="green", previous_release=copy.deepcopy(self.old),
                                  slots={"blue": copy.deepcopy(self.old), "green": copy.deepcopy(self.new)})
        deploy.atomic_write(self.subject.directory / "gateway/Caddyfile", "reverse_proxy penglipuran-blue:80\n")

    def test_public_verification_failure_restores_the_gateway_and_active_release(self) -> None:
        loaded: list[str] = []
        def reload(content: str) -> None:
            loaded.append(content)
            deploy.atomic_write(self.subject.directory / "gateway/Caddyfile", content)
        with patch.object(self.subject, "reload", side_effect=reload), \
                patch.object(self.subject, "verify_public", side_effect=deploy.DeployError("failed")):
            with self.assertRaises(deploy.DeployError):
                self.subject.cutover("green")
        self.assertEqual("blue", self.subject.state["active"])
        self.assertIn("penglipuran-green", loaded[0])
        self.assertIn("penglipuran-blue", loaded[-1])
        self.assertNotIn("transition", self.subject.state)

    def test_successful_cutover_keeps_the_exact_previous_release(self) -> None:
        with patch.object(self.subject, "reload"), patch.object(self.subject, "verify_public"):
            self.subject.cutover("green")
        self.assertEqual("green", self.subject.state["active"])
        self.assertEqual("blue", self.subject.state["previous"])
        self.subject.state["slots"]["blue"] = self.new
        self.assertEqual(self.old, self.subject.state.get("previous_release"))

    def test_reload_rejection_restores_the_persistent_config_file(self) -> None:
        original = (self.subject.directory / "gateway/Caddyfile").read_text()
        with patch.object(self.subject, "exec", side_effect=deploy.DeployError("invalid config")):
            with self.assertRaises(deploy.DeployError):
                self.subject.reload("invalid")
        self.assertEqual(original, (self.subject.directory / "gateway/Caddyfile").read_text())

    def test_assets_from_old_pages_survive_a_new_release(self) -> None:
        source, target = self.root / "build", self.root / "assets"
        source.mkdir()
        (source / "old-hash.css").write_text("old")
        deploy.merge_assets(source, target)
        (source / "old-hash.css").unlink()
        (source / "new-hash.css").write_text("new")
        deploy.merge_assets(source, target)
        self.assertEqual("old", (target / "old-hash.css").read_text())
        self.assertEqual("new", (target / "new-hash.css").read_text())

    def test_asset_collisions_do_not_overwrite_a_previous_release(self) -> None:
        source, target = self.root / "build", self.root / "assets"
        source.mkdir()
        (source / "hash.css").write_text("old")
        deploy.merge_assets(source, target)
        (source / "hash.css").write_text("different")
        with self.assertRaises(deploy.DeployError):
            deploy.merge_assets(source, target)
        self.assertEqual("old", (target / "hash.css").read_text())

    def test_unfinished_requests_prevent_reusing_a_slot(self) -> None:
        running = {"Id": "old", "State": {"Running": True}}
        with patch.object(self.subject, "container", return_value=running), \
                patch.object(self.subject, "exec", return_value=None), patch.object(self.subject, "docker") as docker:
            self.assertFalse(self.subject.drain("penglipuran-green"))
        docker.assert_not_called()

    def test_missing_metrics_never_stop_a_legacy_container(self) -> None:
        running = {"Id": "legacy", "State": {"Running": True}}
        response = subprocess.CompletedProcess([], 0, stdout="# no request gauges\n")
        with patch.object(self.subject, "container", return_value=running), \
                patch.object(self.subject, "exec", return_value=response), patch.object(self.subject, "docker") as docker:
            self.assertFalse(self.subject.drain("penglipuran-app"))
        docker.assert_not_called()

    def test_a_crash_after_reload_recovers_from_the_live_gateway(self) -> None:
        running = {"Id": "gateway", "State": {"Running": True}}
        response = subprocess.CompletedProcess([], 0, stdout='{"dial":"penglipuran-green:80"}')
        with patch.object(self.subject, "container", return_value=running), \
                patch.object(self.subject, "exec", return_value=response):
            self.subject.reconcile()
        self.assertEqual("green", self.subject.state["active"])
        self.assertEqual(self.old, self.subject.state.get("previous_release"))
        self.assertIn("penglipuran-green", (self.subject.directory / "gateway/Caddyfile").read_text())

    def test_restart_configuration_uses_the_live_slot_after_an_interrupted_reload(self) -> None:
        deploy.atomic_write(self.subject.directory / "gateway/Caddyfile", "reverse_proxy penglipuran-green:80")
        running = {"Id": "gateway", "State": {"Running": True}}
        response = subprocess.CompletedProcess([], 0, stdout='{"dial":"penglipuran-blue:80"}')
        with patch.object(self.subject, "container", return_value=running), \
                patch.object(self.subject, "exec", return_value=response):
            self.subject.reconcile()
        self.assertIn("penglipuran-blue", (self.subject.directory / "gateway/Caddyfile").read_text())


class OrchestrationTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.subject = deploy.Deployment(Path(temporary.name))
        self.current: deploy.Fingerprints = {"web": "same", "backend": "same", "reverb": "same"}
        self.release: deploy.Release = {"image": "sha256:existing", "release": "existing", "environment": "/existing/.env",
                                       "fingerprints": self.current.copy()}
        self.subject.state.update(active="blue", slots={"blue": self.release.copy()},
                                  queue=copy.deepcopy(self.release), reverb=copy.deepcopy(self.release))
        self.mocks: dict[str, Mock] = {}
        for name in ("preflight", "render", "prepare_maps", "pin_service", "ready", "smoke",
                     "publish_assets", "reload", "verify_public", "up", "cutover", "update_role"):
            patcher = patch.object(self.subject, name)
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)
        def container(service: str) -> deploy.JsonObject | None:
            return None if service == "penglipuran-app" else {"Id": service, "State": {"Running": True}}

        def configuration(value: deploy.Fingerprints) -> deploy.Fingerprints:
            return value

        self.subject.container = Mock(side_effect=container)
        self.subject.source_specs = Mock(return_value={name: {} for name in
                                                       (*self.subject.infrastructure, "penglipuran-gateway")})
        self.compose = Mock()
        self.subject.compose = self.compose
        self.subject.configuration_fingerprints = Mock(side_effect=configuration)
        self.subject.gateway_config = Mock(return_value="gateway config")
        self.subject.run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="commit"))
        self.subject.drain = Mock(return_value=True)
        patcher = patch.object(deploy, "fingerprints", return_value=self.current)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_unchanged_deployment_still_runs_migrations_without_restarting_web_or_workers(self) -> None:
        with patch.object(self.subject, "build_release") as build:
            self.subject.deploy()
        build.assert_not_called()
        self.mocks["up"].assert_not_called()
        self.mocks["cutover"].assert_not_called()
        self.mocks["update_role"].assert_not_called()
        self.compose.assert_called_once_with(
            "run", "--rm", "--no-deps", "-e", "DEPLOY_PREPARE=false", "penglipuran-blue",
            "php", "artisan", "migrate", "--force", "--no-interaction", visible=True)

    def test_migration_failure_never_moves_traffic(self) -> None:
        self.compose.side_effect = deploy.DeployError("migration failed")
        with self.assertRaises(deploy.DeployError):
            self.subject.deploy()
        self.assertEqual("blue", self.subject.state["active"])
        self.mocks["cutover"].assert_not_called()
        self.mocks["reload"].assert_not_called()
        self.mocks["ready"].assert_not_called()

    def test_build_failure_never_runs_migrations_or_changes_traffic(self) -> None:
        self.current["web"] = "new"
        with patch.object(self.subject, "build_release", side_effect=deploy.DeployError("build failed")):
            with self.assertRaises(deploy.DeployError):
                self.subject.deploy()
        self.compose.assert_not_called()
        self.mocks["cutover"].assert_not_called()
        self.assertEqual("blue", self.subject.state["active"])

    def test_failed_candidate_does_not_change_the_active_or_saved_previous_release(self) -> None:
        self.current["web"] = "new"
        self.subject.state.update(previous="green", previous_release=copy.deepcopy(self.release))
        candidate: deploy.Release = {**self.release, "release": "candidate", "fingerprints": self.current.copy()}
        self.mocks["ready"].side_effect = deploy.DeployError("not ready")
        with patch.object(self.subject, "build_release", return_value=candidate):
            with self.assertRaises(deploy.DeployError):
                self.subject.deploy()
        self.assertEqual("blue", self.subject.state["active"])
        self.assertEqual(self.release, self.subject.state.get("previous_release"))
        self.mocks["cutover"].assert_not_called()

    def test_blade_release_does_not_restart_queue_or_reverb(self) -> None:
        self.current["web"] = "blade"
        candidate: deploy.Release = {**self.release, "release": "candidate", "fingerprints": self.current.copy()}
        with patch.object(self.subject, "build_release", return_value=candidate):
            self.subject.deploy()
        self.mocks["cutover"].assert_called_once_with("green")
        self.mocks["update_role"].assert_not_called()


@unittest.skipUnless(shutil.which("docker"), "Docker Compose CLI is required")
class ComposeConfigurationTests(unittest.TestCase):
    def test_production_slots_are_isolated_and_resolved_secrets_keep_literal_dollars(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("docker-compose.yml", "docker-compose.production.yml"):
                shutil.copyfile(ROOT / name, root / name)
            environment = (ROOT / ".env.example").read_text()
            environment += "\nCOMPOSE_PROJECT_NAME=deployment-test\nDB_PASSWORD='pass$word${literal}'\n"
            (root / ".env").write_text(environment)
            subject = deploy.Deployment(root)
            subject.render()
            model = json.loads(subject.compose("--profile", "*", "config", "--format", "json").stdout)
            original_password = subject.model["services"]["penglipuran-db"]["environment"]["MYSQL_PASSWORD"]
            self.assertEqual(original_password, model["services"]["penglipuran-db"]["environment"]["MYSQL_PASSWORD"])
            original_health = subject.model["services"]["penglipuran-redis"]["healthcheck"]["test"]
            self.assertEqual(original_health, model["services"]["penglipuran-redis"]["healthcheck"]["test"])
            for slot in ("blue", "green"):
                service = model["services"]["penglipuran-" + slot]
                self.assertNotIn("build", service)
                self.assertNotIn("ports", service)
                self.assertEqual("false", service["labels"]["traefik.enable"])
                self.assertEqual("/tmp/octane-server-state.json", service["environment"]["OCTANE_STATE_FILE"])
            labels = model["services"]["penglipuran-gateway"]["labels"]
            self.assertIn("traefik.http.routers.deployment-test-gateway.rule", labels)
            self.assertNotIn("ports", model["services"]["penglipuran-gateway"])

            source: deploy.Fingerprints = {"web": "same", "backend": "same", "reverb": "same"}
            baseline = subject.configuration_fingerprints(source)
            subject.model["services"]["penglipuran-db"]["image"] = "mysql:changed"
            self.assertEqual(baseline, subject.configuration_fingerprints(source))
            subject.model["services"]["penglipuran-queue"]["cpus"] = 1.5
            changed = subject.configuration_fingerprints(source)
            self.assertEqual(baseline["web"], changed["web"])
            self.assertNotEqual(baseline["backend"], changed["backend"])
            subject.model["services"]["penglipuran-green"]["cpus"] = 1.0
            self.assertNotEqual(baseline["web"], subject.configuration_fingerprints(source)["web"])


class WorkerReadinessTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.subject = deploy.Deployment(Path(temporary.name))
        self.release: deploy.Release = {
            "image": "sha256:worker", "release": "worker", "environment": "/worker/.env",
            "fingerprints": {"web": "same", "backend": "same", "reverb": "same"},
        }

    def test_starting_workers_are_not_saved_until_docker_reports_healthy(self) -> None:
        for role in ("queue", "reverb"):
            with self.subTest(role=role):
                containers = [{"State": {"Running": True, "Health": {"Status": status}}, "RestartCount": 0}
                              for status in ("starting", "healthy")]
                with patch.object(self.subject, "render"), patch.object(self.subject, "up"), \
                        patch.object(self.subject, "container", side_effect=containers), \
                        patch.object(self.subject, "save") as save, patch.object(deploy.time, "sleep") as sleep:
                    self.subject.update_role(role, self.release)
                sleep.assert_called_once_with(2)
                save.assert_called_once_with()

    def test_unhealthy_or_unchecked_workers_cannot_mark_the_deployment_successful(self) -> None:
        for health in (None, {"Status": "unhealthy"}):
            for role in ("queue", "reverb"):
                with self.subTest(health=health, role=role):
                    container = {"State": {"Running": True, "Health": health}, "RestartCount": 0}
                    with patch.object(self.subject, "render"), patch.object(self.subject, "up"), \
                            patch.object(self.subject, "container", return_value=container), \
                            patch.object(self.subject, "save") as save:
                        with self.assertRaises(deploy.DeployError):
                            self.subject.update_role(role, self.release)
                    save.assert_not_called()

    def test_a_worker_readiness_timeout_is_reported_as_a_partial_deployment_failure(self) -> None:
        container = {"State": {"Running": True, "Health": {"Status": "starting"}}, "RestartCount": 0}
        with patch.object(self.subject, "render"), patch.object(self.subject, "up"), \
                patch.object(self.subject, "container", return_value=container), \
                patch.object(self.subject, "save") as save, patch.object(deploy.time, "sleep"), \
                patch.object(deploy.time, "monotonic", side_effect=[0, 0, 121]):
            with self.assertRaisesRegex(deploy.DeployError, "Web aktif, tetapi pembaruan queue gagal"):
                self.subject.update_role("queue", self.release)
        save.assert_not_called()


class InfrastructureTests(unittest.TestCase):
    def test_unchanged_infrastructure_keeps_the_pinned_image_without_restart_or_pull(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            subject = deploy.Deployment(Path(temporary))
            specification = {"image": "redis:7-alpine", "environment": {"SETTING": "old"}}
            subject.model = {"services": {"penglipuran-redis": specification.copy()}}
            subject.state["services"]["penglipuran-redis"] = {
                "reference": "redis:7-alpine", "image": "sha256:pinned", "fingerprint": deploy.digest([specification, {}]),
            }
            with patch.object(subject, "container", return_value={"Image": "sha256:pinned", "State": {"Running": True}}), \
                    patch.object(subject, "docker") as docker, patch.object(subject, "up") as up, \
                    patch.object(subject, "wait_service"):
                subject.pin_service("penglipuran-redis", specification)
            up.assert_not_called()
            docker.assert_not_called()
            self.assertEqual("sha256:pinned", subject.model["services"]["penglipuran-redis"]["image"])

    def test_changed_infrastructure_configuration_updates_only_that_service(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            subject = deploy.Deployment(Path(temporary))
            specification = {"image": "redis:7-alpine", "environment": {"SETTING": "new"}}
            subject.model = {"services": {"penglipuran-redis": specification.copy()}}
            subject.state["services"]["penglipuran-redis"] = {
                "reference": "redis:7-alpine", "image": "sha256:pinned", "fingerprint": "old",
            }
            with patch.object(subject, "container", return_value={"Image": "sha256:pinned", "State": {"Running": True}}), \
                    patch.object(subject, "docker") as docker, patch.object(subject, "up") as up, \
                    patch.object(subject, "wait_service"):
                subject.pin_service("penglipuran-redis", specification)
            up.assert_called_once_with("penglipuran-redis")
            docker.assert_not_called()


@unittest.skipUnless(os.name == "posix" and Path("/usr/bin/flock").exists(), "Requires util-linux flock on the VPS")
class DeploymentLockTests(unittest.TestCase):
    def test_lock_remains_held_after_the_wrapper_executes_python(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            shutil.copyfile(ROOT / "deploy.sh", root / "deploy.sh")
            (root / "scripts").mkdir()
            (root / "scripts/deploy.py").write_text(
                'from pathlib import Path\nimport time\nPath("started").touch()\ntime.sleep(2)\n')
            with subprocess.Popen(["bash", str(root / "deploy.sh"), "--status"], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) as first:
                deadline = time.monotonic() + 5
                while not (root / "started").exists():
                    if time.monotonic() > deadline:
                        first.kill()
                        self.fail("First deployment did not acquire the lock")
                    time.sleep(0.05)
                second = subprocess.run(["bash", str(root / "deploy.sh"), "--status"], capture_output=True, text=True)
                self.assertEqual(1, second.returncode)
                self.assertIn("Deployment lain masih berjalan", second.stderr)
                self.assertEqual(0, first.wait(timeout=5))


if __name__ == "__main__":
    unittest.main()
