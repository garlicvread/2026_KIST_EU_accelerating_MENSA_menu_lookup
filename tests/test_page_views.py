"""멘자 전용 페이지 조회수 집계와 선택적 공개 경로."""
from datetime import date, datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import build_site

DAY = date(2026, 12, 26)
NOW = datetime(2026, 12, 26, 16, tzinfo=timezone.utc)
VIEWS = {'date': DAY.isoformat(), 'today': 3, 'yesterday': None, 'total': 3}
REPO = 'example/menu'
HTML = '<html><body><p id="page-views" hidden></p></body></html>'


class PageViewTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = SimpleNamespace(
            paths=SimpleNamespace(state_dir=self.root, checkout_dir=self.root),
            deployment=SimpleNamespace(repository=REPO, workflow='deploy.yml'))

    def configure(self):
        folder = self.root / 'analytics'
        folder.mkdir(mode=0o700)
        path = folder / 'cloudflare.env'
        path.write_text(f'MENSA_CF_START={DAY}\nMENSA_CF_TOKEN={"t"*40}\n'
                        f'MENSA_CF_ACCOUNT={"a"*32}\nMENSA_CF_SITE={"b"*32}\n')
        path.chmod(0o600)
        return folder

    def test_builder_only_accepts_a_valid_aggregate(self):
        render = lambda data: build_site._with_page_views(HTML, json.dumps(data))
        self.assertIn('data-views=', render(VIEWS))
        for bad in [dict(VIEWS, token='secret'), dict(VIEWS, today=True), dict(VIEWS, yesterday=-1),
                    dict(VIEWS, total=1), dict(VIEWS, date='2026-02-30'), dict(VIEWS, total=2**53),
                    dict(VIEWS, date='</script>'), {}, [], None]:
            self.assertEqual(render(bad), HTML)
        self.assertEqual(build_site._with_page_views(HTML, ''), HTML)
        self.assertEqual(build_site._with_page_views(HTML, 'bad'), HTML)

    def test_query_filters_and_berlin_midnights(self):
        from mensa.page_views import fetch_days
        for day, start, end in [
            (date(2026, 3, 29), '2026-03-28T23:00:00Z', '2026-03-29T22:00:00Z'),
            (date(2026, 10, 25), '2026-10-24T22:00:00Z', '2026-10-25T23:00:00Z'),
        ]:
            def graphql(token, query, variables):
                self.assertIn('rumPageloadEventsAdaptiveGroups', query)
                self.assertIn('count', query)
                self.assertNotIn('visits', query)
                self.assertEqual(variables['d0'], {
                    'siteTag': 'site', 'bot': 0, 'requestHost': 'example.github.io',
                    'requestPath_in': ['/menu/', '/menu/index.html'],
                    'datetime_geq': start, 'datetime_lt': end})
                return {'data': {'viewer': {'accounts': [{'d0': []}]}}}
            with patch('mensa.page_views._graphql', graphql):
                self.assertEqual(fetch_days('key', 'account', 'site', REPO, [day], NOW), {str(day): 0})

    def test_invalid_api_data_must_not_rewrite_counts(self):
        from mensa.page_views import fetch_days
        for invalid in [{'errors': [{'message': 'denied'}], 'data': {}}, {'data': {'viewer': {'accounts': []}}},
                        {'data': {'viewer': {'accounts': [{'d0': [{'count': False}]}]}}}]:
            with patch('mensa.page_views._graphql', return_value=invalid):
                with self.assertRaises(ValueError):
                    fetch_days('key', 'account', 'site', REPO, [DAY], NOW)

    def test_repeat_rollover_and_catch_up(self):
        from mensa.page_views import refresh
        self.configure()
        daily = {str(DAY): 3}
        def days(token, account, site, repo, dates, now):
            return {str(day): daily.get(str(day), 0) for day in dates}
        with patch('mensa.page_views.fetch_days', days), patch('mensa.page_views._publish', return_value=True) as publish:
            for _ in range(2):
                refresh(self.config, NOW)
            publish.assert_called_once_with(self.config, VIEWS)
            daily[str(DAY)] = 5
            daily['2026-12-27'] = 2
            refresh(self.config, NOW.replace(hour=23))
            self.assertEqual(publish.call_args.args[1], dict(date='2026-12-27', today=2, yesterday=5, total=7))
            daily['2026-12-28'] = 4
            refresh(self.config, NOW.replace(day=30))
            self.assertEqual(publish.call_args.args[1], dict(date='2026-12-30', today=0, yesterday=0, total=11))

    def test_only_aggregate_published_and_pending_deployments_retried(self):
        from mensa.page_views import refresh
        self.configure()
        with patch('mensa.page_views.fetch_days', return_value={str(DAY): 3}), \
                patch('mensa.page_views._live', side_effect=[False, False, True]), \
                patch('mensa.page_views._gh', return_value='[]') as gh:
            for _ in range(4):
                refresh(self.config, NOW)
            calls = [c.args[1:] for c in gh.call_args_list]
            updates = [c for c in calls if c[:2] == ('variable','set')]
            self.assertEqual(len(updates), 2)
            self.assertEqual(updates[0][2], 'MENSA_PAGE_VIEWS')
            self.assertEqual(json.loads(updates[0][-1]), VIEWS)
            self.assertEqual(sum(c[:2] == ('workflow', 'run') for c in calls), 2)
            self.assertNotIn('t'*40, repr(calls))

    def test_disabled_or_unavailable_stats_do_not_break_menu_processing(self):
        from mensa.page_views import refresh
        with patch('mensa.page_views._graphql', side_effect=OSError('private')) as api:
            self.assertIsNone(refresh(self.config, NOW))
            api.assert_not_called()
            folder = self.configure()
            self.assertEqual(refresh(self.config, NOW), 'unavailable')
            api.assert_called_once()
            (folder / 'cloudflare.env').chmod(0o644)
            self.assertEqual(refresh(self.config, NOW), 'unavailable')
            api.assert_called_once()

    def test_existing_deploy_is_not_displaced(self):
        from mensa.page_views import refresh
        self.configure()
        with patch('mensa.page_views.fetch_days', return_value={str(DAY): 3}), \
                patch('mensa.page_views._live', return_value=False), \
                patch('mensa.page_views._gh', return_value='[{"status":"queued"}]') as gh:
            self.assertEqual(refresh(self.config, NOW), 'pending')
            gh.assert_called_once()
            self.assertEqual(gh.call_args.args[1:3], ('run', 'list'))

    def test_confirmed_snapshot_is_rechecked_to_recover_a_reverted_page(self):
        from mensa.page_views import refresh
        self.configure()
        with patch('mensa.page_views.fetch_days', return_value={str(DAY): 3}), \
                patch('mensa.page_views._publish', side_effect=[True, False]) as publish:
            self.assertEqual(refresh(self.config, NOW), 'current')
            self.assertEqual(refresh(self.config, NOW.replace(minute=15)), 'current')
            self.assertEqual(refresh(self.config, NOW.replace(hour=17)), 'pending')
            self.assertEqual(publish.call_count, 2)

    def test_damaged_date_sequence_does_not_inflate_lifetime_total(self):
        from mensa.page_views import refresh
        folder = self.configure()
        state = {'source': [REPO, 'b' * 32, str(DAY)],
                 'days': {'2026-12-25': 100, '2026-12-27': 2}, 'confirmed': None}
        (folder / 'daily.json').write_text(json.dumps(state))
        (folder / 'daily.json').chmod(0o600)
        with patch('mensa.page_views.fetch_days', return_value={'2026-12-26': 1, '2026-12-27': 2}), \
                patch('mensa.page_views._publish') as publish:
            self.assertEqual(refresh(self.config, NOW.replace(day=27)), 'unavailable')
            publish.assert_not_called()

    def test_idle_drive_worker_still_refreshes_counts_but_busy_worker_skips_them(self):
        from contextlib import redirect_stdout
        import io
        from scripts import local_refresh
        self.config.publication = SimpleNamespace(mode='drive')
        with patch.object(local_refresh, 'load_worker_config', return_value=self.config), \
                patch.object(local_refresh, 'DriveRefreshJob'), \
                patch.object(local_refresh, 'refresh_page_views', return_value='current') as refresh, \
                patch.object(local_refresh, 'process_queue', side_effect=[{'status':'waiting'}, {'status':'busy'}]):
            for status in ('waiting', 'busy'):
                out = io.StringIO()
                with redirect_stdout(out):
                    local_refresh.main(['--config', str(self.root / 'worker.toml')])
                result = json.loads(out.getvalue())
                self.assertEqual(result['status'], status)
                self.assertEqual('page_views' in result, status == 'waiting')
            refresh.assert_called_once()
