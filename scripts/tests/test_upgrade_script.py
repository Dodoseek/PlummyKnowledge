"""deploy/scripts/upgrade.sh (ADR-041 §3): what it refuses before it touches anything.

The whole upgrade with a rollback runs against real stacks in the CI job "Upgrade from the latest release"; these
tests cover the arguments and the early refusals with stand-ins for docker and git on PATH.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "scripts" / "upgrade.sh"
CI = ROOT / ".github" / "workflows" / "ci.yml"
RELEASE = ROOT / ".github" / "workflows" / "release.yml"
COMPOSE = ROOT / "compose.prod.yaml"


def _executable(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class UpgradeScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "deploy" / "scripts").mkdir(parents=True)
        (self.root / "deploy" / "prod").mkdir(parents=True)
        shutil.copy(SCRIPT, self.root / "deploy" / "scripts" / "upgrade.sh")
        (self.root / "VERSION").write_text("1.2.0\n", encoding="utf-8")
        (self.root / "deploy" / "prod" / ".env").write_text("PUBLIC_URL=https://x\n", encoding="utf-8")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "calls.log"
        self.running = "1.1.0"
        self.embeddings = False  # a running embedding-service in the project
        # docker: "compose version" works, "exec backend cat /VERSION" prints the running version (or fails).
        _executable(
            self.bin / "docker",
            f'echo "[$COMPOSE_PROFILES] docker $*" >> "{self.log}"\n'
            'case "$*" in\n'
            '  "compose version") exit 0 ;;\n'
            '  *"exec -T backend cat /VERSION"*) [ -n "$RUNNING" ] || exit 1; echo "$RUNNING" ;;\n'
            '  "compose ps -q backend") echo backend-id ;;\n'
            '  "inspect -f "*com.docker.compose.project*) echo plummy ;;\n'
            '  "ps -q --filter label=com.docker.compose.project=plummy "*service=embedding-service) echo "$EMBEDDINGS" ;;\n'
            '  *) exit 0 ;;\n'
            "esac\n",
        )
        _executable(self.bin / "git", f'echo "git $*" >> "{self.log}"\nexit 0\n')

    def run_script(self, *args: str, running: str | None = "1.1.0") -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "RUNNING": running or ""}
        for name in ("COMPOSE_FILE", "COMPOSE_ENV_FILES", "COMPOSE_PROFILES"):
            env.pop(name, None)
        env["EMBEDDINGS"] = "embedding-id" if self.embeddings else ""
        return subprocess.run(
            ["sh", str(self.root / "deploy" / "scripts" / "upgrade.sh"), *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def calls(self) -> str:
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    def test_arguments_are_checked_before_anything_runs(self) -> None:
        for args in ([], ["1.2.0", "--here"], ["1.2.0"], ["1.2.0", "--bogus"], ["latest", "--check"]):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(self.calls(), "")

    def test_a_stopped_stack_is_refused(self) -> None:
        result = self.run_script("--here", "--check", running=None)
        self.assertEqual(result.returncode, 1)
        self.assertIn("the stack is not running", result.stderr)
        self.assertNotIn("compose stop", self.calls())

    def test_the_installed_version_is_refused_without_stopping_anything(self) -> None:
        result = self.run_script("--here", "--check", running="1.2.0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("1.2.0 is already installed", result.stderr)
        calls = self.calls()
        for forbidden in ("compose stop", "compose down", "compose pull", "compose build", "checkout"):
            self.assertNotIn(forbidden, calls)

    def test_a_missing_env_file_is_refused(self) -> None:
        (self.root / "deploy" / "prod" / ".env").unlink()
        result = self.run_script("--here", "--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn(".env is missing", result.stderr)

    def pulls(self) -> list[str]:
        return [line for line in self.calls().splitlines() if "docker compose pull" in line]

    def test_a_running_embedding_service_is_upgraded_too(self) -> None:
        # ADR-043: it was started with --profile, which the script cannot see. Without its profile the service
        # would be removed as an orphan.
        env_file = self.root / "deploy" / "prod" / ".env"
        self.embeddings = True
        for line, profiles in (
            ("", "local-embeddings"),
            ("COMPOSE_PROFILES=s3\n", "s3,local-embeddings"),
            ("COMPOSE_PROFILES=s3,local-embeddings\n", ""),  # Compose reads the file itself
        ):
            with self.subTest(line=line):
                self.log.unlink(missing_ok=True)
                env_file.write_text("PUBLIC_URL=https://x\n" + line, encoding="utf-8")
                self.run_script("--here", "--check")
                self.assertEqual(self.pulls(), [f"[{profiles}] docker compose pull --quiet"])

    def test_without_the_service_no_profile_is_added(self) -> None:
        self.run_script("--here", "--check")
        self.assertEqual(self.pulls(), ["[] docker compose pull --quiet"])

    def test_unknown_image_sources_are_refused(self) -> None:
        env_result = subprocess.run(
            ["sh", str(self.root / "deploy" / "scripts" / "upgrade.sh"), "--here", "--check"],
            capture_output=True,
            text=True,
            env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "PLUMMY_IMAGE_SOURCE": "ftp"},
            check=False,
        )
        self.assertEqual(env_result.returncode, 2)
        self.assertIn("PLUMMY_IMAGE_SOURCE", env_result.stderr)


class UpgradeWiringTests(unittest.TestCase):
    def test_migrate_records_the_installed_version(self) -> None:
        compose = COMPOSE.read_text(encoding="utf-8")
        self.assertIn("python -m plummy.cli upgrade record-version", compose)
        self.assertIn("UPDATE_CHECK_ENABLED: ${UPDATE_CHECK_ENABLED:-false}", compose)

    def test_ci_upgrades_from_the_latest_release_with_a_rollback(self) -> None:
        workflow = CI.read_text(encoding="utf-8")
        # The base is the newest release before this commit, so the release commit itself is not "upgraded" to
        # its own version.
        self.assertIn("git tag --list 'v[0-9]*.[0-9]*.[0-9]*' --no-contains HEAD --sort=-v:refname", workflow)
        self.assertIn("PLUMMY_UPGRADE_FAULT=after-migrate", workflow)
        self.assertIn("smoke.py\" verify-upgrade", workflow)
        # The rollback test must reach the injected fault, not stop at an earlier refusal.
        self.assertIn('grep -q "injected fault after the migrations"', workflow)

    def test_preflight_does_not_need_the_roles_of_the_new_version(self) -> None:
        self.assertIn("python -m plummy.check_config --no-database", SCRIPT.read_text(encoding="utf-8"))

    def test_release_publishes_signed_images_with_provenance(self) -> None:
        workflow = RELEASE.read_text(encoding="utf-8")
        for name in ("backend", "worker-ingestion", "embedding-service", "web", "postgres", "redis", "versitygw"):
            self.assertIn(f"name: {name},", workflow)
        self.assertIn("cosign sign --yes", workflow)
        self.assertIn("actions/attest-build-provenance@", workflow)
        self.assertIn("plummyknowledge/", workflow)


if __name__ == "__main__":
    unittest.main()
