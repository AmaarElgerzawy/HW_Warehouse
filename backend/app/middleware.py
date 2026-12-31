"""Security headers, CSRF guard and body limit, as plain ASGI so live streams are not buffered."""
import json

MAX_BODY = 10 * 1024 * 1024
HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(self), microphone=(), geolocation=()"),
    (b"content-security-policy",
     b"default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
     b"object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"),
]


class GuardMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        is_api = scope["path"].startswith("/api/")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = [*message.get("headers", []), *HEADERS]
                if is_api and not any(k.lower() == b"cache-control" for k, _ in headers):
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        async def refuse(status: int, code: str, text: str):
            body = json.dumps({"code": code, "error": text, "details": []}).encode()
            await send_with_headers({"type": "http.response.start", "status": status, "headers": [
                (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await send_with_headers({"type": "http.response.body", "body": body})

        if is_api and scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            headers = dict(scope["headers"])
            # A browser never lets another site add this header without a CORS approval we do not give.
            if headers.get(b"x-requested-with") != b"hw":
                return await refuse(403, "csrf", "Missing request header")
            length = headers.get(b"content-length", b"")
            if b"transfer-encoding" in headers or (length and not length.isdigit()):
                return await refuse(411, "length_required", "Content-Length required")
            if length and int(length) > MAX_BODY:
                return await refuse(413, "too_large", "Request is too large")

        await self.app(scope, receive, send_with_headers)
