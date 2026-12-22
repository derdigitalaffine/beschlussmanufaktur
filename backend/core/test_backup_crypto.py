import importlib.util,sys,tempfile,json,tarfile,io,os
from pathlib import Path
from django.test import SimpleTestCase
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/'ops'))
from backup_crypto import encrypt,decrypt
from backup import validate,sha
class BackupCryptoTests(SimpleTestCase):
    def test_streaming_authenticated_roundtrip_tamper_and_no_existing_target_delete(self):
        with tempfile.TemporaryDirectory(dir=root,prefix='.backup-test-') as tmp:
            p=Path(tmp);source=p/'plain';source.write_bytes(os.urandom(3*1024*1024));key=os.urandom(32);archive=p/'safe';encrypt(source,archive,key,{'schema':1,'stack':'internal'});self.assertNotIn(source.read_bytes()[:50],archive.read_bytes());decrypt(archive,p/'restored',key);self.assertEqual(sha(source),sha(p/'restored'))
            with self.assertRaises(ValueError):decrypt(archive,p/'restored',key)
            self.assertTrue((p/'restored').exists());data=bytearray(archive.read_bytes());data[-20]^=1;(p/'bad').write_bytes(data)
            with self.assertRaises(Exception):decrypt(p/'bad',p/'rejected',key)
            self.assertFalse((p/'rejected').exists())
    def test_restore_manifest_and_traversal_rejection(self):
        with tempfile.TemporaryDirectory(dir=root,prefix='.backup-test-') as tmp:
            p=Path(tmp);payload=p/'db.dump';payload.write_bytes(b'database fixture');manifest={'schema':1,'stack':'internal','files':{'db.dump':{'sha256':sha(payload),'size':payload.stat().st_size}}};(p/'manifest.json').write_text(json.dumps(manifest));tar=p/'bundle'
            with tarfile.open(tar,'w') as out:
                out.add(payload,arcname='db.dump');out.add(p/'manifest.json',arcname='manifest.json')
            key=os.urandom(32);encrypt(tar,p/'safe',key,{'stack':'internal'});self.assertEqual(validate(p/'safe',key,p/'verified')['stack'],'internal')
            with tarfile.open(p/'evil-tar','w') as out:
                info=tarfile.TarInfo('../escape');info.size=1;out.addfile(info,io.BytesIO(b'x'))
            encrypt(p/'evil-tar',p/'evil',key,{'stack':'internal'})
            with self.assertRaises(ValueError):validate(p/'evil',key,p/'rejected')
            self.assertFalse((p/'escape').exists())


