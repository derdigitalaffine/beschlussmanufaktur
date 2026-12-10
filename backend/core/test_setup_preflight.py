"""Black-box installer preflight with synthetic config and a stub Docker CLI."""
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[2]


class SetupPreflightTests(TestCase):
    def setUp(self):
        workspace = Path(self.enterContext(TemporaryDirectory()))
        self.config = workspace / "external.env"
        self.log = workspace / "docker.log"
        stub = workspace / "docker"
        stub.write_text("""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$BM_TEST_DOCKER_LOG"
case "$*" in
  'compose version'|info|*' config --quiet') exit 0 ;;
  'ps -aq --filter label=com.docker.compose.project=beschlussmanufaktur')
    case "$BM_TEST_SCENARIO" in
      other-failed) echo 'private fixture diagnostic' >&2; exit 1 ;;
      other-present) echo 'fixture-container' ;;
    esac
    exit 0 ;;
  *' ps --all --services')
    case "$BM_TEST_SCENARIO" in
      compose-failed) echo 'private fixture diagnostic' >&2; exit 1 ;;
      stopped-started) printf 'public-db\npublic\n' ;;
      database-only) printf 'protected-db\npublic-db\n' ;;
    esac
    exit 0 ;;
  *) exit 99 ;;
esac
""")
        stub.chmod(0o700)
        self.env = {**os.environ, "PATH": f"{workspace}:{os.environ['PATH']}",
                    "BM_TEST_DOCKER_LOG": str(self.log)}
        self.args = ["bash", "setup.sh", "--stack", "external", "--env-file", str(self.config)]
        made = subprocess.run(self.args + ["--config-only"], cwd=ROOT, env=self.env,
                              input="\n\n\nn\n\n", text=True, capture_output=True, timeout=15)
        self.assertEqual(made.returncode, 0, made.stderr)
        with self.config.open("a") as conf:
            conf.write("SMTP_PORT=587\nSMTP_STARTTLS=true\nSMTP_SSL=false\n")
        content = self.config.read_text().replace("SMTP_HOST=''", "SMTP_HOST='mail.example.invalid'")
        self.config.write_text(content + "SMTP_FROM='setup@example.invalid'\n")

    def launch(self, scenario, answer):
        self.log.write_text("")
        before = self.config.read_bytes()
        result = subprocess.run(self.args, cwd=ROOT, env={**self.env, "BM_TEST_SCENARIO": scenario},
                                input=f"j\n{answer}\n", text=True, capture_output=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertNotIn("private fixture diagnostic", result.stderr)
        self.assertNotIn("Erstinstallation des Stacks", result.stderr)
        self.assertNotRegex(self.log.read_text(), r"\b(build|migrate|up|down)\b")
        return result.stderr

    def test_inventory_failure_cannot_reach_installation_confirmation_or_build(self):
        for scenario, reason in (
            ("other-failed", "andere Betriebszone konnte nicht geprüft"),
            ("compose-failed", "Bestehende Dienste konnten nicht geprüft"),
        ):
            with self.subTest(scenario=scenario):
                text = self.launch(scenario, "j")
                self.assertIn(reason, text)
                self.assertNotIn("Erstinstallation ausführen?", text)

    def test_existing_zone_or_stopped_application_is_still_refused(self):
        for scenario, reason in (
            ("other-present", "Andere Betriebszone auf demselben Docker-Host"),
            ("stopped-started", "Bereits vorhandener Dienst erkannt (public)"),
        ):
            with self.subTest(scenario=scenario):
                text = self.launch(scenario, "j")
                self.assertIn(reason, text)
                self.assertNotIn("Erstinstallation ausführen?", text)

    def test_empty_or_database_only_host_can_reach_confirmation(self):
        for scenario in ("empty", "database-only"):
            with self.subTest(scenario=scenario):
                text = self.launch(scenario, "n")
                self.assertIn("Erstinstallation ausführen?", text)
                self.assertIn("Deployment nicht gestartet.", text)

    def test_single_profile_never_falls_back_to_partial_installation(self):
        target = self.config.with_name("untouched.env")
        for flags in ([], ["--check"], ["--config-only"]):
            with self.subTest(flags=flags):
                rejected = subprocess.run(
                    ["bash", "setup.sh", "--stack", "single", "--env-file", str(target), *flags],
                    cwd=ROOT, env=self.env, input="", text=True, capture_output=True, timeout=15,
                )
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn("Einzelserver-Profil (--stack single) ist noch nicht verfügbar", rejected.stderr)
                self.assertIn("installiert nur das Fachsystem", rejected.stderr)
                self.assertNotIn("Erstinstallation ausführen?", rejected.stderr)
                self.assertFalse(target.exists())
                self.assertFalse(self.log.exists())

    def test_help_names_the_supported_zones_and_single_host_limit(self):
        out = subprocess.run(["bash", "setup.sh", "--help"], cwd=ROOT, env=self.env,
                             text=True, capture_output=True, timeout=15, check=True).stdout
        self.assertIn("internal = nur internes Fachsystem", out)
        self.assertIn("Einzelserver-Profil (single) ist noch nicht verfügbar", out)
        self.assertFalse(self.log.exists())
