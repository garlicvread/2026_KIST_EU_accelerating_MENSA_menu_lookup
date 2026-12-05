"""실제 비공개 outbox와 대체 gh 전송으로 재시작·응답 유실을 검사합니다."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mensa.config import DeploymentSettings, load_worker_config
from mensa.pages_deployment import PagesDeployment, load_deployment_state


NOW = datetime(2026, 12, 5, 10, tzinfo=timezone.utc)
FIRST, SECOND = 'a' * 64, 'b' * 64


class PagesDeploymentTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        example = Path(__file__).resolve().parents[1] / 'config/worker.drive.example.toml'
        config = load_worker_config(example)
        self.config = replace(config,
            paths=replace(config.paths, state_dir=self.root, checkout_dir=self.root),
            deployment=DeploymentSettings('owner/site', 'update-and-deploy.yml'))
        self.path = self.root / 'pages-deployment.json'
        self.commands, self.runs, self.requests = [], [], []
        self.lose_response = False
        self.visible = True

    def gh(self, *args):
        self.commands.append(args)
        if args[:2] == ('run', 'list'):
            return json.dumps(self.runs if self.visible else [])
        if args[:2] == ('run', 'view'):
            return json.dumps(next(run for run in self.runs if str(run['databaseId']) == args[2]))
        if args[:2] == ('workflow', 'run'):
            release_id = args[-1].split('=', 1)[1]
            state = load_deployment_state(self.path)
            self.assertEqual(state['pending']['release_id'], release_id)
            self.assertIsNotNone(state['pending']['requested_at'])
            self.requests.append(release_id)
            self.runs.insert(0, {'databaseId': len(self.requests), 'displayTitle': f'Deploy menu {release_id}',
                                'status': 'queued', 'conclusion': None,
                                'createdAt': state['pending']['requested_at'],
                                'jobs': [{'name': 'build', 'steps': [
                                    {'name': 'Superseded data request', 'conclusion': 'skipped'}]}]})
            if self.lose_response:
                raise OSError('Response lost after server accepted the request')
            return ''
        raise AssertionError(f'Unexpected gh command: {args}')

    def job(self):
        return PagesDeployment(self.config, gh=self.gh)

    def test_success_is_recorded_only_after_run_completion_and_unchanged_tick_is_idle(self):
        self.assertEqual(self.job().run(NOW, FIRST)['status'], 'requested')
        self.assertIsNone(load_deployment_state(self.path)['completed_release_id'])
        self.assertEqual(self.job().run(NOW + timedelta(minutes=15), FIRST)['status'], 'waiting')
        self.runs[0].update(status='completed', conclusion='success')
        self.assertEqual(self.job().run(NOW + timedelta(minutes=30), FIRST)['status'], 'completed')
        self.assertEqual(load_deployment_state(self.path)['completed_release_id'], FIRST)
        self.assertEqual(self.job().run(NOW + timedelta(minutes=45), FIRST)['status'], 'idle')
        self.assertEqual(self.requests, [FIRST])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_lost_dispatch_response_is_recovered_after_restart_without_duplicate_request(self):
        self.lose_response = True
        self.assertEqual(self.job().run(NOW, FIRST)['status'], 'failed')
        self.assertIsNotNone(load_deployment_state(self.path)['pending']['requested_at'])
        self.lose_response = False
        self.runs[0].update(status='completed', conclusion='success')
        result = self.job().run(NOW + timedelta(minutes=15), FIRST)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(self.requests, [FIRST])

    def test_invisible_request_waits_before_retry_and_each_attempt_records_its_own_time(self):
        self.visible = False
        self.job().run(NOW, FIRST)
        self.assertEqual(self.job().run(NOW + timedelta(minutes=15), FIRST)['status'], 'waiting')
        self.assertEqual(self.requests, [FIRST])
        self.job().run(NOW + timedelta(minutes=30), FIRST)
        self.assertEqual(self.requests, [FIRST, FIRST])
        self.assertEqual(datetime.fromisoformat(load_deployment_state(self.path)['pending']['requested_at']),
                         NOW + timedelta(minutes=30))
        self.job().run(NOW + timedelta(minutes=45), FIRST)
        self.assertEqual(self.requests, [FIRST, FIRST])

    def test_new_current_release_supersedes_failed_old_request_without_waiting_for_it(self):
        self.lose_response = True
        self.job().run(NOW, FIRST)
        self.lose_response = False
        self.assertEqual(self.job().run(NOW + timedelta(seconds=1), SECOND)['status'], 'requested')
        self.assertEqual(self.requests, [FIRST, SECOND])
        self.assertEqual(load_deployment_state(self.path)['pending']['release_id'], SECOND)
        self.runs[0].update(status='completed', conclusion='success')
        self.job().run(NOW + timedelta(minutes=15, seconds=1), SECOND)
        self.assertEqual(load_deployment_state(self.path)['completed_release_id'], SECOND)

    def test_return_to_completed_release_still_supersedes_a_different_inflight_deployment(self):
        self.job().run(NOW, FIRST)
        self.runs[0].update(status='completed', conclusion='success')
        self.job().run(NOW + timedelta(minutes=15), FIRST)
        self.job().run(NOW + timedelta(minutes=30), SECOND)
        self.assertEqual(self.job().run(NOW + timedelta(minutes=45), FIRST)['status'], 'requested')
        self.assertEqual(self.requests, [FIRST, SECOND, FIRST])

    def test_successful_upload_without_outbox_is_recovered_from_observed_current_release(self):
        self.assertFalse(self.path.exists())
        self.assertEqual(self.job().run(NOW, FIRST)['status'], 'requested')
        self.assertEqual(self.requests, [FIRST])

    def test_older_success_for_reappearing_release_does_not_satisfy_new_request(self):
        self.job().run(NOW, FIRST)
        self.runs[0].update(status='completed', conclusion='success')
        self.job().run(NOW + timedelta(minutes=15), FIRST)
        self.job().run(NOW + timedelta(minutes=30), SECOND)
        self.runs[0].update(status='completed', conclusion='success')
        self.job().run(NOW + timedelta(minutes=45), SECOND)
        self.job().run(NOW + timedelta(minutes=60), FIRST)
        self.assertEqual(self.requests, [FIRST, SECOND, FIRST])
        self.runs.pop(0)  # 새 요청이 아직 보이지 않아도 과거 성공으로 완료하면 안 됩니다.
        self.assertEqual(self.job().run(NOW + timedelta(minutes=75), FIRST)['status'], 'waiting')
        self.assertEqual(load_deployment_state(self.path)['completed_release_id'], SECOND)

    def test_failed_run_dispatches_current_main_instead_of_rerunning_frozen_code(self):
        self.job().run(NOW, FIRST)
        self.runs[0].update(status='completed', conclusion='failure')
        self.assertEqual(self.job().run(NOW + timedelta(minutes=15), FIRST)['status'], 'requested')
        self.assertEqual(self.requests, [FIRST, FIRST])
        self.assertFalse(any(command[:2] == ('run', 'rerun') for command in self.commands))
        self.assertIsNone(load_deployment_state(self.path)['completed_release_id'])
        self.runs[0].update(status='completed', conclusion='success')
        self.assertEqual(self.job().run(NOW + timedelta(minutes=30), FIRST)['status'], 'completed')

    def test_successfully_superseded_run_is_not_recorded_as_deployed_and_latest_can_dispatch(self):
        self.job().run(NOW, FIRST)
        self.runs[0].update(status='completed', conclusion='success')
        self.runs[0]['jobs'][0]['steps'][0]['conclusion'] = 'success'
        self.assertEqual(self.job().run(NOW + timedelta(minutes=15), FIRST)['status'], 'superseded')
        state = load_deployment_state(self.path)
        self.assertIsNone(state['completed_release_id'])
        self.assertIsNone(state['pending']['run_id'])
        self.assertIsNone(state['pending']['requested_at'])
        self.assertEqual(self.job().run(NOW + timedelta(minutes=15, seconds=1), SECOND)['status'], 'requested')

    def test_supersession_of_returned_completed_release_does_not_make_next_tick_idle(self):
        self.job().run(NOW, FIRST)
        self.runs[0].update(status='completed', conclusion='success')
        self.job().run(NOW + timedelta(minutes=15), FIRST)
        self.job().run(NOW + timedelta(minutes=30), SECOND)
        self.job().run(NOW + timedelta(minutes=45), FIRST)
        self.runs[0].update(status='completed', conclusion='success')
        self.runs[0]['jobs'][0]['steps'][0]['conclusion'] = 'success'
        self.assertEqual(self.job().run(NOW + timedelta(minutes=60), FIRST)['status'], 'superseded')
        self.assertEqual(self.job().run(NOW + timedelta(minutes=75), FIRST)['status'], 'requested')

    def test_missing_job_protocol_never_claims_success(self):
        self.job().run(NOW, FIRST)
        self.runs[0].update(status='completed', conclusion='success')
        del self.runs[0]['jobs']
        self.assertEqual(self.job().run(NOW + timedelta(minutes=15), FIRST)['status'], 'failed')
        self.assertIsNone(load_deployment_state(self.path)['completed_release_id'])

    def test_no_current_release_does_not_invent_work_but_can_resume_existing_request(self):
        self.assertEqual(self.job().run(NOW, None)['status'], 'idle')
        self.assertEqual(self.commands, [])
        self.job().run(NOW, FIRST)
        self.runs[0].update(status='completed', conclusion='success')
        self.assertEqual(self.job().run(NOW + timedelta(minutes=15), None)['status'], 'completed')

    def test_failed_state_replace_prevents_request_and_preserves_previous_outbox(self):
        self.job().run(NOW, FIRST)
        before = self.path.read_bytes()
        with patch('mensa.pages_deployment.os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.job().run(NOW + timedelta(minutes=15), SECOND)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.requests, [FIRST])
        self.assertEqual([p.name for p in self.root.iterdir()], ['pages-deployment.json'])

    def test_changed_destination_and_corrupt_or_symlink_state_are_preserved(self):
        self.job().run(NOW, FIRST)
        before = self.path.read_bytes()
        changed = replace(self.config, deployment=DeploymentSettings('other/site', 'different.yml'))
        with self.assertRaises(ValueError):
            PagesDeployment(changed, gh=self.gh).run(NOW, FIRST)
        self.assertEqual(self.path.read_bytes(), before)
        self.path.write_text('{broken')
        with self.assertRaises(ValueError):
            self.job().run(NOW, FIRST)
        self.assertEqual(self.path.read_text(), '{broken')
        self.path.unlink()
        target = self.root / 'foreign'; target.write_bytes(before)
        self.path.symlink_to(target)
        with self.assertRaises(ValueError):
            self.job().run(NOW, FIRST)
        self.assertEqual(target.read_bytes(), before)

    def test_stored_run_must_match_requested_release(self):
        self.job().run(NOW, FIRST)
        self.job().run(NOW + timedelta(minutes=15), FIRST)
        self.runs[0].update(displayTitle=f'Deploy menu {SECOND}', status='completed', conclusion='success')
        self.assertEqual(self.job().run(NOW + timedelta(minutes=30), FIRST)['status'], 'failed')
        self.assertIsNone(load_deployment_state(self.path)['completed_release_id'])

    def test_default_transport_binds_repository_and_never_uses_shell_or_git(self):
        with patch('mensa.pages_deployment.subprocess.run') as command:
            command.return_value.stdout = '[]'
            self.assertEqual(PagesDeployment(self.config).run(NOW, FIRST)['status'], 'requested')
        for call in command.call_args_list:
            self.assertEqual(call.args[0][0], 'gh')
            self.assertEqual(call.args[0][-2:], ['--repo', 'owner/site'])
            self.assertEqual(call.kwargs['cwd'], self.root)
            self.assertNotIn('shell', call.kwargs)
