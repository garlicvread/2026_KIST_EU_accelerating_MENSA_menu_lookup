"""이 테스트 모듈은 설정한 디렉터리에 메뉴를 게시하는 전체 과정을 확인하기 위해 실제 비공개 JSON 파일, 게시본 파일, 디스크에 저장하는 작업 대기열을 사용합니다."""

import copy
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mensa.config import load_worker_config
from mensa.jobs import JobRunner
from mensa.queue import load_state, save_state, reconcile
from mensa.releases import DirectoryPublisher
from mensa.schedule import due_period
from mensa.translation_contract import source_for
from scripts.menu_source import parse_menu
from test_menu_source import meal, page
from test_publication import translation_entry

from mensa import directory_refresh as adapter

NOW = datetime(2026, 9, 21, 10, tzinfo=timezone.utc)


class DirectoryRefreshTests(unittest.TestCase):
    def test_same_content_reuses_release_but_records_new_source_and_usage(self):
        with self.fixture() as f:
            f.menu = f.menu_for(day='22.09.2026')
            first = f.run()
            self.assertEqual(first['status'], 'completed')
            published = f.publisher.load_current()
            pointer = (f.public/'data/current.json').read_bytes()
            releases = set((f.public/'data/releases').iterdir())
            f.now += timedelta(days=1)
            f.menu['source'].update(fetched_at=f.now.isoformat(), sha256='b' * 64)
            result = f.run()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(f.publisher.load_current(), published)
            self.assertEqual((f.public/'data/current.json').read_bytes(), pointer)
            self.assertEqual(set((f.public/'data/releases').iterdir()), releases)
            checked = json.loads((f.state/'source-check.json').read_text())
            self.assertEqual(checked['source'], f.menu['source'])
            usage = json.loads((f.state/'translation-state.json').read_text())['usage']
            self.assertTrue(all(record['last_used'] == '2026-09-22' for record in usage['entries'].values()))

    def test_source_check_survives_publication_failure_but_not_invalid_source(self):
        with self.fixture() as f:
            with patch.object(DirectoryPublisher, 'publish', side_effect=OSError('publication failed')):
                result = f.run()
            self.assertEqual(result['status'], 'failed')
            path = f.state/'source-check.json'
            self.assertTrue(path.is_file(), 'A validated source check must survive publication failure')
            before = path.read_bytes()
            f.menu['source']['fetched_at'] = 'invalid'
            queue = load_state(f.queue)
            queue['pending']['next_attempt_at'] = None
            save_state(f.queue, queue)
            self.assertEqual(f.run()['status'], 'failed')
            self.assertEqual(path.read_bytes(), before)

    @contextmanager
    def fixture(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            checkout = root/'checkout'
            (checkout/'data').mkdir(parents=True)
            config_path = root/'worker.toml'
            config_path.write_text('''[paths]
checkout_dir="checkout"
state_dir="private"
public_dir="website"
[inference]
mode="managed"
provider="ollama"
model="fixture-model"
revision="fixture-revision"
binary="private/bin/ollama"
models_dir="private/models"
log_dir="private/logs"
[resources]
platform="linux"
min_available_bytes=1024
max_load_per_cpu=1.5
[publication]
mode="directory"
''')
            config = load_worker_config(config_path)
            f = SimpleNamespace(checkout=checkout, config=config, state=config.paths.state_dir,
                public=config.paths.public_dir, now=NOW, requests=[], active=False, opened=0, closed=0,
                source_calls=0, fail_name=None)
            f.glossary = {label: {'en': 'Reviewed fixture notice', 'ko': '검토된 표시'} for label in
                          ('vegan', 'Weizen', 'Sellerie', 'Milch und Laktose')}
            def write(path, value):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
            f.write = write
            write(checkout/'data/notice-translations.json', {'schema_version': 1, 'notices': f.glossary})
            write(checkout/'data/editorial-translations.json', {'phrases': {}})
            def menu(names=('Suppe A', 'Suppe B'), day='21.09.2026'):
                return parse_menu(page(''.join(meal(name=name, date=day) for name in names), date=day), f.now.isoformat())
            f.menu_for = menu
            f.menu = menu()
            def source():
                f.source_calls += 1
                return copy.deepcopy(f.menu)
            def clock():
                return f.now
            @contextmanager
            def runtime(settings, *, key):
                f.opened += 1
                f.active = True
                try:
                    yield {'provider': settings.provider, 'model': settings.model, 'backend_revision': settings.revision,
                           'url': 'http://fixture.invalid/api/chat', 'key': key}
                finally:
                    f.active = False
                    f.closed += 1
            def generate(source, config):
                f.requests.append((copy.deepcopy(source), copy.deepcopy(config)))
                if source['name_de'] == f.fail_name:
                    raise OSError('Fixture generation interrupted')
                entry = translation_entry(source)
                entry['en']['name'] = 'Generated '+source['name_de']
                entry['ko']['name'] = '생성된 '+source['name_de']
                return {lang: entry[lang] for lang in ('en', 'ko')}
            def job():
                return adapter.DirectoryRefreshJob(f.config, source=source, clock=clock,
                                                   translate=generate, runtime=runtime, key='fixture-secret')
            f.job = job
            f.run = lambda: JobRunner(f.state, resources=lambda: (True, 'fixture ready'), work=job()).run(f.now)
            f.publisher = DirectoryPublisher(f.public, notice_glossary=f.glossary)
            def cache(menu):
                return {'schema_version': 1, 'entries': {record['translation_key']: translation_entry(source_for(record))
                    for day in menu['days'] for record in day['meals']}, 'notices': copy.deepcopy(f.glossary)}
            f.cache = cache
            f.queue = f.state/'queue.json'
            yield f

    def pending(self, now=NOW):
        return reconcile({'schema_version': 1, 'completed_period': None, 'pending': None}, now)


    def test_complete_pair_is_selected_after_runtime_closes(self):
        with self.fixture() as f:
            f.write(f.checkout/'site/data/menu.json', f.menu_for(('Suppe A',)))
            before = {path: path.read_bytes() for path in f.checkout.rglob('*') if path.is_file()}
            f.state.mkdir(mode=0o700)
            (f.state/'keep-private.log').write_text('private runtime detail')
            actual_publish = DirectoryPublisher.publish
            selections = []
            def publish(publisher, menu, cache, **kwargs):
                self.assertFalse(f.active, 'Runtime must close before actual publisher entry')
                self.assertEqual(f.closed, len(selections))
                self.assertEqual(json.loads((f.state/'translation-state.json').read_text())['cache'], cache)
                selections.append(actual_publish(publisher, menu, cache, **kwargs))
                return selections[-1]
            job = f.job()
            with patch.object(DirectoryPublisher, 'publish', publish):
                result = JobRunner(f.state, resources=lambda: (True, 'fixture ready'), work=job).run(f.now)
            self.assertEqual((result['status'], result['period']), ('completed', due_period(f.now)))
            menu, cache = f.publisher.load_current()
            self.assertEqual(menu, f.menu)
            for record in menu['days'][0]['meals']:
                entry = cache['entries'][record['translation_key']]
                self.assertEqual(entry['en']['name'], 'Generated '+record['name_de'])
                self.assertEqual(entry['ko']['name'], '생성된 '+record['name_de'])
            self.assertEqual(cache['notices'], f.glossary)
            self.assertEqual((f.opened, f.closed, f.active), (1, 1, False))
            self.assertEqual({path: path.read_bytes() for path in f.checkout.rglob('*') if path.is_file()}, before)
            self.assertEqual({path.name for path in f.public.rglob('*') if path.is_file()}, {'menu.json', 'translations.json', 'current.json'})
            self.assertNotIn('fixture-secret', ''.join(path.read_text() for path in f.public.rglob('*') if path.is_file()))
            self.assertEqual(JobRunner(f.state, resources=lambda: self.fail('Idle resources'), work=job).run(f.now)['status'], 'idle')
            self.assertEqual(len(selections), 2)

    def test_partial_history_retry_uses_latest_published_review_and_only_generates_missing_b(self):
        with self.fixture() as f:
            old_menu = f.menu_for(('Old dish',))
            old_id = f.publisher.publish(old_menu, f.cache(old_menu), today='2026-09-21')
            f.fail_name = 'Suppe B'
            result = f.run()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['translations']['status'], 'failed')
            private = json.loads((f.state/'translation-state.json').read_text())['cache']
            records = f.menu['days'][0]['meals']; A, B = (record['translation_key'] for record in records)
            self.assertIn(A, private['entries']); self.assertNotIn(B, private['entries'])
            self.assertEqual(f.publisher.load_current()[0], f.menu)
            reviewed_menu = copy.deepcopy(f.menu); reviewed = f.cache(f.menu_for(('Suppe A',)))
            reviewed['entries'][A]['en']['name'] = 'Newest reviewed A'
            reviewed['entries'][A]['ko']['name'] = '최신 검토 A'
            reviewed_id = f.publisher.publish(reviewed_menu, reviewed, today='2026-09-21')
            f.now = datetime.fromisoformat(json.loads((f.state/'translation-work.json').read_text())['next_attempt_at']) + timedelta(seconds=1)
            queue = load_state(f.queue)
            queue['completed_period'] = due_period(f.now)
            save_state(f.queue, queue)
            f.fail_name = None
            self.assertEqual(f.run()['status'], 'idle')
            _, final = f.publisher.load_current()
            self.assertEqual(final['entries'][A], reviewed['entries'][A])
            self.assertEqual(final['entries'][B]['en']['name'], 'Generated Suppe B')
            self.assertEqual(final['entries'][B]['ko']['name'], '생성된 Suppe B')
            self.assertEqual([source['name_de'] for source, _ in f.requests], ['Suppe A', 'Suppe B', 'Suppe B'])
            for release_id in (old_id, reviewed_id):
                self.assertTrue((f.public/'data/releases'/release_id/'menu.json').is_file())
            self.assertEqual((f.opened, f.closed, f.active), (2, 2, False))

    def test_expired_source_and_selection_keep_previous_but_generation_keeps_fresh_source(self):
        for boundary in ('expired', 'generation', 'selection'):
            with self.subTest(boundary=boundary), self.fixture() as f:
                old = f.menu_for(('Old dish',)); f.publisher.publish(old, f.cache(old), today='2026-09-21')
                pointer = f.public/'data/current.json'; before = pointer.read_bytes()
                if boundary == 'expired': f.now = NOW.replace(hour=22, minute=30)
                if boundary == 'generation': f.fail_name = 'Suppe B'
                if boundary == 'selection':
                    with patch.object(DirectoryPublisher, '_select', side_effect=OSError('Fixture selection interrupted')):
                        result = f.run()
                else: result = f.run()
                self.assertEqual(result['status'], 'completed' if boundary == 'generation' else 'failed')
                if boundary == 'generation':
                    self.assertEqual(result['translations']['status'], 'failed')
                    self.assertEqual(f.publisher.load_current()[0], f.menu)
                else:
                    self.assertEqual(pointer.read_bytes(), before)
                    self.assertEqual(f.publisher.load_current()[0], old)
                pending = load_state(f.queue)['pending']
                if boundary != 'generation':
                    self.assertEqual((pending['phase'], pending['commit_sha'], pending['run_id'], pending['dispatch_requested_at']), ('collect', None, None, None))
                self.assertFalse(f.active)
                if boundary == 'expired':
                    self.assertIn('past menus', result['reason'])
                    self.assertEqual((f.opened, f.requests), (0, []))
                    self.assertFalse((f.state/'translation-state.json').exists())
                else:
                    self.assertTrue((f.state/'translation-state.json').is_file())
                    self.assertEqual((f.opened, f.closed), (1, 1) if boundary == 'generation' else (0, 0))

    def test_completion_write_gap_retries_source_before_starting_translation(self):
        import mensa.jobs as jobs
        with self.fixture() as f:
            old = f.menu_for(('Old dish',)); old_id = f.publisher.publish(old, f.cache(old), today='2026-09-21')
            actual_save = jobs.save_state
            def interrupted_completion(path, state):
                if state['pending'] is None: raise OSError('Fixture completion write interrupted')
                return actual_save(path, state)
            with patch.object(jobs, 'save_state', side_effect=interrupted_completion):
                with self.assertRaisesRegex(OSError, 'completion write interrupted'): f.run()
            pointer = f.public/'data/current.json'; selected = json.loads(pointer.read_text())['release_id']
            self.assertEqual(load_state(f.queue)['pending']['phase'], 'collect')
            self.assertEqual(f.publisher.load_current()[0], f.menu)
            self.assertEqual(len(f.requests), 0)
            self.assertEqual(f.run()['status'], 'completed')
            self.assertNotEqual(json.loads(pointer.read_text())['release_id'], selected)
            self.assertEqual((f.source_calls, len(f.requests), f.opened, f.closed), (2, 2, 1, 1))
            self.assertIsNone(load_state(f.queue)['pending'])
            self.assertTrue((f.public/'data/releases'/old_id/'translations.json').is_file())

    def test_old_collect_coalesces_to_latest_due_and_git_pending_is_rejected(self):
        for git_pending in (False, True):
            with self.subTest(git_pending=git_pending), self.fixture() as f:
                f.state.mkdir(mode=0o700)
                state = self.pending()
                if git_pending: state['pending'].update(phase='publish', commit_sha='a'*40, run_id=123, dispatch_requested_at=NOW.isoformat())
                save_state(f.queue, state)
                original = state['pending'].copy()
                f.now = datetime(2026, 9, 28, 10, tzinfo=timezone.utc)
                f.menu = f.menu_for(day='28.09.2026')
                result = f.run()
                if git_pending:
                    self.assertEqual(result['status'], 'failed'); self.assertIn('collect', result['reason'])
                    pending = load_state(f.queue)['pending']
                    for name in ('period', 'phase', 'commit_sha', 'run_id', 'dispatch_requested_at'):
                        self.assertEqual(pending[name], original[name])
                    self.assertEqual((f.source_calls, f.opened), (0, 0))
                    self.assertFalse(f.public.exists())
                else:
                    self.assertEqual((result['status'], result['period']), ('completed', due_period(f.now)))
                    self.assertEqual(load_state(f.queue)['completed_period'], due_period(f.now))
                    self.assertEqual(f.publisher.load_current()[0], f.menu)


