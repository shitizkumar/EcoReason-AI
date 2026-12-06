import asyncio

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class BoundedRequestBody:
    """Bound body reads and concurrent requests before parsing."""

    def __init__(
        self, app: ASGIApp, paths: tuple[str, ...], max_body: int, timeout: float, concurrency: int,
        media_type: str = "multipart/form-data",
    ) -> None:
        self.app = app
        self.paths = paths
        self.max_body = max_body
        self.timeout = timeout
        self.slots = asyncio.Semaphore(concurrency)
        self.media_type = media_type

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        root = scope.get("root_path", "")
        if root and path.startswith(root + "/"):
            path = path[len(root):]
        if scope["type"] != "http" or scope["method"] != "POST" or path.rstrip("/") not in self.paths:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if headers.get("content-type", "").split(";", 1)[0].strip().lower() != self.media_type:
            await JSONResponse({"detail": f"Use {self.media_type}."}, 415)(scope, receive, send)
            return
        length = headers.get("content-length")
        if length and (not length.isascii() or not length.isdecimal() or len(length) > 10):
            await JSONResponse({"detail": "Invalid Content-Length."}, 400)(scope, receive, send)
            return
        if length and int(length) > self.max_body:
            await JSONResponse({"detail": "Upload body exceeds the limit."}, 413)(scope, receive, send)
            return
        if self.slots.locked():
            await JSONResponse({"detail": "Upload processing is busy. Try again shortly."}, 429)(scope, receive, send)
            return
        async with self.slots:
            body = bytearray()
            try:
                async with asyncio.timeout(self.timeout):
                    while True:
                        chunk = await receive()
                        if chunk["type"] == "http.disconnect":
                            return
                        incoming = chunk.get("body", b"")
                        if len(body) + len(incoming) > self.max_body:
                            await JSONResponse({"detail": "Upload body exceeds the limit."}, 413)(scope, receive, send)
                            return
                        body.extend(incoming)
                        if not chunk.get("more_body"):
                            break
            except TimeoutError:
                await JSONResponse({"detail": "Upload timed out."}, 408)(scope, receive, send)
                return
            offset = 0

            async def replay() -> Message:
                nonlocal offset
                end = min(offset + 65_536, len(body))
                content = bytes(memoryview(body)[offset:end])
                offset = end
                more = end < len(body)
                if not more:
                    body.clear()
                return {"type": "http.request", "body": content, "more_body": more}

            await self.app(scope, replay, send)
