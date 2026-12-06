"""Drive 게시본의 Pages 배포 요청을 수집과 별도로 복구합니다.

호출자는 worker.lock을 보유하고 검증한 현재 Drive release ID를 전달합니다.
요청 전에 outbox를 저장하고, 응답 유실 뒤에는 같은 release의 실행을 먼저 찾습니다.
최신 Drive 대상은 이전 요청을 대체할 수 있습니다. workflow는 요청 ID와 다운로드한
ID가 다르면 배포하지 않아야 합니다. 같은 릴리스의 완료된 요청은 이 outbox에서
생략하며, 워크플로는 캐시된 공개 pointer를 배포 완료의 근거로 사용하지 않습니다.
workflow의 "Superseded data request" 단계는 대체된 요청에서만 성공하는 명시적 결과 표식입니다.
"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from mensa.config import WorkerConfig


SUPERSEDED_STEP = 'Superseded data request'


def _release(value):
    if not isinstance(value, str) or re.fullmatch(r'[0-9a-f]{64}', value) is None:
        raise ValueError('Invalid Pages deployment release ID')


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError('Invalid Pages deployment timestamp')
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('Pages deployment timestamps must include a timezone')
    return parsed


def _regular(path):
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError('Pages deployment state must be a regular file')
    except FileNotFoundError:
        pass


def _validate(state):
    keys = {'schema_version', 'repository', 'workflow', 'desired_release_id', 'completed_release_id', 'pending'}
    if (not isinstance(state, dict) or set(state) != keys or
            type(state['schema_version']) is not int or state['schema_version'] != 1 or
            not all(isinstance(state[key], str) and state[key] for key in ('repository', 'workflow'))):
        raise ValueError('Invalid Pages deployment state')
    for key in ('desired_release_id', 'completed_release_id'):
        if state[key] is not None:
            _release(state[key])
    pending = state['pending']
    if pending is not None:
        if (not isinstance(pending, dict) or set(pending) != {
                'release_id', 'run_id', 'requested_at', 'attempts', 'next_attempt_at', 'last_error'}):
            raise ValueError('Invalid pending Pages deployment')
        _release(pending['release_id'])
        if pending['run_id'] is not None and (type(pending['run_id']) is not int or pending['run_id'] <= 0):
            raise ValueError('Invalid Pages deployment run ID')
        if type(pending['attempts']) is not int or pending['attempts'] < 0:
            raise ValueError('Invalid Pages deployment attempts')
        for key in ('requested_at', 'next_attempt_at'):
            if pending[key] is not None:
                _timestamp(pending[key])
        if pending['last_error'] is not None and not isinstance(pending['last_error'], str):
            raise ValueError('Invalid Pages deployment error')
    return state


def load_deployment_state(path):
    """상태 조회는 파일이나 원격 실행을 만들지 않으며 손상된 기록을 초기화하지 않습니다."""
    path = Path(path)
    _regular(path)
    try:
        return _validate(json.loads(path.read_text(encoding='utf-8')))
    except FileNotFoundError:
        return None


def _save(path, state):
    _validate(state)
    _regular(path)
    descriptor, temporary = tempfile.mkstemp(prefix='.pages-deployment-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(state, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


class PagesDeployment:
    def __init__(self, config, *, gh=None):
        if (not isinstance(config, WorkerConfig) or config.publication.mode != 'drive' or
                config.deployment is None):
            raise ValueError('Pages deployment requires explicit Drive deployment settings')
        if gh is not None and not callable(gh):
            raise TypeError('gh must be a repository-bound command callable')
        self._settings = config.deployment
        self._path = config.paths.state_dir / 'pages-deployment.json'
        self._checkout = config.paths.checkout_dir
        self._gh = self._command if gh is None else gh

    def _command(self, *args):
        result = subprocess.run(['gh', *args, '--repo', self._settings.repository],
            cwd=self._checkout, capture_output=True, text=True, check=True, timeout=60)
        return result.stdout

    def _find_run(self, pending):
        title = f"Deploy menu {pending['release_id']}"
        if pending['run_id'] is not None:
            run = json.loads(self._gh('run', 'view', str(pending['run_id']),
                '--json', 'databaseId,displayTitle,status,conclusion'))
            if run['displayTitle'] != title:
                raise ValueError('Pages run does not match the requested release')
            return run
        if pending['requested_at'] is None:
            return None
        runs = json.loads(self._gh('run', 'list', '--workflow', self._settings.workflow,
            '--branch', 'main', '--event', 'workflow_dispatch', '--limit', '50',
            '--json', 'databaseId,displayTitle,status,conclusion,createdAt'))
        earliest = _timestamp(pending['requested_at']).replace(microsecond=0)
        return next((run for run in runs if run['displayTitle'] == title and
                     _timestamp(run['createdAt']) >= earliest), None)

    def _completed_outcome(self, run_id, release_id):
        run = json.loads(self._gh('run', 'view', str(run_id),
            '--json', 'databaseId,displayTitle,status,conclusion,jobs'))
        if (run['displayTitle'] != f'Deploy menu {release_id}' or
                run['status'] != 'completed' or run['conclusion'] != 'success'):
            raise ValueError('Pages deployment completion changed during lookup')
        markers = [step for job in run['jobs'] for step in job['steps'] if step['name'] == SUPERSEDED_STEP]
        if len(markers) != 1 or markers[0]['conclusion'] not in {'success', 'skipped'}:
            raise ValueError('Pages workflow is missing its supersession result')
        return 'superseded' if markers[0]['conclusion'] == 'success' else 'completed'

    def run(self, now, release_id):
        """관찰한 Drive 대상의 배포 한 단계를 처리하고 수집과 독립된 상태를 반환합니다."""
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError('Pages deployment requires an aware datetime')
        now = now.astimezone(timezone.utc)
        if release_id is not None:
            _release(release_id)
        state = load_deployment_state(self._path)
        if state is None:
            state = {'schema_version': 1, 'repository': self._settings.repository,
                'workflow': self._settings.workflow, 'desired_release_id': None,
                'completed_release_id': None, 'pending': None}
        if (state['repository'], state['workflow']) != (self._settings.repository, self._settings.workflow):
            raise ValueError('Pages deployment destination changed; preserve the previous outbox for inspection')
        if release_id is not None:
            state['desired_release_id'] = release_id
        desired = state['desired_release_id']
        if desired is None or (desired == state['completed_release_id'] and state['pending'] is None):
            return {'status': 'idle', 'release_id': desired}
        pending = state['pending']
        if pending is None or pending['release_id'] != desired:
            pending = {'release_id': desired, 'run_id': None, 'requested_at': None,
                       'attempts': 0, 'next_attempt_at': None, 'last_error': None}
            state['pending'] = pending
            _save(self._path, state)
        result = {'release_id': desired}
        if pending['next_attempt_at'] is not None and _timestamp(pending['next_attempt_at']) > now:
            return {'status': 'waiting', 'retry_at': pending['next_attempt_at'], **result}
        try:
            run = self._find_run(pending)
        except Exception:
            return self._failed(state, now, 'Pages deployment lookup failed')
        if run is not None:
            pending['run_id'] = run['databaseId']
            result['run_id'] = run['databaseId']
            if run['status'] == 'completed' and run['conclusion'] == 'success':
                try:
                    outcome = self._completed_outcome(run['databaseId'], desired)
                except Exception:
                    return self._failed(state, now, 'Pages deployment completion could not be verified')
                if outcome == 'superseded':
                    pending.update(run_id=None, requested_at=None, last_error=None,
                                   next_attempt_at=(now + timedelta(minutes=15)).isoformat())
                    _save(self._path, state)
                    return {'status': 'superseded', **result}
                state.update(completed_release_id=desired, pending=None)
                _save(self._path, state)
                return {'status': 'completed', **result}
            if run['status'] != 'completed':
                pending.update(last_error=None, next_attempt_at=None)
                _save(self._path, state)
                return {'status': 'waiting', **result}
        elif pending['requested_at'] is not None and now - _timestamp(pending['requested_at']) < timedelta(minutes=30):
            return {'status': 'waiting', **result}
        # 실패한 실행은 현재 main으로 새 요청합니다. 원래 코드에 고정된 rerun은 코드 수정이나
        # 만료된 artifact를 복구하지 못할 수 있습니다. gh 오류·자격 증명은 상태에 복사하지 않습니다.
        pending.update(run_id=None, requested_at=now.isoformat(), attempts=pending['attempts'] + 1,
                       next_attempt_at=(now + timedelta(minutes=15)).isoformat(), last_error=None)
        result.pop('run_id', None)
        _save(self._path, state)
        try:
            self._gh('workflow', 'run', self._settings.workflow, '--ref', 'main', '-f', f'release_id={desired}')
        except Exception:
            return self._failed(state, now, 'Pages deployment request failed')
        return {'status': 'requested', **result}

    def _failed(self, state, now, reason):
        pending = state['pending']
        delay = min(360, 15 * 2 ** min(max(pending['attempts'] - 1, 0), 5))
        pending.update(last_error=reason, next_attempt_at=(now + timedelta(minutes=delay)).isoformat())
        _save(self._path, state)
        return {'status': 'failed', 'release_id': pending['release_id'], 'reason': reason,
                'retry_at': pending['next_attempt_at']}
