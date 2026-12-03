import asyncio
import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from google.auth import crypt, jwt

from app import auth as auth_module
from app.auth import CERT_URL
from app.main import Settings, create_app
from app.provider import GROQ_URL

PROJECT = "demo-cheap-dopamine"
FIREBASE = {"projectId": PROJECT}
PROFILE = {"availability": [{"start": 480, "end": 900}],
           "commitments": [{"title": "Lecture", "start": 600, "end": 660}],
           "goals": [{"title": "Study", "minutes": 60}]}
GOOD = {"blocks": [{"ref": "g1", "start": 500, "end": 560}, {"ref": "c1", "start": 600, "end": 660}]}
AI_PAYLOAD = {"profile": PROFILE, "mode": "ai"}
INVITES = frozenset({"synthetic-user"})


@pytest.fixture(scope="module")
def token_factory():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    signer = crypt.RSASigner.from_string(private, "test-kid")

    def sign(**changes):
        now = int(time.time())
        return jwt.encode(signer, {
            "sub": "synthetic-user", "iss": f"https://securetoken.google.com/{PROJECT}",
            "aud": PROJECT, "iat": now, "exp": now + 60, "auth_time": now - 1,
            "firebase": {"sign_in_provider": "password"}, **changes,
        }).decode()

    return sign, public.decode()


@pytest.fixture
def setup_api(token_factory):
    sign, public = token_factory

    def setup(replies):
        seen = []

        def upstream(request):
            if str(request.url) == CERT_URL:
                return httpx.Response(200, json={"test-kid": public}, headers={"cache-control": "max-age=300"})
            assert str(request.url) == GROQ_URL
            assert request.headers["authorization"] == "Bearer fixture-only"
            data = json.loads(request.content)
            assert all("synthetic-user" not in msg["content"] for msg in data["messages"])
            seen.append(data)
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

        app = create_app(Settings(FIREBASE, "fixture-only", ai_enabled=True, ai_uids=INVITES),
                         httpx.MockTransport(upstream))
        return TestClient(app), {"Authorization": f"Bearer {sign()}"}, seen

    return setup


def test_guest_route_and_headers():
    with TestClient(create_app(Settings())) as client:
        assert client.get("/").status_code == 200
        assert client.get("/.env").status_code == 404
        assert client.get("/api/config").json() == {"firebase": None, "ai_enabled": False, "auth_emulator": None}
        response = client.post("/api/schedules", json={"profile": PROFILE})
        assert response.status_code == 200
        assert response.json()["source"] == "local"
        assert response.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_input_limits_and_origin():
    with TestClient(create_app(Settings())) as client:
        route = "/api/schedules"
        assert client.post(route, content="{}").status_code == 415
        assert client.post(route, json={"profile": PROFILE}, headers={"Origin": "https://example.test"}).status_code == 403
        assert client.post(route, json={"notes": "x" * 17000}).status_code == 413
        streamed = (part for part in [b" ", b"x" * 17000])
        assert client.post(route, content=streamed, headers={"Content-Type": "application/json"}).status_code == 413
        response = client.post(route, json={"profile": {**PROFILE, "secret": "user-input-fixture"}})
        assert response.status_code == 422
        assert "user-input-fixture" not in response.text


@pytest.mark.parametrize("route", ["/api/schedules", "/api/schedules/validate"])
def test_proxy_only_accepts_configured_https_origin(route):
    with TestClient(create_app(Settings(origin="https://planner.example")), base_url="http://internal.test") as client:
        body = {"profile": PROFILE, **({"schedule": GOOD} if route.endswith("/validate") else {})}
        assert client.post(route, json=body, headers={"Origin": "https://planner.example",
                                                     "X-Forwarded-Proto": "http",
                                                     "X-Forwarded-Host": "other.example"}).status_code == 200
        assert client.post(route, json=body, headers={
            "Origin": "https://other.example", "Host": "other.example", "X-Forwarded-Host": "other.example",
            "X-Forwarded-Proto": "https", "Forwarded": "proto=https;host=other.example",
        }).status_code == 403
        for value in ("null", "http://planner.example", "https://planner.example.evil.example"):
            assert client.post(route, json=body, headers={"Origin": value}).status_code == 403
        assert client.post(route, json=body, headers=[
            ("Origin", "https://planner.example"), ("Origin", "https://other.example"),
        ]).status_code == 403


def test_unconfigured_browser_origin_only_works_on_loopback():
    with TestClient(create_app(Settings()), base_url="http://127.0.0.1:8000") as client:
        assert client.post("/api/schedules", json={"profile": PROFILE},
                           headers={"Origin": "http://127.0.0.1:8000"}).status_code == 200
        assert client.post("/api/schedules", json={"profile": PROFILE}, headers={
            "Host": "other.example", "Origin": "http://other.example",
        }).status_code == 403