class RestoreProfileInventoryTests(SimpleTestCase):
    profiles = {
        "internal": (("backend",), ("db.dump", "files.tar", "caddy.tar", "tls.tar")),
        "external": (
            ("protected", "public"),
            ("protected-db.dump", "public-db.dump", "files.tar", "caddy.tar", "tls.tar"),
        ),
    }

    def bundle(self, base, stack, apps, files):
        from base64 import urlsafe_b64encode
        key = os.urandom(32)
        key_file = base / "key"
        key_file.write_bytes(urlsafe_b64encode(key))
        key_file.chmod(0o600)
        manifest = {
            "schema": 1,
            "stack": stack,
            "apps": apps,
            "files": {},
        }
        tar_path = base / "source.tar"
        with tarfile.open(tar_path, "w") as archive:
            for filename in files:
                fixture = f"synthetic {stack}: {filename}".encode()
                payload = base / filename
                payload.write_bytes(fixture)
                manifest["files"][filename] = {"size": len(fixture), "sha256": sha(payload)}
                archive.add(payload, arcname=filename)
            entry = json.dumps(manifest).encode()
            member = tarfile.TarInfo("manifest.json")
            member.size = len(entry)
            archive.addfile(member, io.BytesIO(entry))
        encrypted = base / "source.bmbak"
        encrypt(tar_path, encrypted, key, {"schema": 1, "stack": stack})
        return encrypted, key_file

    def cli(self, stack, archive, key_file, destination):
        from subprocess import run
        return run(
            [sys.executable, str(root / "ops" / "backup.py"), "restore", "--stack", stack,
             "--archive", str(archive), "--key-file", str(key_file),
             "--destination", str(destination)],
            capture_output=True, text=True, timeout=15, check=False,
        )

    def test_complete_authenticated_profiles_pass_read_only_cli(self):
        for stack, (apps, files) in self.profiles.items():
            with self.subTest(stack=stack), tempfile.TemporaryDirectory() as work:
                base = Path(work)
                archive, key_file = self.bundle(base, stack, dict.fromkeys(apps, {}), files)
                target = base / "verify"
                result = self.cli(stack, archive, key_file, target)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Authentifizierte Sicherung vollständig geprüft", result.stdout)
                self.assertEqual({p.name for p in target.iterdir()}, set(files) | {"manifest.json"})
                self.assertEqual(target.stat().st_mode & 0o777, 0o700)
                self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in target.iterdir()))
                self.assertEqual(list(base.glob(".bm-restore-*")), [])

    def test_invalid_authenticated_profiles_fail_cli_and_do_not_reach_compose(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from backup import restore
        cases = [
            ("internal", "tls.tar", None, None, "tls.tar"),
            ("external", "public-db.dump", None, None, "public-db.dump"),
            ("external", None, "public", None, "fehlt: public"),
            ("internal", None, None, "public", "unerwartete Einträge"),
            ("internal", None, None, "foreign.dump", "unerwartete Einträge"),
        ]
        for stack, omit_file, omit_app, add, error in cases:
            with self.subTest(stack=stack, error=error), tempfile.TemporaryDirectory() as work:
                base = Path(work)
                app_names, file_names = self.profiles[stack]
                apps = {name: {} for name in app_names if name != omit_app}
                files = [name for name in file_names if name != omit_file]
                if add and add.endswith(".dump"):
                    files.append(add)
                elif add:
                    apps[add] = {}
                archive, key_file = self.bundle(base, stack, apps, files)
                result = self.cli(stack, archive, key_file, base / "dry")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(error, result.stderr)
                self.assertNotIn("vollständig geprüft", result.stdout)
                self.assertFalse((base / "dry").exists())
                self.assertEqual(list(base.glob(".bm-restore-*")), [])
                args = SimpleNamespace(archive=archive, key_file=key_file,
                                       destination=base / "apply", stack=stack, apply=True)
                with patch("backup.Compose") as compose:
                    with self.assertRaisesRegex(ValueError, error):
                        restore(args)
                    compose.assert_not_called()
                self.assertFalse((base / "apply").exists())
                self.assertEqual(list(base.glob(".bm-restore-*")), [])


    def test_corrected_profile_and_key_can_reuse_the_same_destination(self):
        for stack, (apps, files) in self.profiles.items():
            with self.subTest(stack=stack), tempfile.TemporaryDirectory() as work:
                base = Path(work)
                archive, key_file = self.bundle(base, stack, dict.fromkeys(apps, {}), files)
                target = base / "checks" / "verify"
                other_stack = "internal" if stack == "external" else "external"
                wrong_key = base / "wrong-key"
                from base64 import urlsafe_b64encode
                wrong_key.write_bytes(urlsafe_b64encode(os.urandom(32)))
                wrong_key.chmod(0o600)
                for profile, key, message in ((other_stack, key_file, "anderen Stack"), (stack, wrong_key, "")):
                    result = self.cli(profile, archive, key, target)
                    self.assertEqual(result.returncode, 1, result.stdout)
                    if message:
                        self.assertIn(message, result.stderr)
                    self.assertFalse(target.exists())
                    self.assertEqual(list(target.parent.glob(".bm-restore-*")), [])
                result = self.cli(stack, archive, key_file, target)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual({p.name for p in target.iterdir()}, set(files) | {"manifest.json"})

    def test_existing_or_concurrently_occupied_destination_is_left_untouched(self):
        from unittest.mock import patch
        from backup import prepare_restore, validate
        from backup_crypto import read_key
        with tempfile.TemporaryDirectory() as work:
            base = Path(work)
            apps, files = self.profiles["internal"]
            archive, key_file = self.bundle(base, "internal", dict.fromkeys(apps, {}), files)
            empty = base / "existing-empty"
            empty.mkdir()
            result = self.cli("internal", archive, key_file, empty)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(list(empty.iterdir()), [])
            dangling = base / "dangling"
            absent = base / "absent"
            dangling.symlink_to(absent, target_is_directory=True)
            result = self.cli("internal", archive, key_file, dangling)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertTrue(dangling.is_symlink())
            self.assertFalse(absent.exists())
            target = base / "late"
            def occupy_after_validation(*args):
                manifest = validate(*args)
                target.mkdir()
                (target / "existing.txt").write_text("leave intact")
                return manifest
            with patch("backup.validate", side_effect=occupy_after_validation):
                with self.assertRaisesRegex(ValueError, "Prüfziel muss neu"):
                    prepare_restore(archive, read_key(key_file), target, "internal")
            self.assertEqual([p.name for p in target.iterdir()], ["existing.txt"])
            self.assertEqual((target / "existing.txt").read_text(), "leave intact")
            self.assertEqual(list(base.glob(".bm-restore-*")), [])

    def test_restore_requires_all_and_only_profile_databases_before_build_or_write(self):
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from unittest.mock import patch
        from backup import STACKS, restore

        cases = (
            ("internal", [set()], "Fehlende Datenbankdienste: db"),
            ("external", [{"protected-db"}], "Fehlende Datenbankdienste: public-db"),
            ("external", [{"protected-db", "public-db", "public"}], "ausschließlich laufenden Datenbanken"),
            ("external", [{"protected-db", "public-db"}, {"protected-db"}], "Fehlende Datenbankdienste: public-db"),
            ("external", [{"protected-db", "public-db"}, {"protected-db", "public-db", "public"}],
             "ausschließlich laufenden Datenbanken"),
        )
        for stack, observed, message in cases:
            with self.subTest(stack=stack, observed=observed), tempfile.TemporaryDirectory() as work:
                base = Path(work)
                apps, files = self.profiles[stack]
                archive, key_file = self.bundle(base, stack, dict.fromkeys(apps, {}), files)
                args = SimpleNamespace(archive=archive, key_file=key_file,
                                       destination=base / "verify", stack=stack, apply=True)
                statuses = iter(observed)
                operations = []

                def run(*cmd, input=None):
                    operations.append(cmd)
                    if cmd[0] == "ps":
                        return "\n".join(sorted(next(statuses, set())))
                    if cmd[0] == "build" or "check-empty" in cmd:
                        return ""
                    if "backup_manifest" in cmd:
                        return "{}"
                    if "psql" in cmd:
                        return "0"
                    self.fail(f"unexpected Compose write or service start: {cmd[0]}")

                stdout = io.StringIO()
                with patch("backup.Compose") as compose, redirect_stdout(stdout):
                    compose.return_value.config = STACKS[stack]
                    compose.return_value.run.side_effect = run
                    with self.assertRaisesRegex(ValueError, message):
                        restore(args)
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual({p.name for p in args.destination.iterdir()}, set(files) | {"manifest.json"})
                self.assertEqual(operations[-1], ("ps", "--status", "running", "--services"))
                self.assertEqual(sum(cmd[0] == "ps" for cmd in operations), len(observed))
                self.assertEqual(any(cmd[0] == "build" for cmd in operations), len(observed) == 2)

    def test_write_failures_require_another_isolated_target_without_restarting(self):
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from unittest.mock import patch
        from backup import STACKS, restore

        for stack, (apps, files) in self.profiles.items():
            config = STACKS[stack]
            databases = [service for service, _, _ in config["databases"]]
            writes = [("Datenbank", service) for service in databases]
            writes += [("Volume", volume) for volume in config["volumes"]]
            for i, failing in enumerate(writes):
                with self.subTest(stack=stack, failing=failing), tempfile.TemporaryDirectory() as work:
                    base = Path(work)
                    archive, key_file = self.bundle(base, stack, dict.fromkeys(apps, {}), files)
                    args = SimpleNamespace(archive=archive, key_file=key_file,
                                           destination=base / "verify", stack=stack, apply=True)
                    attempted = []

                    def run(*cmd, input=None):
                        if cmd[0] == "ps":
                            return "\n".join(databases)
                        if cmd[0] == "build" or "check-empty" in cmd:
                            return ""
                        if "backup_manifest" in cmd:
                            return "{}"
                        if "psql" in cmd:
                            return "0"
                        if "pg_restore" in cmd:
                            operation, filename = ("Datenbank", cmd[2]), cmd[2] + ".dump"
                        elif "volume_stream.py" in cmd and "restore" in cmd:
                            name = cmd[-1].removeprefix("/backup/")
                            operation, filename = ("Volume", name), name + ".tar"
                        else:
                            self.fail(f"unexpected Compose operation: {cmd[0]}")
                        attempted.append(operation)
                        self.assertEqual(input.read(), f"synthetic {stack}: {filename}".encode())
                        if operation == failing:
                            raise RuntimeError("raw transport diagnostic")
                        return ""

                    stdout = io.StringIO()
                    with patch("backup.Compose") as compose, redirect_stdout(stdout):
                        compose.return_value.config = config
                        compose.return_value.run.side_effect = run
                        with self.assertRaises(RuntimeError) as error:
                            restore(args)
                    self.assertIn(f"{failing[0]} {failing[1]}", str(error.exception))
                    self.assertIn("teilweise", str(error.exception))
                    self.assertIn("neuen, isolierten Ziel", str(error.exception))
                    self.assertNotIn("raw transport diagnostic", str(error.exception))
                    self.assertEqual(attempted, writes[:i + 1])
                    self.assertEqual(stdout.getvalue(), "")
                    self.assertTrue(args.destination.is_dir())


class BackupPublicationTests(SimpleTestCase):
    def invoke(self, base, *, stack, failure=None, old=False):
        from base64 import urlsafe_b64encode
        from contextlib import redirect_stdout
        from datetime import UTC, datetime
        from types import SimpleNamespace
        from unittest.mock import patch
        from backup import STACKS, backup, validate

        key, key_file = os.urandom(32), base / "key"
        key_file.write_bytes(urlsafe_b64encode(key))
        key_file.chmod(0o600)
        target = base / "backup"
        target.mkdir()
        final = target / f"bm-{stack}-20261213T010000Z.bmbak"
        status_file = base / "status" / "summary.json"
        if old:
            final.write_bytes(b"existing backup must be kept")
        args = SimpleNamespace(stack=stack, target=target, key_file=key_file, status_file=status_file)
        called = []

        def run(*cmd, output=None):
            called.append(cmd[0])
            if cmd[0] == "ps":
                return "\n".join([*STACKS[stack]["apps"], "caddy"]) + "\n"
            if output:
                output.write(b"synthetic volume or database")
            return ""

        def manage(app, *cmd):
            if cmd[0] == "backup_manifest":
                return "{}"
            return "on" if cmd[1] == "on" else "off"

        def checked(path, checked_key, destination):
            self.assertEqual(list(target.glob("*.bmbak")), [final] if old else [])
            self.assertTrue(path.is_file())
            if failure == "readback":
                raise ValueError("synthetic readback failure")
            return validate(path, checked_key, destination)

        stdout = io.StringIO()
        with patch("backup.Compose") as compose, patch("backup.datetime") as clock, \
                patch("backup.validate", side_effect=checked), redirect_stdout(stdout):
            clock.now.return_value = datetime(2026, 12, 13, 1, tzinfo=UTC)
            compose.return_value.config = STACKS[stack]
            compose.return_value.run.side_effect = run
            compose.return_value.manage.side_effect = manage
            if failure:
                with self.assertRaises((ValueError, FileExistsError)):
                    backup(args)
            else:
                backup(args)
        self.assertIn("start", called)
        self.assertEqual(list(target.glob(".bm-archive-*")), [])
        self.assertEqual(list(target.glob("*.partial")), [])
        status = json.loads((target / "last-backup.json").read_text())
        self.assertEqual(status["ok"], not failure)
        self.assertEqual(json.loads(status_file.read_text())["ok"], not failure)
        if failure:
            self.assertEqual(stdout.getvalue(), "")
            if old:
                self.assertEqual(final.read_bytes(), b"existing backup must be kept")
            else:
                self.assertFalse(final.exists())
        else:
            self.assertEqual(stdout.getvalue().strip(), str(final))
            self.assertEqual(status["sha256"], sha(final))
            self.assertEqual(final.stat().st_mode & 0o777, 0o600)
            self.assertEqual(validate(final, key, base / "reopen")["stack"], stack)

    def test_backup_is_visible_by_final_name_only_after_readback(self):
        for stack in ("internal", "external"):
            for failure, old in ((None, False), ("readback", False), ("collision", True)):
                with self.subTest(stack=stack, failure=failure), tempfile.TemporaryDirectory() as work:
                    self.invoke(Path(work), stack=stack, failure=failure, old=old)

    def test_backup_resume_failure_never_reports_operational_success(self):
        from base64 import urlsafe_b64encode
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from unittest.mock import patch
        from backup import STACKS, backup, validate

        for stack, stage in [(stack, stage) for stack in ("internal", "external")
                             for stage in ("maintenance", "still_on", "restart", "stopped_worker", "stopped_app", "inspect")]:
            with self.subTest(stack=stack, stage=stage), tempfile.TemporaryDirectory() as work:
                base = Path(work)
                key = os.urandom(32)
                key_file = base / "key"
                key_file.write_bytes(urlsafe_b64encode(key))
                key_file.chmod(0o600)
                target = base / "backups"
                shared = base / "status" / "summary.json"
                apps = STACKS[stack]["apps"]
                attempted = []
                listings = []

                def run(*cmd, output=None):
                    if cmd[0] == "ps":
                        listings.append(cmd)
                        services = [*apps, "caddy"]
                        if len(listings) > 1:
                            if stage == "inspect":
                                raise RuntimeError("private diagnostic")
                            if stage == "stopped_worker":
                                services.remove("caddy")
                            if stage == "stopped_app":
                                services.remove(apps[-1])
                        return "\n".join(services)
                    if cmd[0] == "start":
                        attempted.append(("start", cmd[1]))
                        if stage == "restart":
                            raise RuntimeError("private diagnostic")
                    if output:
                        output.write(b"synthetic volume or database")
                    return ""

                def manage(app, *cmd):
                    if cmd == ("maintenance", "off"):
                        attempted.append(("off", app))
                        if stage == "maintenance" and app == apps[0]:
                            raise RuntimeError("private diagnostic")
                        if stage == "still_on" and app == apps[0]:
                            return "on"
                    if cmd[0] == "backup_manifest":
                        return "{}"
                    return "on" if cmd[1] == "on" else "off"

                stdout = io.StringIO()
                with patch("backup.Compose") as compose, redirect_stdout(stdout):
                    compose.return_value.config = STACKS[stack]
                    compose.return_value.run.side_effect = run
                    compose.return_value.manage.side_effect = manage
                    with self.assertRaisesRegex(RuntimeError, "Wiederanlauf") as raised:
                        backup(SimpleNamespace(stack=stack, target=target, key_file=key_file, status_file=shared))
                self.assertNotIn("private diagnostic", str(raised.exception))
                self.assertEqual(stdout.getvalue(), "")
                expected = [("off", app) for app in apps]
                if stage not in ("maintenance", "still_on"):
                    expected.append(("start", "caddy"))
                self.assertEqual(attempted, expected)
                self.assertEqual(len(listings), 1 if stage in ("maintenance", "still_on", "restart") else 2)
                archives = list(target.glob("*.bmbak"))
                self.assertEqual(len(archives), 1)
                self.assertEqual(validate(archives[0], key, base / "checked")["stack"], stack)
                state = json.loads((target / "last-backup.json").read_text())
                self.assertFalse(state["ok"])
                self.assertEqual(state["archive"], archives[0].name)
                self.assertEqual(state["sha256"], sha(archives[0]))
                self.assertFalse(json.loads(shared.read_text())["ok"])

    def test_backup_requires_known_and_confirmed_maintenance_before_dump(self):
        from base64 import urlsafe_b64encode
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from unittest.mock import patch
        from backup import STACKS, backup

        for case in ("unknown", "did_not_freeze", "already_frozen"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as work:
                base = Path(work)
                key = base / "key"
                key.write_bytes(urlsafe_b64encode(os.urandom(32)))
                key.chmod(0o600)
                target = base / "backups"
                stack = "external"
                config = STACKS[stack]
                writes = []
                service_calls = []

                def run(*cmd, output=None):
                    service_calls.append(cmd[0])
                    if cmd[0] == "ps":
                        return "protected\npublic\ncaddy\n"
                    if output:
                        output.write(b"synthetic volume or database")
                    return ""

                def manage(app, *cmd):
                    if cmd == ("maintenance", "status"):
                        if case == "unknown" and app == "public":
                            return "unknown"
                        return "on" if case == "already_frozen" else "off"
                    if cmd[0] == "maintenance":
                        writes.append((app, cmd[1]))
                        return "off"
                    return "{}"

                args = SimpleNamespace(stack=stack, target=target, key_file=key, status_file=None)
                with patch("backup.Compose") as compose, redirect_stdout(io.StringIO()):
                    compose.return_value.config = config
                    compose.return_value.run.side_effect = run
                    compose.return_value.manage.side_effect = manage
                    if case == "already_frozen":
                        backup(args)
                    else:
                        with self.assertRaises((ValueError, RuntimeError)):
                            backup(args)
                status = json.loads((target / "last-backup.json").read_text())
                self.assertEqual(status["ok"], case == "already_frozen")
                self.assertEqual(bool(list(target.glob("*.bmbak"))), case == "already_frozen")
                if case == "unknown":
                    self.assertEqual(writes, [])
                    self.assertNotIn("stop", service_calls)
                    self.assertNotIn("start", service_calls)
                elif case == "did_not_freeze":
                    self.assertEqual(writes, [("protected", "on"), ("protected", "off")])
                else:
                    self.assertEqual(writes, [])
                self.assertEqual("exec" in service_calls, case == "already_frozen")
