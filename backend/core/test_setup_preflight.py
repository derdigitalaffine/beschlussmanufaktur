"""Black-box installer preflight with synthetic config and a stub Docker CLI."""
import os
import pty
import shlex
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
  'ps -aq --filter label=com.docker.compose.project=beschlussmanufaktur'|'ps -aq --filter label=com.docker.compose.project=beschlussmanufaktur-external')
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
  *' build')
    if [[ "$BM_TEST_SCENARIO" == edge-build-failed ]]; then
      echo 'Caddy frontend fixture build failed' >&2
      exit 1
    fi
    exit 0 ;;
  *' build '*) exit 0 ;;
  *' up -d --wait protected-db public-db')
    [[ "$BM_TEST_SCENARIO" != database-failed ]] || exit 81
    exit 0 ;;
  *' protected python manage.py migrate --noinput')
    [[ "$BM_TEST_SCENARIO" != protected-migration-failed ]] || exit 82
    exit 0 ;;
  *' public python manage.py migrate --noinput')
    [[ "$BM_TEST_SCENARIO" != public-migration-failed ]] || exit 83
    exit 0 ;;
  *' up -d --wait --no-build')
    [[ "$BM_TEST_SCENARIO" != services-failed ]] || exit 84
    exit 0 ;;
  *' exec -T protected '*)
    [[ "$BM_TEST_SCENARIO" != protected-readiness-failed ]] || exit 85
    exit 0 ;;
  *' exec -T public '*)
    [[ "$BM_TEST_SCENARIO" != public-readiness-failed ]] || exit 86
    exit 0 ;;
  *' exec -T '*) exit 0 ;;
  *) exit 99 ;;
