"""Bounded ASGI request bodies, same-origin writes and protected records."""

import json
import logging
import os
import time
import uuid

from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from .security import demo_mode, identity
from .telemetry import INGEST_MAX_BODY, INGEST_PATH

logger = logging.getLogger("qtrace.access")
logger.setLevel(logging.INFO)
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())
MAX_BODY = 10 * 1024 * 1024


class Guard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = time.monotonic()
        request_id = uuid.uuid4().hex
        request = Request(scope)
        path = scope["path"]
        status = 500
        # The only write accepted from outside the browser: devices authenticate with
        # their own bearer token in the endpoint and are bounded to a tiny body.
        device_ingest = scope["method"] == "POST" and path == INGEST_PATH
        limit = INGEST_MAX_BODY if device_ingest else MAX_BODY

        async def guarded_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers", []))
                headers.extend(
                    [
                        (b"x-request-id", request_id.encode()),
                        (b"x-content-type-options", b"nosniff"),
                        (b"x-frame-options", b"DENY"),
                        (b"referrer-policy", b"same-origin"),
                        (
                            b"content-security-policy",
                            b"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https://tile.openstreetmap.org; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
                        ),
                        (b"cache-control", b"no-store"),
                    ]
                )
                message["headers"] = headers
            await send(message)

        try:
            if (
                not demo_mode()
                and not device_ingest
                and (
                    path.startswith(("/api/", "/uploads/", "/dossier/", "/sample/"))
                    or path == "/openapi.json"
                )
                and path not in {"/api/auth/login", "/api/auth/session", "/api/health"}
            ):
                identity(request)
            if scope["method"] in {"POST", "PUT", "PATCH", "DELETE"}:
                # Custom header cannot be submitted by an HTML form; CORS is not enabled.
                if not device_ingest and request.headers.get("X-QTrace-Request") != "1":
                    raise HTTPException(403, "Same-origin request header required")
                origin = request.headers.get("origin")
                expected_origin = os.getenv(
                    "QMS_PUBLIC_ORIGIN", str(request.base_url).rstrip("/")
                ).rstrip("/")
                if origin and origin != expected_origin:
                    raise HTTPException(403, "Cross-origin writes are not allowed")
                chunks, length = [], 0
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body = message.get("body", b"")
                    length += len(body)
                    if length > limit:
                        raise HTTPException(
                            413,
                            "Device reading exceeds 4 KB"
                            if device_ingest
                            else "Request exceeds 10 MB",
                        )
                    chunks.append(body)
                    if not message.get("more_body", False):
                        break
                buffered = b"".join(chunks)
                delivered = False

                async def bounded_receive():
                    nonlocal delivered
                    if delivered:
                        return await receive()
                    delivered = True
                    return {
                        "type": "http.request",
                        "body": buffered,
                        "more_body": False,
                    }

                await self.app(scope, bounded_receive, guarded_send)
            else:
                await self.app(scope, receive, guarded_send)
        except HTTPException as exc:
            await JSONResponse({"detail": exc.detail}, status_code=exc.status_code)(
                scope, receive, guarded_send
            )
        finally:
            logger.info(
                json.dumps(
                    {
                        "request_id": request_id,
                        "method": scope["method"],
                        "path": path,
                        "status": status,
                        "duration_ms": round((time.monotonic() - started) * 1000),
                    }
                )
            )
