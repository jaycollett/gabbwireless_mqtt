"""Async client for the Gabb cloud API.

A self-contained aiohttp client with no dependencies outside Home Assistant's
bundled libraries. It talks to two Gabb services:

* ``gabbid.gabbcloud.com`` for sign-in, token refresh and the list of lines
  (one line per child device) on the account.
* ``location.gabbcloud.com`` for the latest location report of each device.

The API is undocumented. Protocol notes, all confirmed against a live account:

* Sign-in takes ``{"username", "password"}`` and returns a 15 minute access
  token and a 30 day refresh token, both JWTs. Wrong credentials are HTTP 422.
* Refresh takes ``{"token": <refresh token>}`` and rotates both tokens. The
  caller can keep the refresh token across restarts, so a restart costs one
  refresh and not a full sign-in.
* Data requests need only ``Authorization: Bearer <access token>``.

Only the sign-in endpoint turning the password down is an authentication
failure. A 403 anywhere, or a 401 that survives a fresh sign-in, says nothing
about the password (a firewall or an IP block answers the same way), so those
are connection errors and the caller simply tries again later.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import datetime
import json
import logging
from collections.abc import Callable
from typing import Any

import aiohttp

from .const import VERSION

_LOGGER = logging.getLogger(__name__)

GABB_ID_URL = "https://gabbid.gabbcloud.com"
LOCATION_URL = "https://location.gabbcloud.com"

LOGIN_URL = f"{GABB_ID_URL}/v3/device/login/parent"
REFRESH_URL = f"{GABB_ID_URL}/v3/device/login/refresh"
LINES_URL = f"{GABB_ID_URL}/v3/device/account/devices/full"
LOCATIONS_URL = f"{LOCATION_URL}/api/location/get-all"

USER_AGENT = f"gabb_wireless-homeassistant/{VERSION}"

REQUEST_TIMEOUT = 20
# Refresh this long before the access token expires, so a request never goes
# out with a token that is about to lapse.
TOKEN_EXPIRY_MARGIN = datetime.timedelta(seconds=120)
# Used when the access token carries no readable expiry.
FALLBACK_TOKEN_LIFETIME = datetime.timedelta(minutes=10)

# Sign-in answers 422 for wrong credentials; 401 is treated the same way.
# Refresh answers 401 for a token it does not accept.
_LOGIN_REJECTED = (401, 422)
_UNAUTHORIZED = (401,)


class GabbApiError(Exception):
    """Base exception for Gabb API errors."""


class GabbAuthError(GabbApiError):
    """Raised when the account credentials are rejected."""


class GabbConnectionError(GabbApiError):
    """Raised when the Gabb API cannot be reached or returns garbage."""


class _TokenRejected(GabbApiError):
    """Raised internally when the refresh token is turned down."""


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _token_expiry(token: str) -> datetime.datetime:
    """Read the ``exp`` claim of a JWT without verifying it."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        return datetime.datetime.fromtimestamp(
            float(claims["exp"]), datetime.timezone.utc
        )
    except (
        IndexError,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
        OSError,
        binascii.Error,
    ):
        return _utcnow() + FALLBACK_TOKEN_LIFETIME


