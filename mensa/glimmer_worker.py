"""MLX 전용 가상 환경에서 실행합니다. 모델은 한 번 열고 최종 응답만 부모에게 돌려줍니다."""

import hashlib
import json
from pathlib import Path
import re
import socket
import sys


def model_revision(folder):
    """가중치와 실행에 사용하는 설정·토크나이저 파일을 함께 식별합니다."""
    files = sorted(entry for entry in folder.iterdir()
                   if entry.suffix in ('.safetensors', '.json', '.jinja'))
    if not any(entry.suffix == '.safetensors' for entry in files):
        raise ValueError('Missing local MLX weights')
    digest = hashlib.sha256()
    for entry in files:
        digest.update(entry.name.encode('utf-8') + b'\0')
        with entry.open('rb') as stream:
            digest.update(hashlib.file_digest(stream, 'sha256').digest())
    return 'sha256:' + digest.hexdigest()


def final_answer(tokenizer, result):
    """중간 채널 또는 토큰 한도에서 끝난 응답은 사용하지 않습니다."""
    if result.finish_reason != 'stop' or not result.token_ids:
        return None
    raw = tokenizer.decode(result.token_ids, skip_special_tokens=False)
    match = re.search(r'(?:^|<\|eom\|><\|start\|>assistant)\s*to=user<\|message\|>'
                      r'((?:(?!<\|).)+)<\|eot\|>\Z', raw, re.S)
    return (match.group(1).strip() or None) if match else None


def serve(folder, expected, channel):
    try:
        revision = model_revision(folder)
        if revision != expected:
            raise ValueError('Unexpected model revision')
        from mlx_vlm import generate, load
        model, processor = load(str(folder), trust_remote_code=False)
    except (ValueError, ImportError, OSError):
        channel.sendall(b'{"error":"invalid_config"}\n')
        return
    if model.config.model_type != 'muse_glimmer':
        channel.sendall(b'{"error":"invalid_config"}\n')
        return
    tokenizer = processor.tokenizer
    channel.sendall(json.dumps({'ready': revision}).encode() + b'\n')
    with channel.makefile('rb') as requests:
        for line in requests:
            prompt = tokenizer.apply_chat_template(json.loads(line), tokenize=False,
                                                   add_generation_prompt=True, reasoning_effort='low')
            result = generate(model, processor, prompt=prompt, temperature=0.0,
                              max_tokens=4096, verbose=False)
            content = final_answer(tokenizer, result)
            channel.sendall(json.dumps({'content': content}, ensure_ascii=False).encode() + b'\n')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--revision':
        print(model_revision(Path(sys.argv[2])))
    else:
        with socket.socket(fileno=int(sys.argv[3])) as channel:
            try:
                serve(Path(sys.argv[1]), sys.argv[2], channel)
            except Exception as error:
                # 모델의 응답, 프롬프트, 환경값을 오류 로그에 쓰지 않습니다.
                print('Glimmer worker failed:', type(error).__name__, file=sys.stderr)
                raise SystemExit(1) from None
