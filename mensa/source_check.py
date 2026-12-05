"""실제로 검증한 마지막 원본의 출처를 공개 release와 분리하여 비공개 상태에 보관합니다."""

from copy import deepcopy
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from mensa.maintenance import ensure_capacity
from mensa.menu_contract import SOURCE_URL


MAX_STATE_BYTES = 4096


def _validate(value):
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'source', 'coverage'}
            or type(value['schema_version']) is not int or value['schema_version'] != 1):
        raise ValueError('Invalid source check state')
    source = value['source']
    if (not isinstance(source, dict) or set(source) != {'url', 'fetched_at', 'sha256'}
            or source['url'] != SOURCE_URL or not isinstance(source['fetched_at'], str)
            or not isinstance(source['sha256'], str) or re.fullmatch(r'[0-9a-f]{64}', source['sha256']) is None):
        raise ValueError('Invalid source check provenance')
    checked_at = datetime.fromisoformat(source['fetched_at'].replace('Z', '+00:00'))
    if checked_at.tzinfo is None or checked_at.utcoffset() is None:
        raise ValueError('Source check timestamp must be aware')
    coverage = value['coverage']
    if not isinstance(coverage, dict) or set(coverage) != {'start', 'end'}:
        raise ValueError('Invalid source check coverage')
    for day in coverage.values():
        if (not isinstance(day, str) or re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) is None
                or date.fromisoformat(day).isoformat() != day):
            raise ValueError('Invalid source check date')
    if coverage['start'] > coverage['end']:
        raise ValueError('Invalid source check coverage order')
    return value


def _regular(path):
    try:
        directory = path.parent.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(directory.st_mode) or directory.st_mode & 0o077:
        raise ValueError('Source check state requires a private directory')
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        raise ValueError('Source check state must be a private regular file')
    if info.st_size > MAX_STATE_BYTES:
        raise ValueError('Source check state exceeds its byte limit')
    return True


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate source check state key')
        result[key] = value
    return result


def load_source_check(path):
    """검증한 원본 확인 기록을 반환하며, 파일이 없으면 쓰기 없이 None을 반환합니다."""
    path = Path(path)
    if not _regular(path):
        return None
    return _validate(json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_unique))


def record_source_check(config, menu):
    """worker.lock 아래 검증·coverage 검사를 통과한 실제 원본 관찰을 원자적으로 교체합니다.

    공개 성공을 뜻하지 않으며, 재게시·번역 작업·실패한 원본 확인에서는 호출하지 않습니다.
    """
    value = _validate({'schema_version': 1, 'source': deepcopy(menu['source']),
                       'coverage': deepcopy(menu['coverage'])})
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')
    if len(payload) > MAX_STATE_BYTES:
        raise ValueError('Source check state exceeds its byte limit')
    path = config.paths.state_dir / 'source-check.json'
    _regular(path)
    ensure_capacity(config, additional_bytes=len(payload))
    descriptor, temporary = tempfile.mkstemp(prefix='.source-check-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return value
