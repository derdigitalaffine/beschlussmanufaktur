"""Defensive optional status output regression, isolated synthetic data only."""
import base64
import contextlib
import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"ops"))
import backup as operator


class FakeCompose:
    """Synthetic maintenance/worker/dump state, never invokes Docker."""
    def __init__(self, stack, fail_dump=False):
        self.config=operator.STACKS[stack]
        self.running=set(self.config["apps"]+self.config["workers"])
        self.maintenance={app:"off" for app in self.config["apps"]}
        self.fail_dump=fail_dump

    def run(self,*args,output=None,input=None):
        if args[:4]==("ps","--status","running","--services"):
            return "\n".join(sorted(self.running))
        if args[0]=="stop":
            self.running.difference_update(args[1:])
            return ""
        if args[0]=="start":
            self.running.update(args[1:])
            return ""
        if output is not None:
            if self.fail_dump and "pg_dump" in args:raise RuntimeError("Synthetic capture failed")
            output.write(("Synthetic content: "+str(args[0])).encode())
            return ""
        raise AssertionError("Unexpected synthetic Compose call")

    def manage(self,app,*args):
        if args==("maintenance","status"):
            return self.maintenance[app]
        if args[0]=="maintenance" and args[1] in ("on","off"):
            self.maintenance[app]=args[1]
            return args[1]
        if args==("backup_manifest",):
            return json.dumps({"schema":1,"role":app,"migrations":{"test":"synthetic"}})
        raise AssertionError("Unexpected synthetic manage call")


class Clock(datetime):
    moment=datetime(2027,1,1,12,tzinfo=timezone.utc)

    @classmethod
    def now(cls,tz=None):
        return cls.moment.astimezone(tz) if tz else cls.moment.replace(tzinfo=None)


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


def tree_snapshot(root):
    entries={}
    for path in sorted(root.rglob("*")):
        mode=path.lstat().st_mode
        if stat.S_ISLNK(mode):
            value=os.readlink(path)
        elif stat.S_ISREG(mode):
            value=digest(path)
        else:
            value=None
        entries[str(path.relative_to(root))]=(mode,value)
    return entries


def make_key(root):
    path=root/"synthetic.key"
    path.write_bytes(base64.urlsafe_b64encode(bytes(range(32))))
    path.chmod(0o600)
    return path


def minimal(stack,ok=True):
    return {"ok":ok,"created_at":Clock.moment.isoformat(),"stack":stack}


def args(stack,target,key,status):
    return SimpleNamespace(stack=stack,target=str(target),key_file=str(key),status_file=str(status))