esac
""")
        stub.chmod(0o700)
        self.env = {**os.environ, "PATH": f"{workspace}:{os.environ['PATH']}",
                    "BM_TEST_DOCKER_LOG": str(self.log)}
        for key in ("SMTP_HOST", "SMTP_FROM"):
            self.env.pop(key, None)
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

    def test_empty_effective_smtp_settings_are_rejected_before_docker(self):
        for key in ("SMTP_HOST", "SMTP_FROM"):
            for value in ("", "  "):
                with self.subTest(key=key, value=value):
                    result = subprocess.run(self.args, cwd=ROOT, env={**self.env, key: value},
                                            input="j\nj\n", text=True, capture_output=True, timeout=15)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(f"{key} setzen (Shell-Umgebung)", result.stderr)
                    self.assertNotIn("Erstinstallation ausführen?", result.stderr)
                    self.assertFalse(self.log.exists())

    def test_valid_shell_smtp_override_reaches_confirmation_without_printing_values(self):
        env = {**self.env, "BM_TEST_SCENARIO": "empty", "SMTP_HOST": "private-mail.example.invalid",
               "SMTP_FROM": "private-sender@example.invalid"}
        result = subprocess.run(self.args, cwd=ROOT, env=env, input="j\nn\n",
                                text=True, capture_output=True, timeout=15)
        self.assertIn("Erstinstallation ausführen?", result.stderr)
        self.assertNotIn("private-mail.example.invalid", result.stderr)
        self.assertNotIn("private-sender@example.invalid", result.stderr)
        self.assertNotRegex(self.log.read_text(), r"\b(build|migrate|up|down)\b")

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

    def test_edge_build_failure_prevents_database_start_and_migrations(self):
        before = self.config.read_bytes()
        result = subprocess.run(self.args, cwd=ROOT, env={**self.env, "BM_TEST_SCENARIO": "edge-build-failed"},
                                input="j\nj\n", text=True, capture_output=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FEHLER [Build]", result.stderr)
        self.assertIn("Caddy frontend fixture build failed", result.stderr)
        self.assertNotIn("Erstinstallation des Stacks", result.stderr)
        self.assertNotRegex(self.log.read_text(), r"\b(up|run|migrate|exec|down)\b")
        self.assertEqual(self.config.read_bytes(), before)

    def test_internal_edge_build_failure_also_precedes_initial_account_setup(self):
        config = self.config.with_name("internal.env")
        args = ["bash", "setup.sh", "--stack", "internal", "--env-file", str(config)]
        made = subprocess.run(args + ["--config-only"], cwd=ROOT, env=self.env,
                              input="\n\n\nn\nn\n\n", text=True, capture_output=True, timeout=15)
        self.assertEqual(made.returncode, 0, made.stderr)
        content = config.read_text().replace("SMTP_HOST=''", "SMTP_HOST='mail.example.invalid'")
        config.write_text(content + "SMTP_FROM='setup@example.invalid'\n")
        # The real internal installer deliberately requires a terminal on both
        # standard streams before it may reach any account-creation operation.
        master, slave = pty.openpty()
        try:
            os.write(master, b"j\nj\n")
            result = subprocess.run(args, cwd=ROOT, env={**self.env, "BM_TEST_SCENARIO": "edge-build-failed"},
                                    stdin=slave, stdout=slave, stderr=subprocess.PIPE, text=True, timeout=15)
        finally:
            os.close(slave)
            os.close(master)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FEHLER [Build]", result.stderr)
        self.assertNotRegex(self.log.read_text(), r"\b(up|run|migrate|exec|bootstrap|down)\b")

    def test_external_setup_starts_only_after_all_service_images_are_built(self):
        result = subprocess.run(self.args, cwd=ROOT, env={**self.env, "BM_TEST_SCENARIO": "empty"},
                                input="j\nj\n", text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.log.read_text().splitlines()
        steps = [suffix for suffix in (
            " build", " build backup-tools", " up -d --wait protected-db public-db",
            " run --rm -T --no-deps protected python manage.py migrate --noinput",
            " run --rm -T --no-deps public python manage.py migrate --noinput",
            " up -d --wait --no-build",
        )]
        indices = [next(i for i, call in enumerate(calls) if call.endswith(step)) for step in steps]
        self.assertEqual(indices, sorted(indices))
        self.assertNotIn("manage.py bootstrap", self.log.read_text())
        self.assertIn("Bereit: protected", result.stderr)
        self.assertIn("Bereit: public", result.stderr)

    def test_external_setup_stops_at_each_failed_stage_without_rollback_or_success(self):
        operations = (
            "build", "build backup-tools", "up -d --wait protected-db public-db",
            "run --rm -T --no-deps protected python manage.py migrate --noinput",
            "run --rm -T --no-deps public python manage.py migrate --noinput",
            "up -d --wait --no-build", "exec -T protected", "exec -T public",
        )
        config = self.config.with_name("external Test.env")
        config.write_bytes(self.config.read_bytes())
        config.chmod(0o600)
        args = [*self.args[:-1], str(config)]
        for length, phase, scenario in (
            (3, "Datenbank", "database-failed"),
            (4, "Datenbankschema extern", "protected-migration-failed"),
            (5, "Datenbankschema extern", "public-migration-failed"),
            (6, "Dienststart", "services-failed"),
            (7, "Readiness", "protected-readiness-failed"),
            (8, "Readiness", "public-readiness-failed"),
        ):
            with self.subTest(scenario=scenario):
                self.log.write_text("")
                before = config.read_bytes()
                mode = config.stat().st_mode
                result = subprocess.run(
                    args, cwd=ROOT, env={**self.env, "BM_TEST_SCENARIO": scenario},
                    input="j\nj\n", text=True, capture_output=True, timeout=15,
                )
                self.assertEqual(result.returncode, 78 + length)
                self.assertIn(f"FEHLER [{phase}]", result.stderr)
                self.assertNotIn("Erstinstallation des Stacks", result.stderr)
                self.assertNotIn("Bereit: public", result.stderr)
                self.assertEqual("Bereit: protected" in result.stderr, scenario == "public-readiness-failed")
                self.assertEqual(config.read_bytes(), before)
                self.assertEqual(config.stat().st_mode, mode)
                hints = [line.strip() for line in result.stderr.splitlines()
                         if line.strip().startswith("docker compose ")]
                self.assertEqual(len(hints), 1, result.stderr)
                self.assertEqual(shlex.split(hints[0]), [
                    "docker", "compose", "--env-file", str(config), "-f",
                    str(ROOT / "compose.external.yaml"), "ps", "--all",
                ])
                self.assertNotIn("Setup erneut ausführen.", result.stderr)
                calls = self.log.read_text().splitlines()
                self.assertFalse(any(call.endswith(" ps --all") for call in calls))
                mutations = [call for call in calls
                             if any(f" {command} " in f"{call} " for command in
                                    ("build", "up", "run", "exec", "down", "rm", "prune", "volume"))]
                self.assertEqual(len(mutations), length, calls)
                for call, operation in zip(mutations, operations[:length]):
                    self.assertIn(" " + operation + " ", call + " ")

    def test_external_dialog_rejects_case_equivalent_hosts_without_writing(self):
        target = self.config.with_name("same-host.env")
        result = subprocess.run(
            ["bash", "setup.sh", "--stack", "external", "--env-file", str(target), "--config-only"],
            cwd=ROOT, env=self.env, input="Portal.Example.Invalid\nportal.example.invalid\n\nn\n\n",
            text=True, capture_output=True, timeout=15,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("getrennte Hosts", result.stderr)
        self.assertFalse(target.exists())
        self.assertFalse(self.log.exists())

    def test_external_check_rejects_case_equivalent_hosts_in_file(self):
        text = self.config.read_text().replace("info.localhost", "GREMIEN.LocalHost")
        self.config.write_text(text)
        for args, answer in ((["--check"], ""), (["--config-only"], ""), ([], "j\nn\n")):
            with self.subTest(args=args):
                result = subprocess.run(self.args + args, cwd=ROOT, env=self.env,
                                        input=answer, text=True, capture_output=True, timeout=15)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("verschiedene Hosts (.env)", result.stderr)
                self.assertNotIn("GREMIEN.LocalHost", result.stderr)
                self.assertFalse(self.log.exists())
                self.assertEqual(self.config.read_text(), text)

    def test_external_check_validates_effective_shell_hosts_and_empty_default(self):
        # The file itself is valid; the shell can change the name Compose sees.
        source = self.config.read_text()
        for overrides, reason in (
            ({"PROTECTED_HOST": "INFO.LOCalhost"}, "verschiedene Hosts (Shell-Umgebung)"),
            ({"PROTECTED_HOST": "https://not-a-host.invalid"}, "Ungültiger Hostname: PROTECTED_HOST (Shell-Umgebung)"),
        ):
            with self.subTest(overrides=overrides):
                result = subprocess.run(self.args + ["--check"], cwd=ROOT, env={**self.env, **overrides},
                                        text=True, capture_output=True, timeout=15)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
                self.assertFalse(self.log.exists())
                self.assertEqual(self.config.read_text(), source)
        allowed = subprocess.run(
            self.args + ["--check"], cwd=ROOT,
            env={**self.env, "PROTECTED_HOST": "", "PUBLIC_HOST": "Portal.Beispiel.Invalid"},
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        self.assertIn("Compose-Konfiguration gültig", allowed.stderr)
        self.assertEqual(self.config.read_text(), source)
        self.assertNotRegex(self.log.read_text(), r"\b(build|ps|migrate|up|down)\b")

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
