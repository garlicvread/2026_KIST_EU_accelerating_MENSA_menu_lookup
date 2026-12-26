"""Pages 빌드에서 자를란트 공휴일과 Saarbrücken 멘자 안내를 평일별로 정리합니다."""

from datetime import date, datetime, timedelta
from http.client import HTTPException
import json
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from mensa.closure_notices import parse_closures
from scripts.menu_source import fetch_html


OVERRIDES = Path(__file__).resolve().parents[1] / 'data/calendar-overrides.json'
HOLIDAY_NAMES = {
    'Neujahr': ('신정', 'New Year’s Day'),
    'Karfreitag': ('성금요일', 'Good Friday'),
    'Ostermontag': ('부활절 월요일', 'Easter Monday'),
    'Erster Mai': ('노동절', 'Labour Day'),
    'Christi Himmelfahrt': ('예수 승천일', 'Ascension Day'),
    'Pfingstmontag': ('성령 강림절 월요일', 'Whit Monday'),
    'Fronleichnam': ('성체 축일', 'Corpus Christi'),
    'Mariä Himmelfahrt': ('성모 승천일', 'Assumption Day'),
    'Tag der Deutschen Einheit': ('독일 통일의 날', 'German Unity Day'),
    'Allerheiligen': ('모든 성인 대축일', 'All Saints’ Day'),
    'Erster Weihnachtstag': ('성탄절', 'Christmas Day'),
    'Zweiter Weihnachtstag': ('성탄절 둘째 날', 'Second Day of Christmas'),
    'Reformationstag': ('종교개혁 기념일', 'Reformation Day'),
}
CLOSURES = {
    'christmas': {'ko': '성탄절 휴무', 'en': 'Christmas break', 'de': 'Weihnachtsferien'},
    'renovation': {'ko': '시설 보수 휴무', 'en': 'Closed for renovation', 'de': 'Renovierungsarbeiten'},
    'break': {'ko': '방학 휴무', 'en': 'Holiday break', 'de': 'Ferienpause'},
    'special': {'ko': '임시 휴무', 'en': 'Special closure', 'de': 'Sonderschließung'},
}


def _apply_overrides(days, entries):
    """검토한 평일 예외만 추가합니다. 출처 주소는 저장소에만 남깁니다."""
    if not isinstance(entries, list):
        raise ValueError('Expected a list of calendar exceptions')
    seen = set()
    for item in entries:
        if not isinstance(item, dict) or set(item) != {'date', 'type', 'source', 'name'}:
            raise ValueError('Invalid calendar exception fields')
        key, kind, source, names = item['date'], item['type'], item['source'], item['name']
        if not isinstance(key, str) or kind not in ('holiday', 'closure') or not isinstance(source, str):
            raise ValueError('Invalid calendar exception')
        day = date.fromisoformat(key)
        url = urlsplit(source)
        if (day.isoformat() != key or day.weekday() >= 5 or (key, kind) in seen or
                url.scheme != 'https' or not url.hostname or url.username is not None or
                any(ch.isspace() for ch in source) or not isinstance(names, dict) or
                set(names) != {'de', 'en', 'ko'} or
                not all(isinstance(name, str) and 0 < len(name.strip()) <= 100 for name in names.values())):
            raise ValueError(f'Invalid or duplicate calendar exception on {key}')
        seen.add((key, kind))
        days.setdefault(key, {})[kind] = names


def build_calendar(holidays: dict, overrides: list, html: str | None) -> dict:
    """공휴일과 종일 휴무를 독립적으로 기록하며 공지 원문을 브라우저에 전달하지 않습니다."""
    days = {}
    for day, name in holidays.items():
        if day.weekday() < 5:
            ko, en = HOLIDAY_NAMES.get(name, (name, name))
            days[day.isoformat()] = {'holiday': {'ko': ko, 'en': en, 'de': name}}
    _apply_overrides(days, overrides)
    try:
        notices = parse_closures(html or '', check_source=True)
    except ValueError:
        return {'source': 'unavailable', 'days': days}
    for notice in notices:
        first, last = date.fromisoformat(notice['start']), date.fromisoformat(notice['end'])
        if (last - first).days >= 366:
            continue
        for offset in range((last - first).days + 1):
            day = first + timedelta(days=offset)
            if day.weekday() < 5:
                days.setdefault(day.isoformat(), {})['closure'] = CLOSURES[notice['reason']]
    return {'source': 'ok', 'days': days}


def collect_calendar(year=None):
    """Pages 전용 의존성으로 연말 전후와 지난 식단에 필요한 세 해의 공휴일을 읽습니다."""
    import holidays

    if year is None:
        year = datetime.now(ZoneInfo('Europe/Berlin')).year
    dates = holidays.country_holidays('DE', subdiv='SL', language='de', years=range(year - 1, year + 2))
    overrides = json.loads(OVERRIDES.read_text(encoding='utf-8'))
    try:
        html = fetch_html()
    except (OSError, ValueError, HTTPException):
        html = None
    return build_calendar(dates, overrides, html)
