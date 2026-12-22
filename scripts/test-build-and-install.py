#!/usr/bin/env python3
"""Black-box installer tests: stdlib only, no Xcode, keychain or app launches."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

INSTALLER = Path(__file__).resolve().parents[1] / "build-and-install.sh"

# One dispatcher installed under every mocked command name. Filesystem writes
# are guarded even if an installer regression accidentally uses /Applications.
MOCK = r'''
import json, os, pathlib, shutil, signal, subprocess, sys, time
p = pathlib.Path
root = p(os.environ["TEST_ROOT"]).resolve()
name, args = p(sys.argv[0]).name, sys.argv[1:]
mode = os.environ["TEST_MODE"]
dest = os.environ["ICE_INSTALL_APP_PATH"]
with p(os.environ.get("TEST_EVENTS", root / "events")).open("a") as f:
    f.write(json.dumps([name, args]) + "\n")
def safe(value):
    path = p(value)
    # No "..": mkdir -p creates each component before resolving the next one.
    assert ".." not in path.parts, value
    # Check the parent without following the last component (symlink fixtures).
    assert path.is_absolute() and path.parent.resolve().is_relative_to(root), value
    return path
def fail():
    sys.exit(23)
def interrupt():
    # Like a closed terminal (or Ctrl-C with TEST_SIGNAL=INT): bash runs its trap
    # once this command returns.
    os.kill(os.getppid(), getattr(signal, "SIG" + os.environ.get("TEST_SIGNAL", "TERM")))
def wait_at_gate():
    # Hold this installer inside its critical section until the test releases it.
    gate = root / "gate"
    gate.mkdir(exist_ok=True)
    (gate / "reached").write_text(str(os.getppid()))
    deadline = time.time() + 15
    while not (gate / "release").exists():
        if time.time() > deadline:
            fail()
        time.sleep(0.02)
if name == "security":
    if args[0] == "default-keychain":
        print('"' + str(root / "fake.keychain-db") + '"')
    elif args[0] == "find-identity":
        if mode not in ("missing", "import_fail", "export_fail"):
            print('  1) ' + 'A'*40 + ' "Ice Local Development"')
    elif args[0] == "import":
        assert args[args.index("-k") + 1] == str(root / "fake.keychain-db")
        fail()
    else:
        raise AssertionError(args)
elif name == "openssl":
    for flag in ("-keyout", "-out"):
        if flag in args:
            safe(args[args.index(flag) + 1]).write_text("fake secret")
    if mode == "missing" or (mode == "export_fail" and args[0] == "pkcs12"):
        fail()
elif name == "codesign":
    target = safe(args[-1])
    if "--verify" in args:
        if mode == "stage_verify_fail" and str(target) != dest:
            fail()
        if mode in ("verify_fail", "restore_move_fail", "restore_remove_fail", "interrupt_during_restore") and str(target) == dest:
            fail()
    else:
        if mode == "sign_fail" or (mode == "nested_sign_fail" and target.suffix == ".xpc"):
            fail()
        (target / "signed").write_text(args[args.index("--sign") + 1])
elif name == "ditto":
    assert args[:2] == ["--norsrc", "--noextattr"], args
    source, target = map(safe, args[-2:])
    if (mode == "stage_copy_fail" and str(target) != dest) or (mode == "copy_fail" and str(target) == dest):
        target.mkdir(parents=True, exist_ok=True)
        (target / "partial").write_text("incomplete")
        fail()
    if mode == "interrupt_during_copy" and str(target) == dest:
        target.mkdir(parents=True, exist_ok=True)
        (target / "partial").write_text("incomplete")
        interrupt()
        sys.exit(0)
    if mode == "block_during_copy" and str(target) == dest:
        target.mkdir(parents=True, exist_ok=True)
        (target / "partial").write_text("incomplete")
        wait_at_gate()
    shutil.copytree(source, target, symlinks=True, dirs_exist_ok=True)
elif name == "mv":
    source, target = map(safe, args)
    if mode == "backup_move_fail" and str(source) == dest:
        fail()
    if mode == "backup_partial_fail" and str(source) == dest:
        # Cross-filesystem mv copies first: a failed copy leaves a partial backup.
        target.mkdir(parents=True)
        (target / "partial").write_text("incomplete")
        fail()
    if mode == "interrupt_during_backup" and str(source) == dest:
        # The signal arrives while mv is still running; mv finishes afterwards.
        interrupt()
        time.sleep(0.5)
    if mode == "restore_move_fail" and str(target) == dest:
        fail()
    if mode == "interrupt_during_restore" and str(target) == dest:
        # A second signal while rollback's mv runs must not start recovery again.
        interrupt()
        time.sleep(0.5)
    # Match mv's existing-directory semantics (important for collision tests).
    shutil.move(str(source), str(target))
    if mode == "interrupt_after_backup" and str(source) == dest:
        interrupt()
elif name == "rm":
    for arg in args:
        if arg.startswith("-"):
            continue
        target = safe(arg)
        if mode == "restore_remove_fail" and str(target) == dest:
            fail()
        if mode == "prune_rm_fail" and target.parent.name == "Ice-backups.noindex":
            fail()
        if mode == "interrupt_during_prune" and target.parent.name == "Ice-backups.noindex":
            # Install verified, launch not yet reached; rm still finishes.
            interrupt()
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.exists():
            shutil.rmtree(target)
elif name == "date":
    print("20261029-120000")
elif name == "find":
    safe(args[0])
    if mode == "find_fail":
        fail()
    sys.exit(subprocess.call([os.environ["TEST_REAL_FIND"], *args]))
elif name in ("ln", "readlink"):
    safe(args[-1])
    sys.exit(subprocess.call([os.environ["TEST_REAL_" + name.upper()], *args]))
elif name == "mkdir":
    for arg in args:
        if not arg.startswith("-"):
            safe(arg)
    sys.exit(subprocess.call([os.environ["TEST_REAL_MKDIR"], *args]))
elif name == "mktemp":
    # Require an explicit template: without one, macOS ignores TMPDIR.
    templates = [arg for arg in args if not arg.startswith("-")]
    assert templates and "-t" not in args, args
    for template in templates:
        safe(template)
    created = subprocess.run([os.environ["TEST_REAL_MKTEMP"], *args],
                             check=True, text=True, stdout=subprocess.PIPE).stdout
    for line in created.splitlines():
        safe(line)
    sys.stdout.write(created)
elif name in ("open", "pkill", "sleep"):
    if name == "open":
        assert args == [dest]
        if mode == "interrupt_during_open":
            # Signal lands while open runs; open still succeeds.
            interrupt()
        if mode == "open_fail":
            fail()
    if name == "pkill" and mode == "interrupt_during_pkill":
        # Signal lands while pkill runs; pkill still succeeds.
        interrupt()
    if name == "pkill" and mode in ("not_running", "interrupt_during_sleep_not_running"):
        sys.exit(1)
    if name == "sleep" and mode.startswith("interrupt_during_sleep"):
        # Ice already stopped, nothing moved yet.
        interrupt()
    if name == "sleep" and mode == "block_after_preflight":
        # The backup name is chosen but the old app not yet moved: the race window.
        wait_at_gate()
else:
    raise AssertionError(name)
'''


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ice installer tests ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "source" / "Ice.app"
        self.dest = self.root / "Applications" / "Ice.app"
        self.backups = self.root / "home" / "Library" / "Application Support" / "Ice-backups.noindex"
        self.backup = self.backups / "Ice-20261029-120000.app"
        self.lock = self.dest.parent / ".Ice.app.install-lock"
        self.gate = self.root / "gate"
        self.bin = self.root / "bin"
        self.tmp = self.root / "tmp"
        for directory in (self.bin, self.tmp, self.dest.parent, self.backups.parent):
            directory.mkdir(parents=True)
        for app, version in ((self.source, "new"), (self.dest, "old")):
            (app / "Contents").mkdir(parents=True)
            (app / "Contents" / "version").write_text(version)
        (self.source / "Contents" / "Helper.xpc").mkdir()
        (self.source / "Contents" / "Framework.framework").mkdir()
        # A closed PATH prevents fallback to real security/openssl/open/pkill.
        for command in ("bash", "sed", "awk", "tail"):
            executable = shutil.which(command)
            self.assertIsNotNone(executable, command)
            (self.bin / command).symlink_to(executable)
        # env, not the interpreter path: the kernel splits a shebang at spaces.
        (self.bin / "python3").symlink_to(sys.executable)
        for command in ("security", "openssl", "codesign", "ditto", "mv", "rm", "date", "open", "pkill", "sleep", "find", "mkdir", "mktemp", "ln", "readlink"):
            script = self.bin / command
            script.write_text("#!/usr/bin/env python3\n" + MOCK)
            script.chmod(0o755)
        self.env = {
            "PATH": str(self.bin), "HOME": str(self.root / "home"),
            "TEST_REAL_FIND": shutil.which("find"),
            "TEST_REAL_MKDIR": shutil.which("mkdir"),
            "TEST_REAL_MKTEMP": shutil.which("mktemp"),
            "TEST_REAL_LN": shutil.which("ln"),
            "TEST_REAL_READLINK": shutil.which("readlink"),
            "TMPDIR": str(self.tmp), "TEST_ROOT": str(self.root),
            "ICE_INSTALL_SOURCE": str(self.source),
            "ICE_INSTALL_APP_PATH": str(self.dest),
            # Exercise the production backup layout without targeting /Applications.
            "ICE_BACKUP_DIR": str(self.backups),
            "ICE_INSTALL_NO_STOP": "1", "ICE_INSTALL_NO_LAUNCH": "1",
        }

    def run_install(self, mode="success", *, stop=False, launch=False):
        self.env.update(TEST_MODE=mode, TEST_EVENTS=str(self.root / "events"), ICE_INSTALL_NO_STOP="0" if stop else "1",
                        ICE_INSTALL_NO_LAUNCH="0" if launch else "1")
        self.result = subprocess.run([str(self.bin / "bash"), str(INSTALLER)],
                                     env=self.env, cwd=self.root, text=True,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     timeout=20)
        self.events = [json.loads(line) for line in (self.root / "events").read_text().splitlines()]
        return self.result

    def assert_clean(self):
        self.assertEqual(list(self.tmp.iterdir()), [], self.result.stdout)
        self.assertEqual((self.source / "Contents/version").read_text(), "new")
        self.assertFalse((self.source / "signed").exists())
        # Every exit path, including signals, releases the install lock.
        self.assertFalse(self.lock.is_symlink() or self.lock.exists(), self.result.stdout)

    def assert_old(self):
        self.assertEqual((self.dest / "Contents/version").read_text(), "old", self.result.stdout)
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), ["Contents"])

    def assert_failed_before_stop(self, mode):
        self.assertNotEqual(self.run_install(mode, stop=True, launch=True).returncode, 0)
        self.assert_old()
        self.assertFalse(self.backups.exists())
        self.assertFalse(any(name in ("pkill", "open", "mv") for name, _ in self.events))
        self.assert_clean()

    def test_missing_identity(self):
        self.assert_failed_before_stop("missing")
        self.assertFalse(any(name == "codesign" for name, _ in self.events))

    def test_import_failure_cleans_key_material(self):
        self.assert_failed_before_stop("import_fail")
        self.assertTrue(any(name == "security" and args[0] == "import" for name, args in self.events))

    def test_export_failure_cleans_key_material(self):
        self.assert_failed_before_stop("export_fail")

    def test_sign_failure(self):
        self.assert_failed_before_stop("sign_fail")

    def test_nested_sign_failure(self):
        self.assert_failed_before_stop("nested_sign_fail")

    def test_stage_verification_failure(self):
        self.assert_failed_before_stop("stage_verify_fail")

    def test_stage_copy_failure(self):
        self.assert_failed_before_stop("stage_copy_fail")

    def test_bundle_enumeration_failure(self):
        self.assert_failed_before_stop("find_fail")

    def test_copy_failure_restores_and_relaunches(self):
        self.assertEqual(self.run_install("copy_fail", stop=True, launch=True).returncode, 23)
        self.assert_old()
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.events[-1][0], "rm")  # staging cleanup after restore
        self.assertEqual([args for name, args in self.events if name == "open"], [[str(self.dest)]])
        self.assert_clean()

    def test_destination_verification_failure(self):
        self.assertEqual(self.run_install("verify_fail").returncode, 23)
        self.assert_old()
        self.assertFalse(self.backup.exists())
        self.assertFalse(any(name == "open" for name, _ in self.events))
        self.assert_clean()

    def assert_installed_beside_collision(self, name="Ice-20261029-120000-2.app"):
        self.assertEqual(self.result.returncode, 0, self.result.stdout)
        self.assertEqual((self.dest / "Contents/version").read_text(), "new")
        self.assertEqual((self.backups / name / "Contents/version").read_text(), "old")
        self.assert_clean()

    def test_collision_directory(self):
        self.backup.mkdir(parents=True)
        (self.backup / "sentinel").write_text("keep")
        self.run_install(stop=True, launch=True)
        self.assertEqual(sorted(p.name for p in self.backup.iterdir()), ["sentinel"])
        self.assertEqual((self.backup / "sentinel").read_text(), "keep")
        self.assert_installed_beside_collision()

    def test_collision_dangling_symlink(self):
        self.backups.mkdir()
        self.backup.symlink_to(self.root / "missing")
        self.run_install(stop=True, launch=True)
        self.assertTrue(self.backup.is_symlink())
        self.assert_installed_beside_collision()

    def test_collision_regular_file(self):
        self.backups.mkdir()
        self.backup.write_text("keep")
        self.run_install(stop=True)
        self.assertEqual(self.backup.read_text(), "keep")
        self.assert_installed_beside_collision()

    def test_collision_skips_every_taken_suffix(self):
        self.backups.mkdir()
        self.backup.write_text("keep")
        (self.backups / "Ice-20261029-120000-2.app").write_text("keep")
        self.run_install(stop=True)
        self.assert_installed_beside_collision("Ice-20261029-120000-3.app")

    def test_no_free_backup_name_aborts_before_stop(self):
        self.backups.mkdir()
        self.backup.write_text("keep")
        for n in range(2, 100):
            (self.backups / f"Ice-20261029-120000-{n}.app").write_text("keep")
        self.assertNotEqual(self.run_install(stop=True, launch=True).returncode, 0)
        self.assert_old()
        self.assertFalse(any(name in ("pkill", "open", "mv") for name, _ in self.events))
        self.assert_clean()

    def make_backups(self, *names):
        self.backups.mkdir(exist_ok=True)
        for name in names:
            (self.backups / name / "Contents").mkdir(parents=True)

    def backup_names(self):
        return sorted(p.name for p in self.backups.iterdir())

    def test_prune_keeps_newest_five(self):
        # The -2 backup is newer than the plain one from the same second.
        self.make_backups("Ice-20261027-090000.app", "Ice-20261028-100000.app", "Ice-20261028-100000-2.app",
                          "Ice-20261028-110000.app", "Ice-20261028-120000.app", "Ice-20261028-130000.app")
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual(self.backup_names(), ["Ice-20261028-100000-2.app", "Ice-20261028-110000.app",
                                               "Ice-20261028-120000.app", "Ice-20261028-130000.app",
                                               "Ice-20261029-120000.app"])
        self.assertEqual((self.backup / "Contents/version").read_text(), "old")
        removed = [args[-1] for name, args in self.events if name == "rm" and "Ice-backups.noindex" in args[-1]]
        self.assertEqual(sorted(Path(x).name for x in removed), ["Ice-20261027-090000.app", "Ice-20261028-100000.app"])
        self.assert_clean()

    def test_prune_leaves_five_or_fewer_alone(self):
        self.make_backups(*(f"Ice-20261028-10000{n}.app" for n in range(4)))
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual(len(self.backup_names()), 5)
        self.assertFalse(any(name == "rm" and "Ice-backups.noindex" in args[-1] for name, args in self.events))

    def test_prune_ignores_foreign_entries(self):
        self.make_backups(*(f"Ice-20261028-10000{n}.app" for n in range(6)), "Ice-old.app", "Ice-20261028-100000-100.app")
        (self.backups / "Ice-20261001-000000.app").write_text("a file, not a backup")
        (self.backups / "Ice-20261002-000000.app").symlink_to(self.root / "missing")
        (self.backups / "notes.txt").write_text("keep")
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual(self.backup_names(), ["Ice-20261001-000000.app", "Ice-20261002-000000.app",
                                               "Ice-20261028-100000-100.app", "Ice-20261028-100002.app",
                                               "Ice-20261028-100003.app", "Ice-20261028-100004.app",
                                               "Ice-20261028-100005.app", "Ice-20261029-120000.app",
                                               "Ice-old.app", "notes.txt"])

    def test_prune_honors_keep_setting(self):
        self.make_backups("Ice-20261028-100000.app", "Ice-20261028-110000.app")
        self.env["ICE_KEEP_BACKUPS"] = "2"
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual(self.backup_names(), ["Ice-20261028-110000.app", "Ice-20261029-120000.app"])

    def test_prune_invalid_keep_setting_removes_nothing(self):
        self.make_backups(*(f"Ice-20261028-10000{n}.app" for n in range(6)))
        self.env["ICE_KEEP_BACKUPS"] = "0"
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual(len(self.backup_names()), 7)
        self.assertIn("ICE_KEEP_BACKUPS must be a positive number", self.result.stdout)

    def test_prune_failure_only_warns(self):
        self.make_backups(*(f"Ice-20261028-10000{n}.app" for n in range(6)))
        self.assertEqual(self.run_install("prune_rm_fail").returncode, 0, self.result.stdout)
        self.assertEqual((self.dest / "Contents/version").read_text(), "new")
        self.assertIn("WARN: Could not remove old backup", self.result.stdout)
        self.assertEqual(len(self.backup_names()), 7)
        self.assert_clean()

    def test_failed_install_does_not_prune(self):
        self.make_backups(*(f"Ice-20261028-10000{n}.app" for n in range(6)))
        self.assertEqual(self.run_install("copy_fail").returncode, 23)
        self.assert_old()
        self.assertEqual(len(self.backup_names()), 6)

    def test_failed_first_install_removes_partial_app(self):
        shutil.rmtree(self.dest)
        self.assertEqual(self.run_install("copy_fail").returncode, 23)
        self.assertFalse(self.dest.exists(), self.result.stdout)
        self.assert_clean()

    def test_failed_first_verification_removes_app(self):
        shutil.rmtree(self.dest)
        self.assertEqual(self.run_install("verify_fail").returncode, 23)
        self.assertFalse(self.dest.exists(), self.result.stdout)
        self.assert_clean()

    def test_rollback_does_not_launch_when_app_was_not_running(self):
        # Stop skipped: rollback must not start an app it did not stop.
        self.assertEqual(self.run_install("verify_fail", launch=True).returncode, 23)
        self.assert_old()
        self.assertFalse(any(name == "open" for name, _ in self.events))
        self.assert_clean()

    def opens(self):
        return [args for name, args in self.events if name == "open"]

    def test_backup_move_failure_leaves_app(self):
        # Ice was stopped, the original stayed in place: start it again, once.
        self.assertEqual(self.run_install("backup_move_fail", stop=True, launch=True).returncode, 23)
        self.assert_old()
        self.assertEqual(self.opens(), [[str(self.dest)]])
        self.assert_clean()

    def test_backup_move_failure_respects_no_launch(self):
        self.assertEqual(self.run_install("backup_move_fail", stop=True).returncode, 23)
        self.assert_old()
        self.assertEqual(self.opens(), [])
        self.assert_clean()

    def test_backup_move_failure_does_not_launch_app_it_did_not_stop(self):
        self.assertEqual(self.run_install("backup_move_fail", launch=True).returncode, 23)
        self.assert_old()
        self.assertEqual(self.opens(), [])
        self.assert_clean()

    def test_backup_dir_failure_leaves_app_running(self):
        self.backups.write_text("not a directory")  # mkdir -p fails
        self.assertNotEqual(self.run_install(stop=True, launch=True).returncode, 0)
        self.assert_old()
        # The folder is prepared before stopping Ice, so Ice was never stopped.
        self.assertFalse(any(name in ("pkill", "open", "mv") for name, _ in self.events))
        self.assertIn("Could not create the backup folder", self.result.stdout)
        self.assert_clean()

    def test_restore_move_failure_keeps_backup_and_cleans_staging(self):
        self.assertEqual(self.run_install("restore_move_fail").returncode, 23)
        self.assertEqual((self.backup / "Contents/version").read_text(), "old")
        self.assertIn(str(self.backup), self.result.stdout)
        self.assert_clean()

    def test_restore_remove_failure_never_nests_backup(self):
        self.assertEqual(self.run_install("restore_remove_fail").returncode, 23)
        self.assertEqual((self.backup / "Contents/version").read_text(), "old")
        self.assertFalse((self.dest / self.backup.name).exists())
        self.assertIn(str(self.backup), self.result.stdout)
        self.assert_clean()

    def test_failed_first_install_remove_failure_reports_app(self):
        shutil.rmtree(self.dest)
        self.assertEqual(self.run_install("restore_remove_fail").returncode, 23)
        self.assertIn("Could not remove the incomplete app at " + str(self.dest), self.result.stdout)
        self.assertNotIn("previous app remains", self.result.stdout)
        self.assert_clean()

    def test_interrupt_after_backup_restores_app(self):
        # SIGTERM lands between moving the old app away and copying the new one.
        self.assertEqual(self.run_install("interrupt_after_backup", stop=True, launch=True).returncode, -signal.SIGTERM)
        self.assert_old()
        self.assertFalse(self.backup.exists())
        self.assertEqual([args for name, args in self.events if name == "open"], [[str(self.dest)]])
        self.assertFalse(any(name == "ditto" and args[-1] == str(self.dest) for name, args in self.events))
        self.assert_clean()

    def test_interrupt_during_backup_move_restores_app(self):
        # Recovery must wait for the running mv, not race it.
        self.assertEqual(self.run_install("interrupt_during_backup", stop=True, launch=True).returncode, -signal.SIGTERM)
        self.assert_old()
        self.assertFalse(self.backup.exists())
        self.assertEqual([args for name, args in self.events if name == "open"], [[str(self.dest)]])
        self.assert_clean()

    def test_partial_backup_keeps_original(self):
        self.assertEqual(self.run_install("backup_partial_fail", stop=True, launch=True).returncode, 23)
        self.assert_old()
        self.assertTrue((self.backup / "partial").exists())
        self.assertEqual(self.opens(), [[str(self.dest)]])
        self.assert_clean()

    def assert_interrupted_before_move(self, sig, opens):
        self.assertEqual(self.result.returncode, -sig, self.result.stdout)
        self.assert_old()
        self.assertFalse(any(name in ("mv", "rm") and str(self.dest) in args for name, args in self.events))
        self.assertFalse(any(name == "ditto" and args[-1] == str(self.dest) for name, args in self.events))
        self.assertEqual(self.opens(), opens)
        self.assertEqual(list(self.backups.iterdir()), [])
        self.assert_clean()

    def test_sigterm_during_pause_after_stop_relaunches_original(self):
        self.run_install("interrupt_during_sleep", stop=True, launch=True)
        self.assert_interrupted_before_move(signal.SIGTERM, [[str(self.dest)]])

    def test_ctrl_c_during_pause_after_stop_relaunches_original(self):
        self.env["TEST_SIGNAL"] = "INT"
        self.run_install("interrupt_during_sleep", stop=True, launch=True)
        self.assert_interrupted_before_move(signal.SIGINT, [[str(self.dest)]])

    def test_signal_during_pause_respects_no_launch(self):
        self.run_install("interrupt_during_sleep", stop=True)
        self.assert_interrupted_before_move(signal.SIGTERM, [])

    def test_signal_during_pause_does_not_launch_app_it_did_not_stop(self):
        self.run_install("interrupt_during_sleep_not_running", stop=True, launch=True)
        self.assert_interrupted_before_move(signal.SIGTERM, [])

    def test_signal_during_pkill_still_relaunches_stopped_original(self):
        # The signal is held until ICE_STOPPED records pkill's success.
        self.run_install("interrupt_during_pkill", stop=True, launch=True)
        self.assert_interrupted_before_move(signal.SIGTERM, [[str(self.dest)]])
        self.assertFalse(any(name == "sleep" for name, _ in self.events))

    def test_signal_during_pause_on_first_install_launches_nothing(self):
        shutil.rmtree(self.dest)
        self.assertEqual(self.run_install("interrupt_during_sleep", stop=True, launch=True).returncode, -signal.SIGTERM)
        self.assertFalse(self.dest.exists())
        self.assertEqual(self.opens(), [])
        self.assert_clean()

    def test_interrupt_during_restore_keeps_restored_app(self):
        self.assertEqual(self.run_install("interrupt_during_restore").returncode, -signal.SIGTERM)
        self.assert_old()
        self.assertFalse(self.backup.exists())
        self.assert_clean()

    def test_interrupt_during_copy_restores_app(self):
        self.assertEqual(self.run_install("interrupt_during_copy").returncode, -signal.SIGTERM)
        self.assert_old()
        self.assertFalse(self.backup.exists())
        self.assert_clean()

    def test_success_keeps_backup_and_verifies_before_launch(self):
        self.assertEqual(self.run_install(stop=True, launch=True).returncode, 0, self.result.stdout)
        self.assertEqual((self.dest / "Contents/version").read_text(), "new")
        self.assertEqual((self.backup / "Contents/version").read_text(), "old")
        commands = [name for name, _ in self.events]
        self.assertLess(commands.index("codesign"), commands.index("pkill"))
        self.assertLess(max(i for i, n in enumerate(commands) if n == "codesign"), commands.index("open"))
        signed = [args[-1] for name, args in self.events if name == "codesign" and "--sign" in args]
        self.assertEqual(Path(signed[-1]).name, "Ice.app")
        self.assertEqual({Path(x).suffix for x in signed[:-1]}, {".xpc", ".framework"})
        self.assert_clean()

    def assert_new_installed(self):
        self.assertEqual((self.dest / "Contents/version").read_text(), "new", self.result.stdout)
        self.assertEqual((self.backup / "Contents/version").read_text(), "old")

    def test_success_launches_once(self):
        self.assertEqual(self.run_install(stop=True, launch=True).returncode, 0, self.result.stdout)
        self.assertEqual(self.opens(), [[str(self.dest)]])

    def test_signal_during_prune_launches_new_app_once(self):
        # Install verified, Ice stopped, interrupted before the launch step.
        self.make_backups(*(f"Ice-20261028-10000{n}.app" for n in range(6)))
        self.assertEqual(self.run_install("interrupt_during_prune", stop=True, launch=True).returncode,
                         -signal.SIGTERM, self.result.stdout)
        self.assert_new_installed()
        self.assertEqual(self.opens(), [[str(self.dest)]])
        self.assertNotIn("restoring", self.result.stdout)
        self.assert_clean()

    def test_ctrl_c_during_prune_launches_new_app_once(self):
        self.env["TEST_SIGNAL"] = "INT"
        self.make_backups(*(f"Ice-20261028-10000{n}.app" for n in range(6)))
        self.assertEqual(self.run_install("interrupt_during_prune", stop=True, launch=True).returncode,
                         -signal.SIGINT, self.result.stdout)
        self.assert_new_installed()
        self.assertEqual(self.opens(), [[str(self.dest)]])
        self.assert_clean()

    def test_signal_during_prune_respects_no_launch(self):
        self.make_backups(*(f"Ice-20261028-10000{n}.app" for n in range(6)))
        self.assertEqual(self.run_install("interrupt_during_prune", stop=True).returncode, -signal.SIGTERM)
        self.assert_new_installed()
        self.assertEqual(self.opens(), [])
        self.assert_clean()

    def test_signal_during_prune_does_not_launch_app_it_did_not_stop(self):
        self.make_backups(*(f"Ice-20261028-10000{n}.app" for n in range(6)))
        self.assertEqual(self.run_install("interrupt_during_prune", launch=True).returncode, -signal.SIGTERM)
        self.assert_new_installed()
        self.assertEqual(self.opens(), [])
        self.assert_clean()

    def test_signal_during_open_does_not_open_twice(self):
        self.assertEqual(self.run_install("interrupt_during_open", stop=True, launch=True).returncode,
                         -signal.SIGTERM, self.result.stdout)
        self.assert_new_installed()
        self.assertEqual(self.opens(), [[str(self.dest)]])
        self.assert_clean()

    def test_open_failure_keeps_status_and_install(self):
        self.assertEqual(self.run_install("open_fail", stop=True, launch=True).returncode, 23, self.result.stdout)
        self.assert_new_installed()
        self.assertEqual(self.opens(), [[str(self.dest)]])
        self.assert_clean()

    # Concurrency: a second installer runs while the first is held at a gate.
    def start_install(self, mode, label, *, stop=False):
        env = dict(self.env, TEST_MODE=mode, TEST_EVENTS=str(self.root / f"events-{label}"),
                   ICE_INSTALL_NO_STOP="0" if stop else "1")
        process = subprocess.Popen([str(self.bin / "bash"), str(INSTALLER)], env=env, cwd=self.root,
                                   text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(self.stop_process, process)
        return process

    def stop_process(self, process):
        self.release_gate()
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=20)

    def wait_for_gate(self, process):
        deadline = time.monotonic() + 15
        while not (self.gate / "reached").exists():
            if process.poll() is not None:
                self.fail("first installer exited early:\n" + process.communicate()[0])
            self.assertLess(time.monotonic(), deadline, "first installer never reached the gate")
            time.sleep(0.02)

    def release_gate(self):
        self.gate.mkdir(exist_ok=True)
        (self.gate / "release").touch()

    def lock_owner_pid(self):
        return int(os.readlink(self.lock).split("-")[0])

    def assert_refused_untouched(self, status=75):
        self.assertEqual(self.result.returncode, status, self.result.stdout)
        self.assertIn("nothing was changed", self.result.stdout)
        # The refused installer only read the keychain path and tried the lock.
        self.assertLessEqual({name for name, _ in self.events}, {"security", "ln", "readlink"}, self.events)

    def finish_first(self, first):
        self.release_gate()
        output = first.communicate(timeout=20)[0]
        self.assertEqual(first.returncode, 0, output)
        self.assertEqual((self.dest / "Contents/version").read_text(), "new")
        self.assertEqual((self.backup / "Contents/version").read_text(), "old")
        self.assertEqual(list(self.backups.iterdir()), [self.backup])
        self.assert_clean()

    def test_second_installer_refused_in_backup_name_window(self):
        # The first installer picked the backup name but has not moved the app yet.
        # Without a lock the second picks the same name (the clock is mocked to
        # one second) and both move or replace the same app.
        first = self.start_install("block_after_preflight", "first", stop=True)
        self.wait_for_gate(first)
        self.run_install()
        self.assert_refused_untouched()
        self.assertIn(f"(PID {first.pid})", self.result.stdout)
        self.assertIn("Wait for it to finish", self.result.stdout)
        self.assert_old()
        # The first installer prepared the (still empty) backup folder before stopping Ice.
        self.assertEqual(list(self.backups.iterdir()), [])
        self.assertEqual(self.lock_owner_pid(), first.pid)
        self.finish_first(first)

    def test_second_installer_refused_during_copy(self):
        first = self.start_install("block_during_copy", "first")
        self.wait_for_gate(first)
        self.run_install()
        self.assert_refused_untouched()
        # Neither the half-copied destination nor the backup were touched.
        self.assertEqual(sorted(x.name for x in self.dest.iterdir()), ["partial"])
        self.assertEqual((self.backup / "Contents/version").read_text(), "old")
        self.assertEqual(list(self.backups.iterdir()), [self.backup])
        self.assertEqual(self.lock_owner_pid(), first.pid)
        self.finish_first(first)

    def test_lock_released_after_failure_allows_next_install(self):
        self.assertEqual(self.run_install("copy_fail").returncode, 23)
        self.assert_old()
        self.assert_clean()
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual((self.dest / "Contents/version").read_text(), "new")
        self.assert_clean()

    def test_sigkill_leaves_stale_lock_that_is_reported_not_broken(self):
        # SIGKILL runs no trap: the lock stays, and later installers refuse until
        # someone removes it; they never guess that the owner is gone.
        first = self.start_install("block_after_preflight", "first", stop=True)
        self.wait_for_gate(first)
        first.kill()
        first.communicate(timeout=20)
        self.release_gate()
        self.run_install()
        self.assert_refused_untouched()
        self.assertIn(f"PID {first.pid} is not running", self.result.stdout)
        self.assertEqual(self.lock_owner_pid(), first.pid)
        self.assert_old()
        self.assertEqual(list(self.backups.iterdir()), [])  # prepared, but no backup made
        # The killed installer's staging copy is left behind as well.
        leftovers = list(self.tmp.iterdir())
        self.assertEqual(len(leftovers), 1)
        self.remove_lock_as_printed()
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual(list(self.tmp.iterdir()), leftovers)
        self.assertFalse(self.lock.is_symlink())

    def remove_lock_as_printed(self):
        # Run the printed recovery command with the real rm, as a user would paste it.
        command = self.result.stdout.split("remove the lock: ", 1)[1].splitlines()[0]
        subprocess.run([os.path.realpath(self.bin / "bash"), "-c", command], check=True)
        self.assertFalse(self.lock.is_symlink() or self.lock.exists(), command)

    def test_stale_lock_command_quotes_path(self):
        # An apostrophe in the folder must not break the printed rm command.
        folder = self.root / "Mario's Apps"
        self.dest.parent.rename(folder)
        self.dest, self.lock = folder / "Ice.app", folder / ".Ice.app.install-lock"
        self.env["ICE_INSTALL_APP_PATH"] = str(self.dest)
        dead = subprocess.Popen([sys.executable, "-c", ""])
        dead.wait()
        os.symlink(f"{dead.pid}-1", self.lock)
        self.run_install()
        self.assert_refused_untouched()
        self.assertIn(f"PID {dead.pid} is not running", self.result.stdout)
        self.remove_lock_as_printed()
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual((self.dest / "Contents/version").read_text(), "new")
        self.assert_clean()

    def test_first_install_creates_missing_destination_folder(self):
        # e.g. ICE_INSTALL_APP_PATH=~/Applications/Ice.app on a fresh account.
        shutil.rmtree(self.dest.parent)
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual((self.dest / "Contents/version").read_text(), "new")
        self.assertFalse(self.backups.exists())
        self.assert_clean()

    def test_lock_owned_by_live_process_is_respected(self):
        # A matching PID with another token is still someone else's lock.
        os.symlink(f"{os.getpid()}-1", self.lock)
        self.run_install()
        self.assert_refused_untouched()
        self.assertIn("Wait for it to finish", self.result.stdout)
        self.assertEqual(os.readlink(self.lock), f"{os.getpid()}-1")
        self.assert_old()
        self.assertFalse(self.backups.exists())

    def test_occupied_lock_path_is_not_used(self):
        # ln would create its link inside a directory; refuse instead.
        self.lock.mkdir()
        self.run_install()
        self.assert_refused_untouched(status=1)
        self.assertIn("occupied", self.result.stdout)
        self.assertEqual(list(self.lock.iterdir()), [])
        self.assert_old()

    def test_harness_rejects_parent_traversal(self):
        escaped = self.root.parent / (self.root.name + "-escaped")
        self.addCleanup(shutil.rmtree, escaped, ignore_errors=True)
        sneaky = f"{self.root}/../{escaped.name}/../{self.root.name}/backup"
        self.env["TEST_MODE"] = "success"
        result = subprocess.run([str(self.bin / "mkdir"), "-p", sneaky], env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(escaped.exists())

    def test_explicit_adhoc(self):
        self.env["ICE_ADHOC_SIGNING"] = "1"
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual((self.dest / "signed").read_text(), "-")
        self.assertFalse(any(name == "openssl" for name, _ in self.events))
        self.assert_clean()

    def test_scratch_install_cannot_prune_production_backups(self):
        del self.env["ICE_BACKUP_DIR"]
        self.make_backups(*(f"Ice-20261028-10000{n}.app" for n in range(5)))
        original = sorted(self.backups.iterdir())
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertEqual(sorted(self.backups.iterdir()), original)
        scratch_backup = self.dest.parent / "Ice-backups.noindex" / self.backup.name
        self.assertEqual((scratch_backup / "Contents/version").read_text(), "old")
        self.assert_clean()

    def test_backups_stay_outside_applications_and_honor_override(self):
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertFalse((self.dest.parent / "Ice-backups.noindex").exists())
        self.assertTrue(self.backup.is_dir())
        custom_backups = self.root / "custom backups"
        self.env["ICE_BACKUP_DIR"] = str(custom_backups)
        self.assertEqual(self.run_install().returncode, 0, self.result.stdout)
        self.assertTrue((custom_backups / "Ice-20261029-120000.app").is_dir())
        self.assert_clean()


if __name__ == "__main__":
    unittest.main(verbosity=2)
