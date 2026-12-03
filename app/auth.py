import asyncio
import base64
import json
import re
import time
from dataclasses import dataclass

import httpx
from google.auth import exceptions as auth_errors
from google.auth import jwt

CERT_URL = "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com"
CERT_FAILURE_COOLDOWN = 15.0
CERT_FETCH_TIMEOUT = 2.5
VERIFY_TIMEOUT = 3.0


class InvalidToken(Exception):
    pass


class AuthUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Identity:
    uid: str


def token_segment(value: str) -> dict:
    try:
        segment = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        if not isinstance(segment, dict):
            raise ValueError
        return segment
    except (ValueError, UnicodeError) as error:
        raise InvalidToken from error


class FirebaseVerifier:
    def __init__(self, client: httpx.AsyncClient, project: str, emulator: str = ""):
        self.client, self.project, self.emulator = client, project, emulator
        self._certs = {}
        self._expires = 0.0
        self._retry_after = 0.0
        self._lock = asyncio.Lock()

    async def certificates(self):
        async with self._lock:
            now = time.monotonic()
            if now < self._expires:
                return self._certs
            if now < self._retry_after:
                raise AuthUnavailable
            try:
                async with asyncio.timeout(CERT_FETCH_TIMEOUT):
                    response = await self.client.get(CERT_URL)
                    response.raise_for_status()
                    certs = response.json()
                    if not isinstance(certs, dict) or not certs or not all(
                        isinstance(cert, str) and cert for cert in certs.values()
                    ):
                        raise ValueError
            except (httpx.HTTPError, TimeoutError, ValueError) as error:
                self._retry_after = time.monotonic() + CERT_FAILURE_COOLDOWN
                raise AuthUnavailable from error
            max_age = re.search(r"\bmax-age=(\d+)", response.headers.get("cache-control", ""))
            lifetime = min(int(max_age[1]), 3600) if max_age else 60
            self._certs, self._expires = certs, time.monotonic() + lifetime
            self._retry_after = 0.0
            return certs

    async def verify(self, token: str) -> Identity:
        try:
            async with asyncio.timeout(VERIFY_TIMEOUT):
                return await self._verify(token)
        except TimeoutError as error:
            raise AuthUnavailable from error

    async def _verify(self, token: str) -> Identity:
        if not self.project:
            raise AuthUnavailable
        if len(token) > 4096 or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*", token):
            raise InvalidToken
        header, payload, _ = token.split(".")
        if self.emulator:
            # This route is allowed exclusively for loopback demo projects.
            try:
                result = await self.client.post(
                    f"http://{self.emulator}/identitytoolkit.googleapis.com/v1/accounts:lookup?key=demo",
                    json={"idToken": token},
                )
                if 400 <= result.status_code < 500:
                    raise InvalidToken
                result.raise_for_status()
                claims = token_segment(payload)
                users = result.json().get("users", [])
                if not users or users[0].get("localId") != claims.get("sub"):
                    raise InvalidToken
                if users[0].get("disabled"):
                    raise InvalidToken
            except (httpx.HTTPError, TimeoutError, ValueError, AttributeError) as error:
                raise AuthUnavailable from error
        else:
            unverified = token_segment(header)
            if unverified.get("alg") != "RS256" or not isinstance(unverified.get("kid"), str):
                raise InvalidToken
            certs = await self.certificates()
            try:
                claims = jwt.decode(token, certs=certs, audience=self.project)
            except (auth_errors.GoogleAuthError, ValueError, TypeError) as error:
                raise InvalidToken from error

        uid = claims.get("sub")
        firebase = claims.get("firebase")
        auth_time = claims.get("auth_time")
        if (claims.get("aud") != self.project
                or claims.get("iss") != f"https://securetoken.google.com/{self.project}"
                or not isinstance(uid, str) or not 1 <= len(uid) <= 128
                or not isinstance(auth_time, int) or not 0 < auth_time <= time.time() + 5
                or not isinstance(firebase, dict)
                or firebase.get("sign_in_provider") not in {"google.com", "password"}):
            raise InvalidToken
        return Identity(uid)
