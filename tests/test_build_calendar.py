from datetime import date
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import build_calendar as calendar


SOURCE = 'https://www.stw-saarland.de/gastro/mensa-saarbruecken/'
PAGE = f'<link rel="canonical" href="{SOURCE}">'
HOLIDAYS = {date(2027, 1, 1): 'Neujahr', date(2026, 12, 26): 'Zweiter Weihnachtstag'}
EXCEPTION = {
    'date': '2027-01-04', 'type': 'holiday', 'source': 'https://example.org/announcement',
    'name': {'ko': '임시 공휴일', 'en': 'Special holiday', 'de': 'Sonderfeiertag'},
}


class CalendarTests(unittest.TestCase):
    def test_official_closure_and_holiday_overlap_without_inventing_other_closures(self):
        html = PAGE + ('<aside id="infoleiste-general">Liebe Gäste, unsere Mensen sind vom '
                       '23.12.2026 bis zum 03.01.2027 wegen der Weihnachtsferien geschlossen.</aside>')
        result = calendar.build_calendar(HOLIDAYS, [], html)
        self.assertEqual(result['source'], 'ok')
        days = result['days']
        self.assertEqual(days['2026-12-23']['closure']['ko'], '성탄절 휴무')
        self.assertEqual(days['2027-01-01']['holiday']['en'], 'New Year’s Day')
        self.assertEqual(days['2027-01-01']['closure']['de'], 'Weihnachtsferien')
        self.assertNotIn('holiday', days['2026-12-31'])
        self.assertNotIn('2027-01-04', days)
        self.assertTrue(all(date.fromisoformat(day).weekday() < 5 for day in days))

    def test_exceptions_are_reviewed_data_and_can_coexist(self):
        closure = {**EXCEPTION, 'type': 'closure', 'name': {'ko':'시설 보수', 'en':'Repairs', 'de':'Reparaturen'}}
        result = calendar.build_calendar({}, [EXCEPTION, closure], PAGE)
        self.assertEqual(result['days']['2027-01-04'], {'holiday': EXCEPTION['name'], 'closure': closure['name']})
        self.assertNotIn(EXCEPTION['source'], json.dumps(result))
        self.assertEqual(calendar.build_calendar({}, [], PAGE)['days'], {})

    def test_bad_dates_incomplete_names_duplicates_and_nonpublic_sources_fail_the_build(self):
        for bad in ({'date':'2027-02-29'}, {'date':'20270104'}, {'date':'2027-01-03'},
                    {'type':'school'}, {'name':{'ko':'임시'}}, {'source':'file:///path'},
                    {'source':'https://user:password@example.org'}, {'source':'https://'}, {'extra': 'ignored'}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                calendar.build_calendar({}, [{**EXCEPTION, **bad}], PAGE)
        with self.assertRaises(ValueError):
            calendar.build_calendar({}, [EXCEPTION, EXCEPTION], PAGE)

    def test_source_errors_do_not_hide_holidays_or_misclassify_missing_data(self):
        for html in (None, '<html>Not available</html>', PAGE + '<aside id="infoleiste-general">Liebe Gäste,'):
            result = calendar.build_calendar(HOLIDAYS, [EXCEPTION], html)
            self.assertEqual(result['source'], 'unavailable')
            self.assertEqual(result['days']['2027-01-01']['holiday']['ko'], '신정')
            self.assertEqual(result['days']['2027-01-04']['holiday'], EXCEPTION['name'])
        empty = PAGE + 'Für die nächsten 2 Wochen liegen keine Daten vor.'
        self.assertEqual(calendar.build_calendar({}, [], empty), {'source':'ok', 'days':{}})

    def test_future_one_off_names_survive_and_implausible_ranges_are_ignored(self):
        html = PAGE + '<aside id="infoleiste-general">Alle Mensen sind vom 01.01.2026 bis 31.12.9999 geschlossen.</aside>'
        days = calendar.build_calendar({date(2027, 1, 8): 'Sondertag'}, [], html)['days']
        self.assertEqual(list(days), ['2027-01-08'])
        self.assertEqual(days['2027-01-08']['holiday']['ko'], 'Sondertag')

    def test_config_is_valid(self):
        calendar.build_calendar({}, json.loads(Path(calendar.OVERRIDES).read_text()), PAGE)

    @unittest.skipUnless(importlib.util.find_spec('holidays'), 'Pages build dependency')
    def test_saarland_holidays_exclude_bank_only_days_and_include_real_one_off(self):
        with patch.object(calendar, 'fetch_html', side_effect=ValueError('offline')):
            days = calendar.collect_calendar(2027)['days']
            self.assertEqual(calendar.collect_calendar(2017)['days']['2017-10-31']['holiday']['de'], 'Reformationstag')
        self.assertEqual(days['2027-05-27']['holiday']['de'], 'Fronleichnam')
        self.assertEqual(days['2027-11-01']['holiday']['de'], 'Allerheiligen')
        self.assertIn('2026-12-25', days)
        self.assertIn('2028-04-14', days)
        for day in ('2027-03-08', '2027-12-24', '2027-12-31'):
            self.assertNotIn(day, days)
