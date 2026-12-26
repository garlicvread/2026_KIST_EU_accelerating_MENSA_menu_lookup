"""번역할 때만 전용 Python에서 MLX를 실행합니다. 부모와 자식이 로컬 소켓 한 쌍을 공유합니다."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess

from mensa.errors import GenerationError
from mensa.generation import MAX_RESPONSE_BYTES


def _response(stream):
    try:
        line = stream.readline(MAX_RESPONSE_BYTES + 1)
        if len(line) > MAX_RESPONSE_BYTES:
            # 항목별 크기 오류를 건너뛰어도 다음 요청은 다음 응답에서 시작해야 합니다.
            while line and not line.endswith(b'\n'):
                line = stream.readline(MAX_RESPONSE_BYTES + 1)
            raise GenerationError('response_too_large')
    except TimeoutError:
        raise GenerationError('timeout') from None
    except OSError:
        raise GenerationError('network') from None
    if not line:
        raise GenerationError('model_process_exited')
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        raise GenerationError('invalid_json') from None
    if not isinstance(value, dict):
        raise GenerationError('invalid_envelope')
    return value


@contextmanager
def glimmer_session(settings, log, startup_timeout, launch, stop):
    """가중치 확인과 모델 준비가 끝난 뒤 생성 함수를 빌려 주고 종료 시 프로세스 그룹을 정리합니다."""
    env = {k: os.environ[k] for k in ('HOME', 'PATH', 'TMPDIR', 'LANG') if k in os.environ}
    env.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', TOKENIZERS_PARALLELISM='false')
    worker = Path(__file__).with_name('glimmer_worker.py')
    for attempt in range(settings.startup_restarts + 1):
        parent, child = socket.socketpair()
        with parent, child, parent.makefile('rb') as responses:
            try:
                process = launch([str(settings.binary), '-I', '-B', str(worker),
                                  str(settings.models_dir), settings.revision, str(child.fileno())],
                                 env=env, pass_fds=(child.fileno(),), stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=log, start_new_session=True)
            except OSError:
                raise GenerationError('invalid_config') from None
            try:
                child.close()
                parent.settimeout(startup_timeout)
                try:
                    ready = _response(responses)
                except GenerationError as error:
                    if error.code in ('timeout', 'model_process_exited') and attempt < settings.startup_restarts:
                        continue
                    raise
                if ready != {'ready': settings.revision}:
                    raise GenerationError('invalid_config')
                parent.settimeout(180)

                def generate(messages):
                    try:
                        parent.sendall(json.dumps(messages, ensure_ascii=False).encode() + b'\n')
                    except OSError:
                        raise GenerationError('network') from None
                    answer = _response(responses).get('content')
                    if not isinstance(answer, str):
                        raise GenerationError('incomplete_generation')
                    return answer

                yield generate
                return
            finally:
                stop(process)
