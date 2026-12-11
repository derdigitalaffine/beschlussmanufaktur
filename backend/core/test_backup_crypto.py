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
                args = SimpleNamespace(archive=archive, key_file=key_file,
                                       destination=base / "apply", stack=stack, apply=True)
                with patch("backup.Compose") as compose:
                    with self.assertRaisesRegex(ValueError, error):
                        restore(args)
                    compose.assert_not_called()
