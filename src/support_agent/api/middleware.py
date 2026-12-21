"""Pure-ASGI middlewares that protect every route (M9).

- `BodySizeLimit`: refuses request bodies over `max_bytes` with 413. A declared
  `Content-Length` is checked before reading anything; otherwise (chunked uploads) the body is
  read up to the limit and replayed to the app, so a route that never reads its body (a 404)
  still cannot be used to stream an endless upload.
- `SecurityHeaders`: `nosniff`, `no-referrer` and `X-Frame-Options: DENY` on every response.
  A response that sets its own `Content-Security-Policy` with `frame-ancestors` (the storefront)
  keeps that policy and gets no `X-Frame-Options`, so the CSP alone decides who may frame it.
"""

import json
from collections.abc import Mapping

from starlette.types import ASGIApp, Message, Receive, Scope, Send

TOO_LARGE_BODY = json.dumps({"detail": "Request body too large"}).encode()


async def _send_413(send: Send) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(TOO_LARGE_BODY)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": TOO_LARGE_BODY})


class BodySizeLimit:
    """`path_limits` gives exact paths a smaller cap (the WhatsApp webhook: 64 KB), so an
    unauthenticated caller cannot make the server buffer the full global limit there."""

    def __init__(
        self, app: ASGIApp, max_bytes: int, path_limits: Mapping[str, int] | None = None
    ) -> None:
        self._app = app
        self._max = max_bytes
        self._paths = dict(path_limits or {})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        limit = min(self._max, self._paths.get(scope.get("path", "").rstrip("/"), self._max))
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > limit
            except ValueError:
                too_big = True  # a malformed length is never trusted
            if too_big:
                await _send_413(send)
                return
        body = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] != "http.request":  # client went away
                return
            body.extend(message.get("body", b""))
            if len(body) > limit:
                await _send_413(send)
                return
            more = message.get("more_body", False)
        await self._app(scope, _replay(bytes(body), receive), send)


def _replay(body: bytes, receive: Receive) -> Receive:
    """The buffered body once, then the real channel (disconnect events for streaming)."""
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


_BASE_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
)


class SecurityHeaders:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {name.lower() for name, _ in headers}
                for name, value in _BASE_HEADERS:
                    if name not in present:
                        headers.append((name, value))
                csp = b" ".join(v for n, v in headers if n.lower() == b"content-security-policy")
                if b"x-frame-options" not in present and b"frame-ancestors" not in csp:
                    headers.append((b"x-frame-options", b"DENY"))
                message = {**message, "headers": headers}
            await send(message)

        await self._app(scope, receive, send_with_headers)
