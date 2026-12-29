"""Caps request bodies before anything reads them, so that nobody has to be signed in to be
refused. The two upload routes are left out: they check sign-in first and count as they read.

Plain ASGI, so that streamed answers pass straight through.
"""

import re

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Room for the longest question however it is escaped, and for 50 department codes.
MAX_BYTES = 16 * 1024
# By method and path: a content type is the sender's to choose.
_UPLOADS = re.compile(r"/admin/documents(/[^/]+/versions)?")


class BodyLimit:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (
            scope["method"] == "POST" and _UPLOADS.fullmatch(scope["path"])
        ):
            await self._app(scope, receive, send)
            return
        # Read here, up to the cap: a chunked body declares no length.
        messages: list[Message] = []
        size = 0
        more = True
        while more:
            message = await receive()
            messages.append(message)
            size += len(message.get("body", b""))
            more = message.get("more_body", False)
            if size > MAX_BYTES:
                await JSONResponse({"detail": "Request too large"}, 413)(scope, receive, send)
                return

        async def replay() -> Message:
            return messages.pop(0) if messages else await receive()

        await self._app(scope, replay, send)
