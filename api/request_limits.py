"""ASGI limits run before multipart/JSON parsing; preserve direct-to-Storage uploads."""
from starlette.responses import JSONResponse


class RequestTooLarge(Exception):
    pass


class RequestLimitsMiddleware:
    def __init__(self, app, json_limit=2 * 1024 * 1024, upload_limit=100 * 1024 * 1024,
                 batch_limit=None, raw_limit=None, scan_limit=None):
        self.app, self.json_limit, self.upload_limit = app, json_limit, upload_limit
        self.batch_limit = batch_limit if batch_limit is not None else upload_limit * 20
        self.raw_limit = raw_limit if raw_limit is not None else upload_limit * 4
        self.scan_limit = scan_limit if scan_limit is not None else upload_limit

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope.get('method') not in {'POST', 'PUT', 'PATCH'}:
            return await self.app(scope, receive, send)
        path = scope.get('path', '')
        limit = self.json_limit
        if path in {'/api/upload_docx', '/api/upload_docx_supplement'}:
            limit = self.upload_limit
        elif path == '/api/upload_docx_batch':
            limit = self.batch_limit
        elif path == '/api/scan_exam_page':
            limit = self.scan_limit
        elif path == '/api/exam-generation/batches':
            limit = self.raw_limit
        headers = dict(scope.get('headers', []))
        try:
            size = int(headers.get(b'content-length', b'0'))
            if size < 0 or size > limit: raise RequestTooLarge()
        except (ValueError, RequestTooLarge):
            return await JSONResponse({'detail': 'Request body exceeds the configured limit.'}, status_code=413)(scope, receive, send)
        received, started, limit_response_sent = 0, False, False

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get('body', b''))
            if received > limit:
                scope['ielts.body_too_large'] = True
                raise RequestTooLarge()
            return message

        async def tracked_send(message):
            nonlocal started, limit_response_sent
            if limit_response_sent:
                return
            # FastAPI may convert an exception while reading Body into a 400.
            # Preserve the actual limit failure before any response is started.
            if not started and scope.get('ielts.body_too_large'):
                limit_response_sent = True
                started = True
                await JSONResponse({'detail': 'Request body exceeds the configured limit.'}, status_code=413)(scope, receive, send)
                return
            if message['type'] == 'http.response.start': started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except RequestTooLarge:
            if started: raise
            await JSONResponse({'detail': 'Request body exceeds the configured limit.'}, status_code=413)(scope, receive, send)