@pytest.mark.parametrize("environment,expected", [
    ("production", "https://planner.vercel.app"),
    ("preview", "https://planner-preview.vercel.app"),
])
def test_vercel_origin_uses_only_the_current_environment(monkeypatch, environment, expected):
    monkeypatch.delenv("APP_ALLOWED_ORIGIN", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", environment)
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "planner.vercel.app")
    monkeypatch.setenv("VERCEL_URL", "planner-preview.vercel.app")
    with TestClient(create_app(Settings.from_env()), base_url="http://internal.test") as client:
        body = {"profile": PROFILE}
        assert client.post("/api/schedules", json=body, headers={"Origin": expected}).status_code == 200
        for other in ("https://other.example", "https://planner-branch.vercel.app"):
            assert client.post("/api/schedules", json=body, headers={
                "Origin": other, "X-Forwarded-Host": other.removeprefix("https://"),
            }).status_code == 403
    monkeypatch.setenv("APP_ALLOWED_ORIGIN", "https://custom.example")
    assert Settings.from_env().origin == "https://custom.example"


@pytest.mark.parametrize("name,value", [
    ("APP_ALLOWED_ORIGIN", "http://planner.example"),
    ("APP_ALLOWED_ORIGIN", "https://planner.example/"),
    ("APP_ALLOWED_ORIGIN", "https://user@planner.example"),
    ("APP_ALLOWED_ORIGIN", "https://planner.example:443"),
    ("APP_ALLOWED_ORIGIN", "https://planner.example:99999"),
    ("AI_ENABLED", "yes"),
    ("AI_ALLOWED_UIDS", '"*"'),
    ("AI_ALLOWED_UIDS", '["good", 7]'),
    ("AI_ALLOWED_UIDS", '["  "]'),
])
def test_invalid_release_config_is_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        Settings.from_env()


@pytest.mark.parametrize("enabled,uids", [(False, INVITES), (True, frozenset())])
def test_ai_disabled_with_key_and_no_auth_or_provider_calls(enabled, uids):
    def unexpected(_):
        pytest.fail("AI disabled must not call any upstream service")

    settings = Settings(FIREBASE, "fixture-only", ai_enabled=enabled, ai_uids=uids)
    with TestClient(create_app(settings, httpx.MockTransport(unexpected))) as client:
        config = client.get("/api/config").json()
        assert config["ai_enabled"] is False
        assert "synthetic-user" not in json.dumps(config)
        assert client.post("/api/schedules", json=AI_PAYLOAD,
                           headers={"Authorization": "Bearer x.y.z"}).json() == {"detail": "ai_disabled"}
        assert client.post("/api/schedules", json={"profile": PROFILE}).status_code == 200


def test_verified_noninvite_cannot_use_groq_or_consume_guest_budget(setup_api, token_factory):
    sign, _ = token_factory
    client, _, provider_calls = setup_api([])
    headers = {"Authorization": f"Bearer {sign(sub='uninvited')}", "X-User-Id": "synthetic-user"}
    with client:
        for _ in range(45):
            rejected = client.post("/api/schedules", json=AI_PAYLOAD, headers=headers)
            assert rejected.status_code == 403
            assert rejected.json() == {"detail": "ai_invitation_required"}
        limited = client.post("/api/schedules", json=AI_PAYLOAD, headers={
            **headers, "X-Forwarded-For": "203.0.113.10",
        })
        assert limited.status_code == 429
        assert limited.headers["retry-after"] == "60"
        assert client.post("/api/schedules", json={"profile": PROFILE}).status_code == 200
    assert provider_calls == []


def test_concurrent_certificate_failure_cools_down_then_recovers(token_factory, monkeypatch):
    sign, public = token_factory
    started, release = asyncio.Event(), asyncio.Event()
    attempts = 0
    monkeypatch.setattr(auth_module, "CERT_FAILURE_COOLDOWN", 0.15)

    async def upstream(request):
        nonlocal attempts
        assert str(request.url) == CERT_URL
        attempts += 1
        if attempts == 1:
            started.set()
            await release.wait()
            return httpx.Response(503)
        return httpx.Response(200, json={"test-kid": public}, headers={"cache-control": "max-age=300"})

    async def run():
        app = create_app(Settings(FIREBASE, ai_enabled=True, ai_uids=INVITES), httpx.MockTransport(upstream))
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver",
        ) as client:
            headers = {"Authorization": f"Bearer {sign()}"}

            async def post():
                return await client.post("/api/schedules", json=AI_PAYLOAD, headers=headers)

            requests = [asyncio.create_task(post()) for _ in range(10)]
            await asyncio.wait_for(started.wait(), 1)
            release.set()
            responses = await asyncio.wait_for(asyncio.gather(*requests), 1)
            assert all(response.status_code == 503 for response in responses)
            assert attempts == 1
            await asyncio.sleep(0.17)
            response = await post()
            assert response.json()["source"] == "fallback"
            assert attempts == 2
            assert (await post()).status_code == 200
            assert attempts == 2

    asyncio.run(run())


def test_complete_verification_deadline_includes_lock_wait(token_factory, monkeypatch):
    sign, _ = token_factory
    monkeypatch.setattr(auth_module, "VERIFY_TIMEOUT", 0.02)

    async def run():
        def unexpected(_):
            pytest.fail("No network request should escape while the refresh lock is held")

        async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as client:
            verifier = auth_module.FirebaseVerifier(client, PROJECT)
            async with verifier._lock:
                responses = await asyncio.wait_for(asyncio.gather(
                    *(verifier.verify(sign()) for _ in range(6)), return_exceptions=True,
                ), 0.5)
                assert all(isinstance(exc, auth_module.AuthUnavailable) for exc in responses)

    asyncio.run(run())


