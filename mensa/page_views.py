"""맥 수집기가 멘자 경로의 Cloudflare 일별 조회수만 Pages에 전달합니다."""

from datetime import date, datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import urllib.request

from mensa.schedule import BERLIN

DAY = timedelta(days=1)
MAX_COUNT = 2**53 - 1


def _count(value):
    return type(value) is int and 0 <= value <= MAX_COUNT


def public_json(views):
    """공개 가능한 날짜와 세 집계값만 정규화합니다. 임의 문자열은 HTML에 넣지 않습니다."""
    if not isinstance(views, dict) or set(views) != {'date', 'today', 'yesterday', 'total'}:
        raise ValueError('Invalid page views')
    stamp = views['date']
    yesterday = views['yesterday']
    if (not isinstance(stamp, str) or date.fromisoformat(stamp).isoformat() != stamp or
            not _count(views['today']) or not _count(views['total']) or
            (yesterday is not None and not _count(yesterday)) or
            views['total'] < views['today'] + (yesterday or 0)):
        raise ValueError('Invalid page views')
    return json.dumps(views, separators=(',', ':'), sort_keys=True)


def _graphql(token, query, variables):
    body = json.dumps({'query': query, 'variables': variables}).encode()
    request = urllib.request.Request('https://api.cloudflare.com/client/v4/graphql', data=body,
                                     headers={'Content-Type': 'application/json'})
    request.add_unredirected_header('Authorization', 'Bearer ' + token)
    with urllib.request.urlopen(request, timeout=12) as response:
        return json.loads(response.read(128 * 1024))


def _midnight(day):
    return datetime.combine(day, time.min, BERLIN).astimezone(timezone.utc)


def _utc(value):
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _target(repository):
    owner, name = repository.split('/')
    return f'{owner.lower()}.github.io', f'/{name}/'


def fetch_days(token, account, site, repository, dates, now):
    """독일 자정 경계를 UTC로 변환해 한 요청에서 날짜별 조회수를 각각 받습니다."""
    host, path = _target(repository)
    variables = {'account': account}
    params = ['$account: string!']
    fields = []
    for i, day in enumerate(dates):
        key = f'd{i}'
        params.append(f'${key}: AccountRumPageloadEventsAdaptiveGroupsFilter_InputObject!')
        fields.append(f'{key}: rumPageloadEventsAdaptiveGroups(limit:1, filter:${key}) {{count}}')
        variables[key] = {
            'siteTag': site, 'bot': 0, 'requestHost': host, 'requestPath_in': [path, path + 'index.html'],
            'datetime_geq': _utc(_midnight(day)), 'datetime_lt': _utc(min(now, _midnight(day + DAY))),
        }
    query = ('query(' + ','.join(params) + '){viewer{accounts(filter:{accountTag:$account}){'
             + ' '.join(fields) + '}}}')
    result = _graphql(token, query, variables)
    if result.get('errors'):
        raise ValueError('Analytics query failed')
    accounts = result['data']['viewer']['accounts']
    if not isinstance(accounts, list) or len(accounts) != 1:
        raise ValueError('Missing analytics account')
    daily = {}
    for i, day in enumerate(dates):
        rows = accounts[0][f'd{i}']
        if not isinstance(rows, list) or len(rows) > 1:
            raise ValueError('Invalid analytics result')
        count = rows[0]['count'] if rows else 0
        if not _count(count):
            raise ValueError('Invalid page view count')
        daily[str(day)] = count
    return daily


def _private(path, kind):
    mode = path.lstat().st_mode
    if not kind(mode) or mode & 0o077:
        raise ValueError('Private analytics storage required')


def _settings(path):
    _private(path, stat.S_ISREG)
    values = dict(line.split('=', 1) for line in path.read_text().splitlines()
                  if line and not line.startswith('#'))
    token, account, site = (values['MENSA_CF_' + name] for name in ('TOKEN', 'ACCOUNT', 'SITE'))
    if (not re.fullmatch(r'[A-Za-z0-9_-]{32,200}', token) or
            not all(re.fullmatch(r'[a-f0-9]{32}', value) for value in (account, site))):
        raise ValueError('Invalid analytics configuration')
    return token, account, site, date.fromisoformat(values['MENSA_CF_START'])