class GabbApiClient:
    """Minimal async client for the Gabb cloud API."""

    def __init__(
        self,
        username: str,
        password: str,
        session: aiohttp.ClientSession,
        *,
        refresh_token: str | None = None,
        on_refresh_token: Callable[[str], None] | None = None,
    ) -> None:
        """Initialize the client. No I/O happens here.

        ``refresh_token`` is one kept from an earlier run. ``on_refresh_token``
        is called with every new refresh token so the caller can store it.
        """
        self._username = username
        self._password = password
        self._session = session
        self._access_token: str | None = None
        self._refresh_token: str | None = refresh_token or None
        self._access_expires: datetime.datetime | None = None
        self._on_refresh_token = on_refresh_token
        # Every sign-in and refresh happens under this lock, so concurrent
        # requests share one renewal and never race each other.
        self._token_lock = asyncio.Lock()

    @property
    def _token_expiring(self) -> bool:
        if self._access_token is None or self._access_expires is None:
            return True
        return self._access_expires - TOKEN_EXPIRY_MARGIN <= _utcnow()

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        bearer: str | None = None,
    ) -> tuple[int, Any]:
        """Perform a request and return ``(status, decoded JSON or None)``.

        Bodies are never logged here: sign-in and refresh responses carry
        tokens and account details.
        """
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if json_body is not None:
            headers["Content-Type"] = "application/json"
        if bearer is not None:
            headers["Authorization"] = f"Bearer {bearer}"
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                async with self._session.request(
                    method, url, json=json_body, headers=headers
                ) as response:
                    status = response.status
                    try:
                        body = await response.json(content_type=None)
                    except (aiohttp.ContentTypeError, ValueError):
                        body = None
        except TimeoutError as err:
            raise GabbConnectionError(f"Timeout talking to {url}") from err
        except aiohttp.ClientError as err:
            raise GabbConnectionError(
                f"Error talking to {url}: {type(err).__name__}"
            ) from err
        return status, body

    def _store_tokens(self, body: Any) -> None:
        access = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(access, str) or not access:
            raise GabbConnectionError(
                "Gabb sign-in response did not contain an access token"
            )
        self._access_token = access
        self._access_expires = _token_expiry(access)
        refresh = body.get("refresh_token")
        if isinstance(refresh, str) and refresh and refresh != self._refresh_token:
            self._refresh_token = refresh
            if self._on_refresh_token is not None:
                self._on_refresh_token(refresh)

    async def _login(self) -> None:
        status, body = await self._request(
            "POST",
            LOGIN_URL,
            json_body={"username": self._username, "password": self._password},
        )
        if status in _LOGIN_REJECTED:
            raise GabbAuthError(f"Gabb rejected the sign-in (HTTP {status})")
        if status >= 400:
            raise GabbConnectionError(f"Gabb sign-in failed with HTTP {status}")
        self._store_tokens(body)

    async def _refresh(self) -> None:
        status, body = await self._request(
            "POST", REFRESH_URL, json_body={"token": self._refresh_token}
        )
        if status in _LOGIN_REJECTED:
            raise _TokenRejected(f"Refresh token rejected (HTTP {status})")
        if status >= 400:
            raise GabbConnectionError(f"Gabb token refresh failed with HTTP {status}")
        self._store_tokens(body)

    async def _renew(self) -> bool:
        """Get a new access token: refresh if possible, otherwise sign in.

        Returns True when the token came from a full sign-in.
        """
        if self._refresh_token:
            try:
                await self._refresh()
            except _TokenRejected:
                _LOGGER.debug("Refresh token rejected; signing in again")
                self._refresh_token = None
            else:
                return False
        await self._login()
        return True

    async def async_login(self) -> None:
        """Sign in with the account credentials and store the tokens."""
        async with self._token_lock:
            await self._login()

    async def _async_get(self, url: str) -> Any:
        """GET a resource with the access token.

        A 401 is answered with a token refresh and then with a full sign-in.
        If the token from a fresh sign-in is turned down as well, the password
        is evidently fine and something else is wrong, so that is reported as
        a connection error.
        """
        signed_in = False
        async with self._token_lock:
            if self._token_expiring:
                signed_in = await self._renew()
            token = self._access_token

        status, body = await self._request("GET", url, bearer=token)

        if status in _UNAUTHORIZED and not signed_in:
            _LOGGER.debug("Access token rejected (HTTP %s); renewing", status)
            async with self._token_lock:
                # Another request may have renewed while this one waited.
                if self._access_token == token:
                    signed_in = await self._renew()
                token = self._access_token
            status, body = await self._request("GET", url, bearer=token)

        if status in _UNAUTHORIZED and not signed_in:
            _LOGGER.debug("Renewed token rejected (HTTP %s); signing in", status)
            async with self._token_lock:
                self._refresh_token = None
                await self._login()
                token = self._access_token
            status, body = await self._request("GET", url, bearer=token)

        if status in _UNAUTHORIZED:
            raise GabbConnectionError(
                f"Gabb turned down a token from a fresh sign-in (HTTP {status})"
            )
        if status >= 400:
            raise GabbConnectionError(f"Gabb API returned HTTP {status} for {url}")
        if body is None:
            raise GabbConnectionError(f"Gabb API returned a non-JSON response for {url}")
        return body

    async def async_get_lines(self) -> list[dict[str, Any]]:
        """Return the lines on the account, one per child device."""
        body = await self._async_get(LINES_URL)
        lines = body.get("lines") if isinstance(body, dict) else None
        if not isinstance(lines, list):
            raise GabbConnectionError("Gabb device list response had no lines")
        return [
            line for line in lines if isinstance(line, dict) and line.get("gabb_id")
        ]

    async def async_get_locations(self) -> list[dict[str, Any]]:
        """Return the latest location report of each device.

        The ``force`` query parameter is deliberately not sent.
        """
        body = await self._async_get(LOCATIONS_URL)
        if not isinstance(body, list):
            raise GabbConnectionError("Gabb location response was not a list")
        return [
            record
            for record in body
            if isinstance(record, dict) and record.get("gabb_id")
        ]
