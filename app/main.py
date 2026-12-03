import asyncio
import json
import logging
import os
import re
import time
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .auth import AuthUnavailable, FirebaseVerifier, InvalidToken
from .models import EditRequest, PlanRequest, PlanResult
from .provider import Groq, generate_plan
from .scheduler import ScheduleError, accepted

WEB = Path(__file__).resolve().parents[1] / "web"
LOGGER = logging.getLogger("uvicorn.error")
MAX_BODY_BYTES = 16_384
HTTPS_ORIGIN = re.compile(r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?::([1-9][0-9]{0,4}))?")
LOOPBACK_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[1-9][0-9]{0,4})?")


def allowed_origin(value: str) -> str:
    if not value:
        return ""
    match = HTTPS_ORIGIN.fullmatch(value)
    if not match or (match[1] and (int(match[1]) > 65535 or match[1] == "443")):
        raise ValueError("APP_ALLOWED_ORIGIN must be one canonical HTTPS origin without a path or default port.")
    return value


def configured_origin() -> str:
    explicit = os.getenv("APP_ALLOWED_ORIGIN", "")
    if explicit or os.getenv("VERCEL") != "1":
        return allowed_origin(explicit)

    platform_variable = (
        "VERCEL_PROJECT_PRODUCTION_URL" if os.getenv("VERCEL_ENV") == "production" else "VERCEL_URL"
    )
    domain = os.getenv(platform_variable, "")
    return allowed_origin(f"https://{domain}") if domain else ""


def invited_uids(value: str) -> frozenset[str]:
    try:
        items = json.loads(value)
    except ValueError:
        items = None
    if not isinstance(items, list) or not all(
        isinstance(uid, str) and 1 <= len(uid) <= 128 and uid == uid.strip() for uid in items
    ):
        raise ValueError("AI_ALLOWED_UIDS must be a JSON array of Firebase UIDs.")
    return frozenset(items)


@dataclass(frozen=True)
class Settings:
    firebase: dict | None = None
    groq_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"
    emulator: str = ""
    origin: str = ""
    ai_enabled: bool = False
    ai_uids: frozenset[str] = frozenset()

    @property
    def ai_available(self) -> bool:
        return bool(self.ai_enabled and self.firebase and self.ai_uids)

    @classmethod
    def from_env(cls):
        try:
            source = json.loads(os.getenv("FIREBASE_WEB_CONFIG") or "null")
        except ValueError:
            source = None
        fields = {
            "apiKey": r"AIza[\w-]{35}", "authDomain": r"[a-z0-9.-]+\.firebaseapp\.com",
            "projectId": r"[a-z][a-z0-9-]{4,29}", "appId": r"1:\d+:web:[a-f0-9]+",
        }
        firebase = None
        if isinstance(source, dict) and all(
            isinstance(source.get(k), str) and re.fullmatch(pattern, source[k]) for k, pattern in fields.items()
        ):
            firebase = {k: source[k] for k in fields}
        emulator = os.getenv("FIREBASE_AUTH_EMULATOR_HOST", "")
        if emulator and (not re.fullmatch(r"127\.0\.0\.1:[1-9]\d{0,4}", emulator)
                         or int(emulator.split(":")[-1]) > 65535
                         or not firebase or not firebase["projectId"].startswith("demo-")):
            raise RuntimeError("The Auth emulator requires a loopback host and a demo-* project.")
        enabled = os.getenv("AI_ENABLED", "false").strip().lower()
        if enabled not in {"true", "false"}:
            raise ValueError("AI_ENABLED must be true or false.")
        return cls(
            firebase=firebase,
            groq_key="" if emulator else os.getenv("GROQ_API_KEY", ""),
            groq_model=os.getenv("GROQ_MODEL") or "openai/gpt-oss-20b",
            emulator=emulator,
            origin=configured_origin(),
            ai_enabled=enabled == "true",
            ai_uids=invited_uids(os.getenv("AI_ALLOWED_UIDS") or "[]"),
        )


class FixedWindowLimit:
    def __init__(self, total: int, per_key: int):
        self.total, self.per_key = total, per_key
        self.started = time.monotonic()
        self.counts = Counter()
        self.hits = 0

    def admit(self, key: str) -> bool:
        now = time.monotonic()
        if now - self.started >= 60:
            self.started = now
            self.counts.clear()
            self.hits = 0
        if self.hits >= self.total or self.counts[key] >= self.per_key:
            return False
        self.counts[key] += 1
        self.hits += 1
        return True