def _save(path, state):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(state, out, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _gh(config, *args):
    return subprocess.run(['gh', *args, '--repo', config.deployment.repository],
                          cwd=config.paths.checkout_dir, check=True, capture_output=True,
                          text=True, timeout=20).stdout


def _live(repository, payload):
    host, path = _target(repository)
    request = urllib.request.Request(f'https://{host}{path}', headers={'Cache-Control': 'no-cache'})
    with urllib.request.urlopen(request, timeout=10) as page:
        return f"data-views='{payload}'".encode() in page.read(1024 * 1024)


def _publish(config, views):
    """실제 게시본과 다르면 식단 배포가 진행 중인지 먼저 확인하고, 다음 실행에서 재검사합니다."""
    payload = public_json(views)
    if _live(config.deployment.repository, payload):
        return True
    workflow = config.deployment.workflow
    runs = json.loads(_gh(config, 'run', 'list', '--workflow', workflow,
                          '--branch', 'main', '--limit', '5', '--json', 'status'))
    if not any(run['status'] != 'completed' for run in runs):
        _gh(config, 'variable', 'set', 'MENSA_PAGE_VIEWS', '--body', payload)
        _gh(config, 'workflow', 'run', workflow, '--ref', 'main')
    return False


def _update(config, now, folder):
    repository = config.deployment.repository
    token, account, site, start = _settings(folder / 'cloudflare.env')
    today = now.astimezone(BERLIN).date()
    if today < start:
        raise ValueError('Tracking has not started')
    path = folder / 'daily.json'
    identity = [repository, site, str(start)]
    state = {'source': identity, 'days': {}, 'confirmed': None}
    if path.exists():
        _private(path, stat.S_ISREG)
        state = json.loads(path.read_text())
    daily = state['days']
    if state['source'] != identity or not isinstance(daily, dict) or not all(_count(n) for n in daily.values()):
        raise ValueError('Analytics state mismatch')
    last = date.fromisoformat(max(daily)) if daily else start
    if last > today or any(key != str(start + i * DAY) for i, key in enumerate(sorted(daily))):
        raise ValueError('Inconsistent analytics dates')
    # 지난 실행일과 그 전날을 다시 집계해 자정 직전 수집 지연과 맥 절전 기간을 반영합니다.
    first = max(start, last - DAY)
    while first <= today:
        days = [first + i * DAY for i in range(min(7, (today - first).days + 1))]
        daily.update(fetch_days(token, account, site, repository, days, now))
        first = days[-1] + DAY
        if first <= today:
            _save(path, state)
    views = {'date': str(today), 'today': daily[str(today)], 'yesterday': daily.get(str(today - DAY)),
             'total': sum(daily.values())}
    # 식단의 과거 배포본이 복원된 경우에도 다음 정기 확인에서 집계를 복구합니다.
    if views == state['confirmed'] and 0 <= now.timestamp() - state.get('checked_at', 0) < 3600:
        return 'current'
    state['confirmed'] = None
    _save(path, state)
    if _publish(config, views):
        state['confirmed'] = views
        state['checked_at'] = now.timestamp()
        _save(path, state)
        return 'current'
    return 'pending'


def refresh(config, now):
    """설정을 둔 맥에서만 실행합니다. 통계 장애와 인증 정보는 식단 작업 결과에 섞지 않습니다."""
    from mensa.queue import exclusive_lock

    try:
        folder = config.paths.state_dir / 'analytics'
        if not folder.exists() or config.deployment is None:
            return None
        _private(folder, stat.S_ISDIR)
        with exclusive_lock(config.paths.state_dir / 'worker.lock'):
            return _update(config, now, folder)
    except Exception:
        # 외부 오류 메시지나 인증 설정을 로그에 싣지 않습니다. 다음 주기에 다시 시도합니다.
        return 'unavailable'
