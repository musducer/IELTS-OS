import os
import unittest
from contextlib import ExitStack
from unittest.mock import patch
from starlette.testclient import TestClient
from api import index


class HttpSecurityTests(unittest.TestCase):
    def setUp(self):
        index._RATE_LIMIT_BUCKETS.clear()

    def test_anonymous_multipart_rejected_before_parser_with_cors(self):
        with TestClient(index.app) as client:
            response = client.post('/api/upload_docx', content=b'not-a-multipart-body',
                headers={'Origin': 'http://localhost:5173', 'Content-Type': 'multipart/form-data; boundary=bad'})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers.get('access-control-allow-origin'), 'http://localhost:5173')

    def test_student_denied_teacher_route_before_shared_budget_is_charged(self):
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {'FIREBASE_SERVICE_ACCOUNT_JSON': 'synthetic', 'EXAM_MANAGER_EMAILS': ''}))
            stack.enter_context(patch.object(index, '_firebase_admin_app'))
            stack.enter_context(patch.object(index.firebase_auth, 'verify_id_token', return_value={'uid': 'a', 'email': 'a@example.test'}))
            budget = stack.enter_context(patch.object(index, '_reserve_request_budget'))
            with TestClient(index.app) as client:
                for path in ['/api/scan_exam_page', '/api/ai_transcribe']:
                    response = client.post(path, json={}, headers={'Authorization': 'Bearer synthetic'})
                    self.assertEqual(response.status_code, 403)
            budget.assert_not_called()

    def test_streamed_body_limit_on_real_api_stack(self):
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {'FIREBASE_SERVICE_ACCOUNT_JSON': 'synthetic'}))
            stack.enter_context(patch.object(index, '_firebase_admin_app'))
            stack.enter_context(patch.object(index.firebase_auth, 'verify_id_token', return_value={'uid': 'a', 'email': 'a@example.test'}))
            stack.enter_context(patch.object(index, '_reserve_request_budget'))
            provider = stack.enter_context(patch.object(index, '_groq_chat', side_effect=AssertionError('Provider must not run')))
            with TestClient(index.app, raise_server_exceptions=False) as client:
                # A forged Content-Length cannot bypass the actual streamed byte count.
                response = client.post('/api/ai_explain', content=b'x' * (2 * 1024 * 1024 + 1),
                    headers={'Authorization': 'Bearer synthetic', 'Content-Type': 'application/json', 'Content-Length': '0'})
            self.assertEqual(response.status_code, 413, response.text)
            provider.assert_not_called()
