"""맥에 모델이 없는 CI에서도 Glimmer 프로세스와 식단 번역 경계를 검사합니다."""

from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mensa.config import load_worker_config
from mensa.errors import GenerationError
from mensa.generation import request_translation
from mensa.model_runtime import model_session
from mensa.translation_contract import source_key
from mensa.translation_runtime import resume_configured_translations


class GlimmerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.binary = self.base / 'venv/bin/python'
        self.binary.parent.mkdir(parents=True)
        self.binary.symlink_to(sys.executable)
        self.folder = self.base / 'model'
        self.folder.mkdir()
        self.config = self.base / 'worker.toml'
        self.config.write_text('''[paths]
checkout_dir = "source"
state_dir = "state"
public_dir = "public"
[inference]
mode = "managed"
provider = "mlx"
binary = "venv/bin/python"
models_dir = "model"
log_dir = "logs"
model = "Muse-Glimmer-1.5-30B-MLX-4bit"
revision = "test-revision"
startup_restarts = 0
[resources]
platform = "macos"
min_available_bytes = 1024
max_load_per_cpu = 1.5
[publication]
mode = "directory"
''')
        self.source = {'name_de': 'Suppe', 'components': ['Brot']}
        self.output = {'ko': {'name': '수프', 'components': ['빵']},
                       'en': {'name': 'Soup', 'components': ['Bread']}}
        self.children = []

    def settings(self):
        return load_worker_config(self.config).inference

    def test_preserve_venv_interpreter_and_reject_public_target(self):
        self.assertEqual(self.settings().binary, self.binary)
        self.binary.unlink()
        self.binary.symlink_to(self.base / 'public/python')
        with self.assertRaises(ValueError):
            self.settings()

    def test_stop_and_final_channel_required(self):
        from mensa.glimmer_worker import final_answer
        tokens = SimpleNamespace(decode=lambda ids, **kw: ids[0])
        for reason, raw, expected in [
            ('stop', ' to=user<|message|>{"ok":true}<|eot|>', '{"ok":true}'),
            ('stop', ' to=self<|message|>x<|eom|><|start|>assistant to=user<|message|>{}<|eot|>', '{}'),
            ('stop', ' to=self<|message|>x<|eot|>', None),
            ('length', ' to=user<|message|>{}<|eot|>', None),
            ('stop', ' to=user<|message|>{}<|eom|>', None),
            ('stop', ' to=user<|message|> <|eot|>', None),
        ]:
            result = SimpleNamespace(finish_reason=reason, token_ids=[raw])
            self.assertEqual(final_answer(tokens, result), expected)

    def test_revision_binds_model_and_template(self):
        from mensa.glimmer_worker import model_revision
        for name in ('config.json', 'tokenizer.json', 'chat_template.jinja', 'model.safetensors'):
            (self.folder / name).write_bytes(b'1')
        first = model_revision(self.folder)
        (self.folder / 'model.safetensors').write_bytes(b'2')
        second = model_revision(self.folder)
        self.assertNotEqual(first, second)
        (self.folder / 'chat_template.jinja').write_bytes(b'2')
        self.assertNotEqual(second, model_revision(self.folder))

    def test_missing_weights_or_mlx_are_configuration_errors_without_restart(self):
        from mensa.glimmer_worker import model_revision, serve
        messages = []
        channel = SimpleNamespace(sendall=messages.append)
        serve(self.folder, 'unused', channel)
        (self.folder / 'model.safetensors').write_bytes(b'test')
        with patch.dict(sys.modules, {'mlx_vlm': None}):
            serve(self.folder, model_revision(self.folder), channel)
        self.assertEqual([json.loads(value) for value in messages], [{'error': 'invalid_config'}] * 2)

    def fake_launch(self, cmd, **options):
        self.assertEqual(cmd[0], str(self.binary))
        self.assertEqual(options['env']['HF_HUB_OFFLINE'], '1')
        code = '''import socket, sys, json
sock = socket.socket(fileno=int(sys.argv[1]))
sock.sendall(b'{"ready":"test-revision"}\\n')
for line in sock.makefile('rb'):
    messages = json.loads(line)
    assert [m['role'] for m in messages] == ['system', 'user']
    assert json.loads(messages[1]['content'])['components'] == ['Brot']
    sock.sendall(json.dumps({'content': sys.argv[2]}).encode() + b'\\n')
'''
        child = subprocess.Popen([cmd[0], '-I', '-c', code, str(options['pass_fds'][0]),
                                  json.dumps(self.output)], **options)
        self.children.append(child)
        return child

    def test_one_offline_process_for_batch_and_no_process_for_cached_translations(self):
        def runtime(settings, *, key):
            return model_session(settings, key=key, launch=self.fake_launch)
        meals = [{'name_de': label, 'notices': [], 'components': [{'name_de': 'Brot', 'notices': []}],
                  'translation_key': source_key({**self.source, 'name_de': label})} for label in ('Suppe', 'Suppe B')]
        menu = {'days': [{'meals': meals}]}
        for _ in range(2):
            cache = resume_configured_translations(menu, None, {}, self.settings(),
                state_dir=self.base / 'state', glossary_provider=dict, runtime=runtime)
            self.assertEqual(len(cache['entries']), 2)
            self.assertTrue(all(entry['model'] == self.settings().model for entry in cache['entries'].values()))
            self.assertEqual(len(self.children), 1)
            self.assertIsNotNone(self.children[0].poll())

    def test_wrong_revision_closes_process_before_translation(self):
        with self.assertRaises(GenerationError) as error:
            with model_session(replace(self.settings(), revision='other'), launch=self.fake_launch):
                self.fail('revision not checked')
        self.assertEqual(error.exception.code, 'invalid_config')
        self.assertIsNotNone(self.children[0].poll())

    def test_too_large_answer_does_not_shift_the_next_two_meals(self):
        from mensa.glimmer_runtime import _response, MAX_RESPONSE_BYTES
        stream = BytesIO(b''.join(json.dumps({'content': text}).encode() + b'\n'
                                 for text in ('A' * (MAX_RESPONSE_BYTES * 2), 'B', 'C')))
        with self.assertRaises(GenerationError) as error:
            _response(stream)
        self.assertEqual(error.exception.code, 'response_too_large')
        self.assertEqual(_response(stream)['content'], 'B')
        self.assertEqual(_response(stream)['content'], 'C')

    def test_bad_result_cannot_be_saved(self):
        self.output['ko']['components'] = []
        with model_session(self.settings(), launch=self.fake_launch) as runtime:
            with self.assertRaises(GenerationError) as error:
                request_translation(self.source, runtime)
            self.assertEqual(error.exception.code, 'invalid_result')
        self.assertIsNotNone(self.children[0].poll())