class BoundedJSON:
    def __init__(self, app, origin: str):
        self.app = app
        self.origin = origin

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)

        request = Request(scope)
        origins = request.headers.getlist("origin")
        expected = self.origin
        host = request.headers.get("host", "")
        if not expected and scope["scheme"] == "http" and LOOPBACK_HOST.fullmatch(host):
            expected = f"http://{host}"
        if origins and (not expected or origins != [expected]):
            return await JSONResponse({"error": "origin_not_allowed"}, 403)(scope, receive, send)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return await JSONResponse({"error": "json_required"}, 415)(scope, receive, send)
        length = request.headers.get("content-length")
        if length and (not length.isdecimal() or len(length) > 8 or int(length) > MAX_BODY_BYTES):
            return await JSONResponse({"error": "body_too_large"}, 413)(scope, receive, send)
        body = bytearray()
        try:
            async with asyncio.timeout(4):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body.extend(message.get("body", b""))
                    if len(body) > MAX_BODY_BYTES:
                        return await JSONResponse({"error": "body_too_large"}, 413)(scope, receive, send)
                    if not message.get("more_body"):
                        break
        except TimeoutError:
            return await JSONResponse({"error": "body_timeout"}, 408)(scope, receive, send)

        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        return await self.app(scope, replay, send)


def create_app(settings: Settings | None = None, transport=None):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(transport=transport, timeout=5.0,
                                     follow_redirects=False, trust_env=False) as client:
            project = settings.firebase["projectId"] if settings.firebase else ""
            app.state.verifier = FirebaseVerifier(client, project, settings.emulator)
            app.state.groq = (
                Groq(client, settings.groq_key, settings.groq_model)
                if settings.ai_available and settings.groq_key and not settings.emulator else None
            )
            yield

    app = FastAPI(title="Cheap Dopamine", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    request_limit = FixedWindowLimit(120, 45)
    ai_ingress = FixedWindowLimit(120, 45)
    ai_limit = FixedWindowLimit(40, 6)
    capacity = asyncio.Semaphore(3)
    app.add_middleware(BoundedJSON, origin=settings.origin)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        remote_auth = " https://*.googleapis.com https://*.firebaseapp.com" if settings.firebase else ""
        emulator = f" http://{settings.emulator}" if settings.emulator else ""
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' https://www.gstatic.com https://apis.google.com; "
            f"connect-src 'self'{remote_auth}{emulator}; frame-src 'self' https://*.firebaseapp.com{emulator}; "
            "style-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'none'; object-src 'none'"
        )
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, error: RequestValidationError):
        return JSONResponse({"error": "invalid_input", "issues": [
            {"field": ".".join(str(part) for part in item["loc"]), "code": item["type"],
             "message": item["msg"] if item["type"] == "value_error" else None}
            for item in error.errors()
        ]}, 422)

    @app.get("/api/config")
    async def config():
        return {"firebase": settings.firebase, "ai_enabled": settings.ai_available,
                "auth_emulator": f"http://{settings.emulator}" if settings.emulator else None}

    def throttle(request: Request, limit: FixedWindowLimit):
        if not limit.admit(request.client.host if request.client else "unknown"):
            raise HTTPException(429, "rate_limited", headers={"Retry-After": "60"})

    @app.post("/api/schedules", response_model=PlanResult)
    async def plan(payload: PlanRequest, request: Request):
        started = time.monotonic()
        provider = None
        if payload.mode == "ai":
            if not settings.ai_available:
                raise HTTPException(503, "ai_disabled")
            throttle(request, ai_ingress)
            scheme, _, token = request.headers.get("authorization", "").partition(" ")
            if scheme.lower() != "bearer" or not token:
                raise HTTPException(401, "sign_in_required")
            try:
                identity = await app.state.verifier.verify(token)
            except InvalidToken:
                raise HTTPException(401, "invalid_session") from None
            except AuthUnavailable:
                raise HTTPException(503, "authentication_unavailable") from None
            if identity.uid not in settings.ai_uids:
                raise HTTPException(403, "ai_invitation_required")
            if not ai_limit.admit(identity.uid):
                raise HTTPException(429, "rate_limited", headers={"Retry-After": "60"})
            provider = app.state.groq
        else:
            throttle(request, request_limit)

        try:
            if provider:
                if capacity.locked():
                    raise HTTPException(429, "scheduler_busy", headers={"Retry-After": "5"})
                async with capacity:
                    result = await generate_plan(payload, provider)
            else:
                result = await generate_plan(payload, None)
        except ScheduleError as error:
            raise HTTPException(422, error.code) from None
        LOGGER.info("schedule source=%s warnings=%s elapsed_ms=%.1f",
                    result.source, ",".join(result.warnings), 1000 * (time.monotonic() - started))
        return result

    @app.post("/api/schedules/validate", response_model=PlanResult)
    async def validate(payload: EditRequest, request: Request):
        throttle(request, request_limit)
        try:
            return accepted(payload.profile, payload.schedule, "edited")
        except ScheduleError as error:
            raise HTTPException(422, {"error": "invalid_schedule", "issues": error.code.split(",")}) from None

    @app.get("/")
    async def home():
        return FileResponse(WEB / "index.html")

    app.mount("/assets", StaticFiles(directory=WEB), name="assets")
    return app


app = create_app()