class IndependentTranslationLaneTests(unittest.TestCase):
    fixture = DirectoryRefreshTests.fixture

    def test_legacy_bad_generated_response_is_adopted_for_automatic_retry(self):
        from mensa.errors import GenerationError
        from mensa.queue import failed
        with self.fixture() as f:
            f.state.mkdir(mode=0o700)
            state = failed(reconcile({'schema_version': 1, 'completed_period': None, 'pending': None}, NOW),
                           GenerationError('invalid_json'), NOW)
            save_state(f.queue, state)
            result = f.run()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['translations']['status'], 'completed')
            self.assertEqual(f.opened, 1)
            state = json.loads((f.state/'translation-work.json').read_text())
            self.assertEqual(state['attempts'], 0)
            self.assertIsNone(state['generation_failure'])
            self.assertIsNone(state['next_attempt_at'])
    def test_model_deferral_publishes_source_then_idle_tick_translates_without_source(self):
        with self.fixture() as f:
            job = f.job()
            first = JobRunner(f.state, resources=lambda: (False, 'model busy'), work=job).run(f.now)
            self.assertEqual(first['status'], 'completed')
            self.assertEqual(first['translations']['status'], 'deferred')
            self.assertEqual(f.publisher.load_current()[0], f.menu)
            self.assertEqual(f.publisher.load_current()[1]['entries'], {})
            self.assertEqual((f.source_calls, f.opened), (1, 0))
            second = JobRunner(f.state, resources=lambda: (True, 'ready'), work=job).run(f.now)
            self.assertEqual(second['status'], 'idle')
            self.assertEqual(second['translations']['status'], 'completed')
            self.assertEqual((f.source_calls, f.opened), (1, 1))
            self.assertEqual(len(f.publisher.load_current()[1]['entries']), 2)

    def test_permanent_translation_failure_does_not_block_next_source_period(self):
        from mensa.errors import GenerationError
        with self.fixture() as f:
            job = adapter.DirectoryRefreshJob(f.config, source=lambda: copy.deepcopy(f.menu),
                clock=lambda: f.now, runtime=lambda *args, **kwargs: self.fail('runtime'),
                translate=lambda *args: self.fail('generation'))
            with patch('mensa.directory_refresh.resume_configured_translations',
                       side_effect=GenerationError('authentication')):
                first = JobRunner(f.state, resources=lambda: (True, 'ready'), work=job).run(f.now)
            self.assertEqual(first['status'], 'completed')
            self.assertEqual(first['translations']['status'], 'blocked')
            f.now += timedelta(days=1)
            f.menu = f.menu_for(day='22.09.2026')
            second = JobRunner(f.state, resources=lambda: self.fail('blocked resources'), work=job).run(f.now)
            self.assertEqual(second['status'], 'completed')
            self.assertEqual(second['translations']['status'], 'blocked')
            self.assertEqual(f.publisher.load_current()[0]['coverage']['end'], '2026-09-22')
