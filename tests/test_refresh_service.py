"""이 테스트 모듈은 갱신한 메뉴가 이전 날짜를 보존하고 새 가격과 수집 시각을 반영하는지 확인합니다."""

import copy
import unittest

from scripts.menu_source import parse_menu
from test_menu_source import meal, page


from mensa.refresh_service import RefreshService


class RefreshServiceTests(unittest.TestCase):
    def setUp(self):
        self.menu = parse_menu(page(), '2026-09-21T10:00:00Z')
        self.cache = {'schema_version': 1, 'entries': {}}
        self.events = []
        self.ports = {
            'source': lambda: self.record('source', self.menu),
            'coverage_guard': lambda menu: self.record('coverage_guard'),
            'translate': lambda menu, cache, phrases, *, checkpoint=None: self.record('translate', self.cache),
            'validator': lambda menu, candidate: self.record('validator'),
            'publisher': lambda menu, candidate, *, previous: self.record('publisher'),
        }

    def record(self, stage, result=None):
        self.events.append(stage)
        return result

    def service(self, **overrides):
        return RefreshService(**{**self.ports, **overrides})


    def test_refresh_retains_earlier_dates_but_uses_new_overlap_and_drops_old_future(self):
        previous = copy.deepcopy(self.menu)
        old_overlap = parse_menu(page(date='22.09.2026'))
        future = parse_menu(page(date='25.09.2026'))
        previous['days'] += old_overlap['days'] + future['days']
        previous['coverage']['end'] = '2026-09-25'
        self.menu = parse_menu(page(meal(date='22.09.2026', prices=
            '<p><strong>Preise:</strong> S: 4,00 | M: 5,00 | G: 6,00</p>'),
            date='22.09.2026'), '2026-09-22T10:00:00Z')
        before = copy.deepcopy((previous, self.menu))
        observed = []
        result, _ = self.service(
            translate=lambda menu, *args, **kwargs: (observed.append(menu) or self.cache),
            publisher=lambda menu, *args, **kwargs: observed.append(menu),
        ).refresh(previous, self.cache, {})
        self.assertEqual([day['date'] for day in result['days']], ['2026-09-21', '2026-09-22'])
        self.assertEqual(result['days'][0], previous['days'][0])
        self.assertEqual(result['days'][1], self.menu['days'][0])
        self.assertEqual(result['days'][1]['meals'][0]['prices']['student'], 400)
        self.assertEqual(result['source'], self.menu['source'])
        self.assertEqual(observed, [result, result])
        self.assertEqual((previous, self.menu), before)

    def test_retained_dates_cannot_make_expired_new_source_pass_coverage_guard(self):
        from scripts.update_menu import require_current_coverage
        previous = copy.deepcopy(self.menu)
        future = parse_menu(page(date='25.09.2026'))
        previous['days'] += future['days']
        previous['coverage']['end'] = '2026-09-25'
        with self.assertRaisesRegex(ValueError, 'only past menus'):
            self.service(coverage_guard=lambda menu: require_current_coverage(
                menu, today='2026-09-22')).refresh(previous, self.cache, {})
        self.assertEqual(self.events, ['source'])

    def test_collection_metadata_only_keeps_published_menu_and_runs_translation(self):
        previous = copy.deepcopy(self.menu)
        for changes in ({'fetched_at': '2026-09-21T11:00:00Z'}, {'sha256': 'b' * 64},
                        {'fetched_at': '2026-09-21T12:00:00Z', 'sha256': 'c' * 64}):
            with self.subTest(changes=changes):
                self.events.clear()
                self.menu = copy.deepcopy(previous)
                self.menu['source'].update(changes)
                before = copy.deepcopy((previous, self.menu))
                candidate = {'schema_version': 1, 'entries': {'new': 'translation'}}
                observed = []
                result = self.service(
                    translate=lambda menu, *args, **kwargs: observed.append(menu) or candidate,
                    publisher=lambda menu, cache, **kwargs: observed.append((menu, cache)),
                ).refresh(previous, self.cache, {})
                self.assertEqual(result, (previous, candidate))
                self.assertEqual(observed, [previous, (previous, candidate)])
                self.assertIsNot(result[0], previous)
                self.assertEqual((previous, self.menu), before)

    def test_semantic_changes_keep_the_new_source_including_raw_price_provenance(self):
        previous = copy.deepcopy(self.menu)
        variants = [
            page(meal(name='New dish')),
            page().replace('Aufgang C', 'Aufgang B'),
            page().replace('Reis</div>', 'Kartoffeln</div>'),
            page().replace('Weizen', 'Dinkel'),
            page().replace('S: 3,50', 'S: 4,50'),
            page().replace('S: 3,50', 'S: 3.50 €'),
        ]
        for html in variants:
            with self.subTest(html=html):
                self.menu = parse_menu(html, '2026-09-21T11:00:00Z')
                result, _ = self.service().refresh(previous, self.cache, {})
                self.assertEqual(result, self.menu)

    def test_source_observation_follows_validation_and_precedes_retention_and_publication(self):
        previous = copy.deepcopy(self.menu)
        self.menu['source']['fetched_at'] = '2026-09-21T11:00:00Z'
        fresh = copy.deepcopy(self.menu)
        observed = []
        result, _ = self.service(
            on_source_checked=lambda menu: observed.append(copy.deepcopy(menu)),
            menu_transform=lambda menu: self.record('retention', menu),
        ).refresh(previous, self.cache, {})
        self.assertEqual(observed, [fresh])
        self.assertEqual(result, previous)
        self.assertEqual(self.events, ['source', 'coverage_guard', 'retention', 'translate', 'validator', 'publisher'])
        for boundary in ('source', 'coverage_guard'):
            with self.subTest(boundary=boundary):
                observed.clear()
                def fail(*args):
                    raise ValueError('source not accepted')
                with self.assertRaisesRegex(ValueError, 'source not accepted'):
                    self.service(**{boundary: fail}, on_source_checked=observed.append).refresh(previous, self.cache, {})
                self.assertEqual(observed, [])

    def test_retention_changes_are_compared_after_transform(self):
        previous = copy.deepcopy(self.menu)
        tomorrow = parse_menu(page(date='22.09.2026'), '2026-09-21T10:00:00Z')
        previous['days'] += tomorrow['days']
        previous['coverage']['end'] = '2026-09-22'
        self.menu = copy.deepcopy(previous)
        self.menu['source']['fetched_at'] = '2026-09-21T11:00:00Z'
        def prune(menu):
            value = copy.deepcopy(menu)
            value['days'] = value['days'][1:]
            value['coverage']['start'] = '2026-09-22'
            return value
        result, _ = self.service(menu_transform=prune).refresh(previous, self.cache, {})
        self.assertEqual(result, prune(self.menu))


if __name__ == '__main__':
    unittest.main()
