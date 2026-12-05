"""수집·번역과 독립적인 배포 진행 및 작업자 잠금을 검사합니다."""

from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from dataclasses import replace
from contextlib import redirect_stdout
import io

from mensa.jobs import JobRunner
from mensa.queue import BusyError, exclusive_lock, load_state
from mensa.config import DeploymentSettings
from mensa.drive_refresh import DriveRefreshJob
from mensa.releases import _json_bytes, _release_id
import test_directory_refresh as directory_fixture
import test_drive_refresh as drive_fixture


NOW = datetime(2026, 12, 5, 10, tzinfo=timezone.utc)


class DeploymentIntegrationTests(unittest.TestCase):
    def test_scheduled_upload_retry_preserves_prepared_period_without_refetching(self):
        with directory_fixture.DirectoryRefreshTests().fixture() as f:
            drive_fixture.DriveRefreshTests().setup_drive(f)
            f.fail_upload = True
            self.assertEqual(f.run()['status'], 'failed')
            prepared_period = load_state(f.queue)['pending']['period']
            f.remote_pair = None  # The failed upload did not reach Drive.
            f.fail_upload = False
            f.now += timedelta(minutes=16)

            def unavailable():
                raise OSError('Source became unavailable after preparation')

            f.job._source = unavailable
            result = f.run()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['period'], prepared_period)
            self.assertEqual(f.source_calls, 1)
            # Completing the old publication does not acknowledge the newer source slot.
            self.assertEqual(f.run()['status'], 'failed')

    def test_status_separates_source_observation_and_deployment_without_mutation(self):
        from scripts.local_refresh import main
        with directory_fixture.DirectoryRefreshTests().fixture() as f:
            drive_fixture.DriveRefreshTests().setup_drive(f)
            f.run()
            before = {p: p.read_bytes() for p in f.state.rglob('*') if p.is_file()}
            output = io.StringIO()
            with redirect_stdout(output):
                main(['--base', str(f.state), '--status'])
            value = json.loads(output.getvalue())
            self.assertEqual(value['source_check']['source'], f.menu['source'])
            self.assertIsNone(value['deployment'])
            self.assertEqual(before, {p: p.read_bytes() for p in f.state.rglob('*') if p.is_file()})

    def test_new_menu_deploys_before_generation_and_partial_translation_afterwards(self):
        with TemporaryDirectory() as folder:
            calls = []

            class Work:
                source_needs_model_resources = False

                def __call__(self, state):
                    calls.append('collect')

                def translation_work(self, now, **kwargs):
                    calls.append('translate')
                    return {'status': 'failed', 'reason': 'Partial translations published'}

                def deployment_work(self, now):
                    calls.append('deploy')
                    return {'status': 'requested'}

            JobRunner(Path(folder), resources=lambda: (True, 'ready'), work=Work()).run(NOW)
            self.assertEqual(calls, ['collect', 'deploy', 'translate', 'deploy'])

    def test_drive_current_recovers_notification_after_upload_and_translation_changes(self):
        with directory_fixture.DirectoryRefreshTests().fixture() as f:
            drive_fixture.DriveRefreshTests().setup_drive(f)
            f.run()
            calls = []

            class Deployment:
                def run(self, now, release_id):
                    calls.append(release_id)
                    return {'status': 'requested', 'release_id': release_id}

            config = replace(f.config, deployment=DeploymentSettings('owner/site', 'pages.yml'))
            job = DriveRefreshJob(config, source=f.source, publisher=f.remote, deployment=Deployment())
            expected = _release_id(*map(_json_bytes, f.remote_pair))
            self.assertEqual(job.deployment_work(f.now)['release_id'], expected)
            f.remote_pair[1]['entries'][next(iter(f.remote_pair[1]['entries']))]['ko']['name'] = '교정한 메뉴'
            updated = _release_id(*map(_json_bytes, f.remote_pair))
            self.assertEqual(job.deployment_work(f.now)['release_id'], updated)
            self.assertEqual(calls, [expected, updated])

    def test_deployment_runs_under_lock_even_when_collection_and_translation_fail(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            calls = []
            testcase = self

            class Work:
                source_needs_model_resources = False

                def __call__(self, state):
                    raise OSError('Source unavailable')

                def translation_work(self, now, **kwargs):
                    raise OSError('Model unavailable')

                def deployment_work(self, now):
                    with testcase.assertRaises(BusyError), exclusive_lock(path/'worker.lock'):
                        pass
                    calls.append(now)
                    return {'status': 'requested', 'release_id': 'a' * 64}

            result = JobRunner(path, resources=lambda: (False, 'busy'), work=Work()).run(NOW)
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['translations']['status'], 'failed')
            self.assertEqual(result.get('deployment', {}).get('status'), 'requested')
            self.assertTrue(calls)
            self.assertEqual(load_state(path/'queue.json')['pending']['attempts'], 1)
            self.assertEqual(json.loads((path/'last-result.json').read_text())['deployment'], result['deployment'])

    def test_deployment_failure_does_not_requeue_successful_collection(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)

            class Work:
                source_needs_model_resources = False

                def __call__(self, state):
                    pass

                def deployment_work(self, now):
                    raise OSError('GitHub unavailable')

            runner = JobRunner(path, resources=lambda: (True, 'ready'), work=Work())
            result = runner.run(NOW)
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result.get('deployment', {}).get('status'), 'failed')
            self.assertIsNone(load_state(path/'queue.json')['pending'])
            self.assertEqual(runner.run(NOW)['status'], 'idle')
