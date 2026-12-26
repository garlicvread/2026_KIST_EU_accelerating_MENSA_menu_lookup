"""워크플로가 실제 실행하는 게시 판단 코드를 독립된 입력으로 검사합니다."""

import io
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import textwrap
import unittest
from unittest.mock import patch


WORKFLOW = Path(__file__).resolve().parents[1] / '.github/workflows/update-and-deploy.yml'
FIRST, SECOND = 'a' * 64, 'b' * 64


class PagesWorkflowTests(unittest.TestCase):
    def test_refreshes_calendar_even_when_there_is_no_new_drive_release(self):
        workflow = WORKFLOW.read_text()
        self.assertIn('  schedule:', workflow)
        self.assertIn('- cron:', workflow)
        self.assertIn('pip install -r requirements-pages.txt', workflow)
        self.assertIn('python -m scripts.build_site --with-calendar --drive-file-id', workflow)
        self.assertEqual(self.decision('', FIRST, FIRST), 'changed=true\nsuperseded=false\n')

    def decision(self, requested, current, published):
        script = textwrap.dedent(re.search(r"python - <<'PYTHON'\n(.*?)\n          PYTHON", WORKFLOW.read_text(), re.S).group(1))
        with TemporaryDirectory() as folder:
            output = Path(folder) / 'output'
            environment = {'RELEASE_ID': requested, 'EVENT_NAME': 'workflow_dispatch',
                           'PAGES_BASE_URL': 'https://example.test/menu', 'GITHUB_OUTPUT': str(output)}
            payload = json.dumps({'schema_version': 1, 'release_id': current})
            response = io.BytesIO(json.dumps({'schema_version': 1, 'release_id': published}).encode())
            with patch.dict(os.environ, environment), patch.object(Path, 'read_text', return_value=payload), \
                    patch('urllib.request.urlopen', return_value=response):
                exec(compile(script, str(WORKFLOW), 'exec'), {})
            return output.read_text()

    def test_superseded_release_skips_publication_without_failing_workflow(self):
        self.assertEqual(self.decision(FIRST, SECOND, FIRST), 'changed=false\nsuperseded=true\n')
        self.assertIn('- name: Superseded data request', WORKFLOW.read_text())

    def test_cached_identical_public_pointer_does_not_suppress_requested_deployment(self):
        # Pages can cache FIRST while the actual deployed artifact is SECOND.
        # Only the local outbox knows whether FIRST was confirmed; this HTTP
        # response cannot establish the current deployment's identity.
        self.assertEqual(self.decision(FIRST, FIRST, FIRST), 'changed=true\nsuperseded=false\n')

    def test_changed_data_dispatch_and_manual_code_publication_build(self):
        self.assertEqual(self.decision(FIRST, FIRST, SECOND), 'changed=true\nsuperseded=false\n')
        self.assertEqual(self.decision('', FIRST, FIRST), 'changed=true\nsuperseded=false\n')
