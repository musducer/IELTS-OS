import os
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from starlette.requests import Request
from api import index


def request(headers=()):
    return Request({'type': 'http', 'method': 'POST', 'path': '/api/upload_docx', 'headers': list(headers), 'client': ('127.0.0.1', 1)})


class AuthenticationRegressionTests(unittest.TestCase):
    def setUp(self):
        index._RATE_LIMIT_BUCKETS.clear()

    def test_trusted_origin_does_not_substitute_for_identity(self):
        with self.assertRaises(HTTPException) as caught:
            index._verify_api_request_guard(request([(b'origin', b'http://localhost:5173')]), teacher_only=True)
        self.assertEqual(caught.exception.status_code, 401)

    def test_unconfigured_admin_fails_closed(self):
        with patch.dict(os.environ, {'FIREBASE_SERVICE_ACCOUNT_JSON': ''}), self.assertRaises(HTTPException) as caught:
            index._verify_api_request_guard(request([(b'authorization', b'Bearer forged')]))
        self.assertEqual(caught.exception.status_code, 503)

    def test_student_cannot_call_teacher_endpoint(self):
        with patch.dict(os.environ, {'FIREBASE_SERVICE_ACCOUNT_JSON': 'synthetic'}), patch.object(index, '_firebase_admin_app'), patch.object(index.firebase_auth, 'verify_id_token', return_value={'uid': 'student-a', 'email': 'student@example.test'}), self.assertRaises(HTTPException) as caught:
            index._verify_api_request_guard(request([(b'authorization', b'Bearer synthetic')]), teacher_only=True)
        self.assertEqual(caught.exception.status_code, 403)

    def test_quota_is_uid_scoped_and_revocation_checked(self):
        with patch.dict(os.environ, {'FIREBASE_SERVICE_ACCOUNT_JSON': 'synthetic'}), patch.object(index, '_firebase_admin_app'), patch.object(index.firebase_auth, 'verify_id_token', return_value={'uid': 'student-a', 'email': 'student@example.test'}) as verify:
            index._verify_api_request_guard(request([(b'authorization', b'Bearer synthetic'), (b'x-forwarded-for', b'1.2.3.4')]), max_per_minute=1)
            with self.assertRaises(HTTPException) as caught:
                index._verify_api_request_guard(request([(b'authorization', b'Bearer synthetic'), (b'x-forwarded-for', b'5.6.7.8')]), max_per_minute=1)
            self.assertEqual(caught.exception.status_code, 429)
            self.assertTrue(verify.call_args.kwargs['check_revoked'])

    def test_hostname_resolution_uses_injected_resolver_without_network(self):
        with patch.object(index.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]) as resolve:
            self.assertEqual(index._validate_safe_external_url('https://safe.example.test/image.png'), 'https://safe.example.test/image.png')
            resolve.assert_called_once()
        with patch.object(index.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 443))]), self.assertRaises(ValueError):
            index._validate_safe_external_url('https://safe.example.test/image.png')