def test_certificate_fetch_timeout_causes_cooldown(token_factory, monkeypatch):
    sign, _ = token_factory
    attempts = 0
    monkeypatch.setattr(auth_module, "CERT_FETCH_TIMEOUT", 0.02)

    async def stalled(_):
        nonlocal attempts
        attempts += 1
        await asyncio.sleep(1)
        pytest.fail("No response should complete after the fetch timeout")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(stalled)) as client:
            verifier = auth_module.FirebaseVerifier(client, PROJECT)
            for _ in range(2):
                with pytest.raises(auth_module.AuthUnavailable):
                    await asyncio.wait_for(verifier.verify(sign()), 0.5)
            assert attempts == 1

    asyncio.run(run())


@pytest.mark.parametrize("claim", [
    {"aud": "wrong-project"}, {"iss": "https://example.test"}, {"exp": 1},
    {"firebase": {"sign_in_provider": "anonymous"}}, {"auth_time": 9999999999},
])
def test_invalid_identity_never_calls_provider(setup_api, token_factory, claim):
    sign, _ = token_factory
    client, _, seen = setup_api([])
    with client:
        response = client.post("/api/schedules", json={"profile": PROFILE, "mode": "ai"},
                               headers={"Authorization": f"Bearer {sign(**claim)}"})
        assert response.status_code == 401
    assert seen == []


def test_signature_validation_and_guest_boundary(setup_api, token_factory):
    sign, _ = token_factory
    signed = sign()
    header, claims, signature = signed.split(".")
    modified = ".".join([header, claims, ("Z" if signature[0] != "Z" else "Y") + signature[1:]])
    client, _, seen = setup_api([])
    with client:
        payload = {"profile": PROFILE, "mode": "ai"}
        assert client.post("/api/schedules", json=payload).status_code == 401
        assert client.post("/api/schedules", json=payload, headers={"Authorization": "Bearer " + modified}).status_code == 401
    assert seen == []


def test_repairs_invalid_result_and_hides_provider_key(setup_api):
    client, auth, seen = setup_api(["{", json.dumps(GOOD)])
    with client:
        assert "fixture-only" not in client.get("/api/config").text
        result = client.post("/api/schedules", json={"profile": PROFILE, "mode": "ai"}, headers=auth).json()
        assert result["source"] == "ai"
        assert result["warnings"] == ["provider_repaired"]
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert "validation_feedback" in seen[1]["messages"][1]["content"]


@pytest.mark.parametrize("replies,warning,attempts", [
    (["not JSON", "{}"], "provider_output_rejected", 2),
    ([httpx.ReadTimeout("upstream timeout")], "provider_unavailable", 1),
    (["x" * 50000, "{}"], "provider_output_rejected", 2),
])
def test_validated_fallback(setup_api, replies, warning, attempts):
    client, auth, seen = setup_api(replies[:])
    with client:
        response = client.post("/api/schedules", json={"profile": PROFILE, "mode": "ai"}, headers=auth)
        assert response.status_code == 200
        assert response.json()["source"] == "fallback"
        assert response.json()["warnings"] == [warning]
    assert len(seen) == attempts


def test_ai_per_user_rate_limit(setup_api):
    client, auth, seen = setup_api([json.dumps(GOOD)] * 6)
    with client:
        for _ in range(6):
            assert client.post("/api/schedules", json={"profile": PROFILE, "mode": "ai"}, headers=auth).status_code == 200
        assert client.post("/api/schedules", json={"profile": PROFILE, "mode": "ai"}, headers=auth).status_code == 429
    assert len(seen) == 6


def test_validate_rejects_overlap_and_preserves_commitments():
    with TestClient(create_app(Settings())) as client:
        good = client.post("/api/schedules/validate", json={"profile": PROFILE, "schedule": GOOD})
        bad = client.post("/api/schedules/validate", json={"profile": PROFILE, "schedule": {"blocks": [
            {"ref": "g1", "start": 560, "end": 620}, GOOD["blocks"][1],
        ]}})
        assert good.json()["source"] == "edited"
        assert bad.status_code == 422
        assert "overlap" in bad.json()["detail"]["issues"]


def test_emulator_cannot_enable_provider(monkeypatch):
    cfg = {"apiKey": "AIza" + "T" * 35, "authDomain": f"{PROJECT}.firebaseapp.com",
           "projectId": PROJECT, "appId": "1:123:web:abc"}
    monkeypatch.setenv("FIREBASE_WEB_CONFIG", json.dumps(cfg))
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "127.0.0.1:9099")
    monkeypatch.setenv("GROQ_API_KEY", "fixture-only")
    assert Settings.from_env().groq_key == ""
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "remote.example:9099")
    with pytest.raises(RuntimeError, match="loopback"):
        Settings.from_env()
