from scripts import install_local_worker as installer
import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import plistlib
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


LABEL = 'io.github.garlicvread.mensa-refresh'
KNOWN_WRAPPER = b'#!/bin/sh\n# Mensa Refresh (scripts.install_local_worker)\nexec "$@"\n'


class InstallLocalWorkerTests(unittest.TestCase):
    def setUp(self):
        self.installer = installer
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.home = Path(self.folder.name).resolve()
        self.base = self.home / 'Library/Application Support/Mensa'
        self.wrapper = self.base / 'Mensa Refresh'
        self.worker = self.base / 'checkout/scripts/local_refresh.py'
        self.worker.parent.mkdir(parents=True)
        self.worker.write_text('# worker fixture\n', encoding='utf-8')
        self.plist_path = self.home / 'Library/LaunchAgents' / f'{LABEL}.plist'
        home_patch = patch.object(Path, 'home', return_value=self.home)
        home_patch.start()
        self.addCleanup(home_patch.stop)


    def test_interpreter_symlink_is_preserved_for_virtual_environments(self):
        python = self.home / 'venv/bin/python3'
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        result = self.installer.generate_plist(self.base, python)
        self.assertEqual(result['ProgramArguments'][:2], [str(self.wrapper), str(python)])
        self.assertEqual(result['EnvironmentVariables']['PATH'].split(':')[0], str(python.parent))
        self.assertFalse(self.wrapper.exists())

    def test_installed_wrapper_executes_worker_with_original_arguments_and_environment(self):
        self.worker.with_name('__init__.py').touch()
        self.worker.write_text(
            'import json, os, sys\n'
            'print(json.dumps([os.getpid(), sys.argv[1:], os.environ["PATH"]]))\n'
            'sys.exit(23)\n', encoding='utf-8')
        self.installer.install(self.base, load=False)
        data = plistlib.loads(self.plist_path.read_bytes())
        self.assertEqual(data['ProgramArguments'][0], str(self.wrapper))
        self.assertEqual(self.wrapper.stat().st_mode & 0o777, 0o700)
        with subprocess.Popen(data['ProgramArguments'], cwd=data['WorkingDirectory'],
                              env=data['EnvironmentVariables'], stdout=subprocess.PIPE,
                              text=True) as process:
            stdout, _ = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 23)
        self.assertEqual(json.loads(stdout), [
            process.pid, ['--base', str(self.base)], data['EnvironmentVariables']['PATH']])

    def test_write_only_installs_wrapper_before_replacing_plist_without_launchctl(self):
        self.plist_path.parent.mkdir(parents=True)
        self.plist_path.write_bytes(b'old plist')
        replace = os.replace

        def checked_replace(source, destination):
            self.assertEqual(self.plist_path.read_bytes(), b'old plist')
            self.assertEqual(Path(source).parent, Path(destination).parent)
            if Path(destination) == self.plist_path:
                self.assertEqual(self.wrapper.read_bytes(), KNOWN_WRAPPER)
                self.assertEqual(self.wrapper.stat().st_mode & 0o777, 0o700)
                self.assertEqual(plistlib.loads(Path(source).read_bytes())['Label'], LABEL)
            replace(source, destination)

        with patch.object(self.installer.os, 'replace', side_effect=checked_replace), \
                patch.object(self.installer.subprocess, 'run') as run:
            result = self.installer.install(self.base, load=False)
        run.assert_not_called()
        self.assertEqual(result, self.plist_path)
        self.assertTrue((self.base / 'logs').is_dir())
        data = plistlib.loads(self.plist_path.read_bytes())
        self.assertEqual(data['Label'], LABEL)
        self.assertEqual(data['ProgramArguments'], [
            str(self.wrapper), str(Path(sys.executable).absolute()), '-m', 'scripts.local_refresh',
            '--base', str(self.base)])
        self.assertEqual(data['WorkingDirectory'], str(self.base / 'checkout'))
        self.assertTrue(data['RunAtLoad'])
        self.assertEqual(data['StartInterval'], 900)
        self.assertNotIn('KeepAlive', data)
        self.assertEqual(list(self.plist_path.parent.iterdir()), [self.plist_path])

    def test_installed_worker_can_collect_from_existing_nonprivate_base(self):
        """설치기는 기존 기록을 보존하며 작업자가 요구하는 비공개 폴더 권한을 준비해야 합니다."""
        from mensa.jobs import JobRunner

        self.base.chmod(0o755)
        queue = self.base / 'queue.json'
        previous = b'{"schema_version":1,"completed_period":"2026-09-28","pending":null}'
        queue.write_bytes(previous)
        menu = self.base / 'checkout/menu.json'
        menu.write_bytes(b'existing menu')

        with patch.object(self.installer.subprocess, 'run') as launchctl:
            self.installer.install(self.base, load=False)
        launchctl.assert_not_called()
        self.assertEqual(queue.read_bytes(), previous)
        self.assertEqual(menu.read_bytes(), b'existing menu')
        self.assertEqual(self.base.stat().st_mode & 0o777, 0o700)

        collected = []
        runner = JobRunner(self.base, resources=lambda: (True, 'ready'),
                           work=lambda state: collected.append(state['pending']['period']))
        result = runner.run(datetime(2026, 10, 1, 17, tzinfo=timezone.utc))
        self.assertEqual(result, {'status': 'completed', 'period': '2026-10-01T19:00'})
        self.assertEqual(collected, ['2026-10-01T19:00'])
        self.assertEqual(json.loads(queue.read_text())['completed_period'], '2026-10-01T19:00')

    def test_missing_dedicated_checkout_has_no_installation_side_effects(self):
        self.worker.unlink()
        with patch.object(self.installer.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'checkout'):
                self.installer.install(self.base)
        run.assert_not_called()
        self.assertFalse(self.plist_path.parent.exists())
        self.assertFalse((self.base / 'logs').exists())
        self.assertFalse(self.wrapper.exists())

    def test_foreign_or_linked_wrapper_stops_install_before_any_writes(self):
        target = self.home / 'other'
        target.write_bytes(KNOWN_WRAPPER)
        target.chmod(0o644)
        for kind in ('modified', 'symlink', 'dangling', 'hardlink', 'directory'):
            with self.subTest(kind=kind):
                base = self.home / kind
                worker = base / 'checkout/scripts/local_refresh.py'
                worker.parent.mkdir(parents=True)
                worker.touch()
                base.chmod(0o755)
                wrapper = base / 'Mensa Refresh'
                if kind == 'modified':
                    wrapper.write_bytes(KNOWN_WRAPPER + b'# local edit\n')
                elif kind == 'symlink':
                    wrapper.symlink_to(target)
                elif kind == 'dangling':
                    wrapper.symlink_to(self.home / 'absent')
                elif kind == 'hardlink':
                    wrapper.hardlink_to(target)
                else:
                    wrapper.mkdir()
                original = wrapper.lstat()
                with patch.object(self.installer.subprocess, 'run') as run, \
                        patch.object(Path, 'home', return_value=base):
                    with self.assertRaisesRegex((ValueError, OSError), 'Mensa Refresh'):
                        self.installer.install(base)
                run.assert_not_called()
                self.assertEqual(wrapper.lstat().st_ino, original.st_ino)
                self.assertEqual(wrapper.lstat().st_mode, original.st_mode)
                self.assertEqual(target.stat().st_mode & 0o777, 0o644)
                self.assertEqual(base.stat().st_mode & 0o777, 0o755)
                self.assertEqual(set(base.iterdir()), {wrapper, base / 'checkout'})

    def test_concurrent_wrapper_creation_retains_old_files_and_skips_launchctl(self):
        self.plist_path.parent.mkdir(parents=True)
        self.plist_path.write_bytes(b'old plist')
        link = os.link

        def concurrent_creation(source, destination, **kwargs):
            self.wrapper.write_bytes(b'local wrapper')
            link(source, destination, **kwargs)

        with patch.object(self.installer.os, 'link', side_effect=concurrent_creation), \
                patch.object(self.installer.subprocess, 'run') as run:
            with self.assertRaises(FileExistsError):
                self.installer.install(self.base)
        run.assert_not_called()
        self.assertEqual(self.wrapper.read_bytes(), b'local wrapper')
        self.assertEqual(set(self.base.iterdir()), {self.wrapper, self.base / 'checkout', self.base / 'logs'})
        self.assertEqual(self.plist_path.read_bytes(), b'old plist')

    def test_failed_plist_write_retains_old_plist_and_removes_staging_file(self):
        self.plist_path.parent.mkdir(parents=True)
        self.plist_path.write_bytes(b'old plist')
        replace = os.replace

        def fail_plist(source, destination):
            if Path(destination) == self.plist_path:
                raise OSError('disk failure')
            replace(source, destination)

        with patch.object(self.installer.os, 'replace', side_effect=fail_plist), \
                patch.object(self.installer.subprocess, 'run') as run:
            with self.assertRaisesRegex(OSError, 'disk failure'):
                self.installer.install(self.base)
        run.assert_not_called()
        self.assertEqual(self.plist_path.read_bytes(), b'old plist')
        self.assertFalse(self.wrapper.exists())
        self.assertEqual(list(self.plist_path.parent.iterdir()), [self.plist_path])

    def test_failed_plist_write_keeps_reused_edited_and_replaced_launchers(self):
        for kind in ('reused', 'edited', 'replaced'):
            with self.subTest(kind=kind):
                self.wrapper.unlink(missing_ok=True)
                if kind == 'reused':
                    self.wrapper.write_bytes(KNOWN_WRAPPER)
                    self.wrapper.chmod(0o700)

                def reject(source, destination):
                    self.assertEqual(Path(destination), self.plist_path)
                    if kind == 'edited':
                        self.wrapper.write_bytes(b'user changes')
                    elif kind == 'replaced':
                        self.wrapper.rename(self.base / 'first-copy')
                        self.wrapper.write_bytes(KNOWN_WRAPPER)
                    raise OSError('disk failure')

                with patch.object(self.installer.os, 'replace', side_effect=reject), \
                        self.assertRaisesRegex(OSError, 'disk failure'):
                    self.installer.install(self.base, load=False)
                expected = b'user changes' if kind == 'edited' else KNOWN_WRAPPER
                self.assertEqual(self.wrapper.read_bytes(), expected)

    def test_reinstall_keeps_interpreter_with_spaces_and_shell_characters(self):
        python = self.home / "한 글 'python' $(ignored)"
        python.symlink_to(sys.executable)
        with patch.object(sys, 'executable', str(python)):
            for _ in range(2):
                self.installer.install(self.base, load=False)
        args = plistlib.loads(self.plist_path.read_bytes())['ProgramArguments']
        self.assertEqual(args[:2], [str(self.wrapper), str(python)])
        probe = 'import json, os, sys; print(json.dumps([os.getpid(), *sys.argv[1:]]))'
        with subprocess.Popen([*args[:2], '-c', probe, *args[2:]], stdout=subprocess.PIPE) as process:
            self.assertEqual(json.loads(process.communicate(timeout=10)[0]), [process.pid, *args[2:]])

    def test_first_install_bootstraps_only_its_user_agent(self):
        calls = []

        def launchctl(args, **kwargs):
            self.assertTrue(os.access(self.wrapper, os.X_OK))
            calls.append(args)
            return subprocess.CompletedProcess(args, 1 if args[1] == 'print' else 0, '', '')

        with patch.object(self.installer.os, 'getuid', return_value=501), \
                patch.object(self.installer.subprocess, 'run', side_effect=launchctl):
            self.installer.install(self.base)
        self.assertEqual(calls, [
            ['/bin/launchctl', 'print', f'gui/501/{LABEL}'],
            ['/bin/launchctl', 'bootstrap', 'gui/501', str(self.plist_path)],
        ])

    def test_reinstall_unloads_only_existing_label_before_bootstrap(self):
        calls = []
        self.wrapper.write_bytes(KNOWN_WRAPPER)
        self.wrapper.chmod(0o644)

        def launchctl(args, **kwargs):
            self.assertEqual(self.wrapper.stat().st_mode & 0o777, 0o700)
            self.assertEqual(self.wrapper.read_bytes(), KNOWN_WRAPPER)
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, '', '')

        with patch.object(self.installer.os, 'getuid', return_value=501), \
                patch.object(self.installer.subprocess, 'run', side_effect=launchctl):
            self.installer.install(self.base)
        self.assertEqual(calls, [
            ['/bin/launchctl', 'print', f'gui/501/{LABEL}'],
            ['/bin/launchctl', 'bootout', f'gui/501/{LABEL}'],
            ['/bin/launchctl', 'bootstrap', 'gui/501', str(self.plist_path)],
        ])

    def test_failed_bootout_does_not_attempt_duplicate_bootstrap(self):
        calls = []

        def launchctl(args, **kwargs):
            calls.append(args)
            if args[1] == 'bootout':
                raise subprocess.CalledProcessError(5, args, stderr='bootout failed')
            return subprocess.CompletedProcess(args, 0, '', '')

        with patch.object(self.installer.os, 'getuid', return_value=501), \
                patch.object(self.installer.subprocess, 'run', side_effect=launchctl):
            with self.assertRaises(subprocess.CalledProcessError):
                self.installer.install(self.base)
        self.assertEqual([call[1] for call in calls], ['print', 'bootout'])

    def test_failed_bootstrap_is_reported_by_cli(self):
        def launchctl(args, **kwargs):
            return subprocess.CompletedProcess(args, 5, '', 'bootstrap failed')

        with patch.object(self.installer.subprocess, 'run', side_effect=launchctl), \
                patch('sys.stderr', new_callable=io.StringIO) as output:
            self.assertEqual(self.installer.main(['--base', str(self.base)]), 1)
        self.assertIn('Worker installation failed', output.getvalue())


    def test_cli_write_only_default_base_does_not_load_agent(self):
        with patch.object(self.installer.subprocess, 'run') as run, \
                patch('sys.stdout', new_callable=io.StringIO) as output:
            self.assertEqual(self.installer.main(['--write-only']), 0)
        run.assert_not_called()
        self.assertTrue(self.plist_path.is_file())
        self.assertTrue(self.wrapper.is_file())
        self.assertIn('not loaded', output.getvalue())


if __name__ == '__main__':
    unittest.main()
