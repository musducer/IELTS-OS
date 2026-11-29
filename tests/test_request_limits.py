import asyncio
import unittest
from api.request_limits import RequestLimitsMiddleware


class RequestLimitTests(unittest.TestCase):
    def run_request(self, body, length=None, path='/api/ai_explain'):
        messages = []; called = []
        async def target(scope, receive, send):
            while True:
                item = await receive()
                if not item.get('more_body'): break
            called.append(True)
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await send({'type': 'http.response.body', 'body': b'ok'})
        chunks = iter(body)
        async def receive(): return next(chunks, {'type': 'http.request', 'body': b'', 'more_body': False})
        async def send(message): messages.append(message)
        scope = {'type': 'http', 'method': 'POST', 'path': path, 'headers': [] if length is None else [(b'content-length', str(length).encode())]}
        asyncio.run(RequestLimitsMiddleware(target, json_limit=8, upload_limit=16)(scope, receive, send))
        return messages[0]['status'], called

    def test_declared_oversize_rejected_before_parser(self):
        status, called = self.run_request([], length=9)
        self.assertEqual(status, 413); self.assertEqual(called, [])

    def test_streamed_body_cannot_bypass_limit(self):
        status, called = self.run_request([{'type': 'http.request', 'body': b'12345', 'more_body': True}, {'type': 'http.request', 'body': b'6789', 'more_body': False}])
        self.assertEqual(status, 413); self.assertEqual(called, [])

    def test_valid_body_preserved(self):
        status, called = self.run_request([{'type': 'http.request', 'body': b'1234', 'more_body': False}])
        self.assertEqual(status, 200); self.assertEqual(called, [True])

    def test_generation_control_metadata_uses_json_not_upload_limit(self):
        status, called = self.run_request([], length=9, path='/api/exam-generation/batches/direct')
        self.assertEqual(status, 413); self.assertEqual(called, [])

    def test_single_upload_does_not_inherit_batch_limit(self):
        status, called = self.run_request([], length=17, path='/api/upload_docx')
        self.assertEqual(status, 413); self.assertEqual(called, [])