class BackupSummaryTests(unittest.TestCase):
    def test_invalid_status_targets_fail_before_any_backup_operation(self):
        cases=("inside_target","target_itself","key","key_hardlink","directory",
               "foreign_file","wrong_stack","bad_date","extra_fields","oversized",
               "symlink","dangling_symlink","fifo","bad_parent")
        for stack in operator.STACKS:
            for case in cases:
                with self.subTest(stack=stack,case=case), tempfile.TemporaryDirectory() as temporary:
                    root=Path(temporary)
                    target=root/"backup"
                    key=make_key(root)
                    status=root/"status.json"
                    if case=="inside_target":
                        target.mkdir(mode=0o700)
                        status=target/"last-backup.json"
                        status.write_text("Existing synthetic private backup metadata")
                        status.chmod(0o600)
                    elif case=="target_itself":
                        status=target
                    elif case=="key":
                        status=key
                    elif case=="key_hardlink":
                        os.link(key,status)
                    elif case=="directory":
                        status.mkdir(mode=0o710)
                    elif case=="foreign_file":
                        status.write_text("Unrelated synthetic local file")
                    elif case=="wrong_stack":
                        status.write_text(json.dumps(minimal("external" if stack=="internal" else "internal")))
                    elif case=="bad_date":
                        status.write_text(json.dumps({**minimal(stack),"created_at":"2027-01-01"}))
                    elif case=="extra_fields":
                        status.write_text(json.dumps({**minimal(stack),"other":"Synthetic unrelated field"}))
                    elif case=="oversized":
                        status.write_text(json.dumps(minimal(stack))+" "*5000+"unrelated content")
                    elif case=="symlink":
                        neighbor=root/"neighbor.json"
                        neighbor.write_text(json.dumps(minimal(stack)))
                        status.symlink_to(neighbor)
                    elif case=="dangling_symlink":
                        status.symlink_to(root/"absent.json")
                    elif case=="fifo":
                        os.mkfifo(status,0o600)
                    elif case=="bad_parent":
                        parent=root/"ordinary_file"
                        parent.write_text("Unrelated synthetic path")
                        status=parent/"status.json"
                    before=tree_snapshot(root)
                    with patch.object(operator,"Compose") as compose:
                        with self.assertRaises(ValueError):
                            operator.backup(args(stack,target,key,status))
                        compose.assert_not_called()
                    self.assertEqual(tree_snapshot(root),before)
        print("Backup summary: 28 rejected synthetic paths, no Compose or file mutation.")

    def test_valid_summary_creation_replacement_and_backup_failure_preserve_neighbors(self):
        for stack in operator.STACKS:
            with self.subTest(stack=stack), tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary)
                target=root/"backup"
                key=make_key(root)
                key_hash=digest(key)
                status_dir=root/"status"
                status_dir.mkdir(mode=0o710)
                mode_before=stat.S_IMODE(status_dir.stat().st_mode)
                status=status_dir/"last.json"
                neighbor=status.with_suffix(".new")
                neighbor.write_text("Unrelated synthetic neighbor")
                neighbor.chmod(0o600)
                neighbor_hash=digest(neighbor)
                def backup(fail=False):
                    compose=FakeCompose(stack,fail_dump=fail)
                    with patch.object(operator,"Compose",return_value=compose), patch.object(operator,"datetime",Clock):
                        if fail:
                            with self.assertRaisesRegex(RuntimeError,"Synthetic capture failed"):
                                operator.backup(args(stack,target,key,status))
                        else:
                            with contextlib.redirect_stdout(io.StringIO()):
                                operator.backup(args(stack,target,key,status))
                    self.assertEqual(compose.maintenance,{app:"off" for app in compose.config["apps"]})
                    self.assertEqual(compose.running,set(compose.config["apps"]+compose.config["workers"]))
                    self.assertEqual(digest(key),key_hash)
                    self.assertEqual(digest(neighbor),neighbor_hash)
                    self.assertEqual(stat.S_IMODE(status_dir.stat().st_mode),mode_before)
                    self.assertEqual(stat.S_IMODE(status.stat().st_mode),0o644)
                    self.assertEqual(list(status_dir.glob(".bm-status-*")),[])
                    public=json.loads(status.read_text())
                    self.assertEqual(public,minimal(stack,not fail))
                    private=json.loads((target/"last-backup.json").read_text())
                    self.assertEqual(private["ok"],not fail)
                    self.assertEqual(stat.S_IMODE((target/"last-backup.json").stat().st_mode),0o600)
                    Clock.moment+=timedelta(seconds=2)
                backup()
                first=list(target.glob("*.bmbak"))
                self.assertEqual(len(first),1)
                first_hash=digest(first[0])
                backup()
                archives=list(target.glob("*.bmbak"))
                self.assertEqual(len(archives),2)
                self.assertEqual(digest(first[0]),first_hash)
                for i,archive in enumerate(archives):
                    manifest=operator.prepare_restore(archive,operator.read_key(key),root/f"verified-{i}",stack)
                    self.assertEqual(manifest["stack"],stack)
                    self.assertEqual(set(manifest["apps"]),set(operator.STACKS[stack]["apps"]))
                backup(fail=True)
                self.assertEqual(set(target.glob("*.bmbak")),set(archives))
        print("Backup summary: four actual authenticated synthetic archives, two capture failures; existing summaries and file modes verified.")

    def test_atomic_output_failures_keep_existing_files_and_remove_temporary_files(self):
        for stack in operator.STACKS:
            with self.subTest(stack=stack), tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary)
                path=root/"summary.json"
                old=minimal(stack,False)
                path.write_text(json.dumps(old))
                path.chmod(0o644)
                before=tree_snapshot(root)
                with patch.object(operator.os,"replace",side_effect=OSError("Synthetic atomic write failure")):
                    with self.assertRaises(OSError):
                        operator.write_summary(path,minimal(stack))
                self.assertEqual(tree_snapshot(root),before)
                path.unlink()
                before=tree_snapshot(root)
                with patch.object(operator.os,"link",side_effect=FileExistsError("Synthetic occupation")):
                    with self.assertRaises(FileExistsError):
                        operator.write_summary(path,minimal(stack))
                self.assertEqual(tree_snapshot(root),before)
                # Revalidate a legitimate preflight path if another local task
                # later occupies it with unrelated data.
                target=root/"archives"
                key=make_key(root)
                prepared=operator.prepare_summary_path(path,target,key,stack)
                path.write_text("Unrelated late synthetic file")
                before=tree_snapshot(root)
                with self.assertRaises(ValueError):
                    operator.write_summary(prepared,minimal(stack))
                self.assertEqual(tree_snapshot(root),before)
        print("Backup summary: six atomic-failure/revalidation controls preserve files and clean staging.")

    def test_legitimate_new_parent_and_resolved_parent_paths(self):
        for stack in operator.STACKS:
            with self.subTest(stack=stack), tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary)
                key=make_key(root)
                path=root/"status"/"nested"/"summary.json"
                prepared=operator.prepare_summary_path(path,root/"backup",key,stack)
                operator.write_summary(prepared,minimal(stack))
                self.assertEqual(json.loads(path.read_text()),minimal(stack))
                self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o644)
                actual=root/"existing"
                actual.mkdir(mode=0o710)
                mode_before=stat.S_IMODE(actual.stat().st_mode)
                parent_link=root/"linked_parent"
                parent_link.symlink_to(actual,target_is_directory=True)
                linked=operator.prepare_summary_path(parent_link/"summary.json",root/"backup",key,stack)
                self.assertEqual(linked,actual/"summary.json")
                operator.write_summary(linked,minimal(stack))
                self.assertTrue(parent_link.is_symlink())
                self.assertEqual(stat.S_IMODE(actual.stat().st_mode),mode_before)
                self.assertEqual(json.loads((actual/"summary.json").read_text()),minimal(stack))
                self.assertEqual(stat.S_IMODE((actual/"summary.json").stat().st_mode),0o644)
        print("Backup summary: four legitimate new/resolved-parent status paths preserved.")


if __name__=="__main__":
    unittest.main()
