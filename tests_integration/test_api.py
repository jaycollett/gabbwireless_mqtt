"""Tests for the Gabb cloud API client."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

import aiohttp
import pytest

from custom_components.gabb_wireless.api import (
    LINES_URL,
    LOCATIONS_URL,
    LOGIN_URL,
    REFRESH_URL,
    USER_AGENT,
    GabbApiClient,
    GabbAuthError,
    GabbConnectionError,
)
from custom_components.gabb_wireless.const import VERSION

from .conftest import load_fixture, token_response


class FakeResponse:
    """The slice of aiohttp.ClientResponse the client uses."""

    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self._body = body

    async def json(self, content_type: str | None = None) -> Any:
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    async def __aenter__(self) -> FakeResponse:
        # Yield like a real network call, so concurrent requests interleave.
        await asyncio.sleep(0)
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class FakeSession:
    """Serves queued responses per URL and records every request."""

    def __init__(self) -> None:
        self.queues: dict[str, list[Any]] = defaultdict(list)
        self.calls: list[dict[str, Any]] = []

    def add(self, url: str, status: int = 200, body: Any = None) -> None:
        self.queues[url].append((status, body))

    def add_error(self, url: str, error: Exception) -> None:
        self.queues[url].append(error)

    def request(self, method: str, url: str, *, json=None, headers=None):
        self.calls.append(
            {"method": method, "url": url, "json": json, "headers": dict(headers)}
        )
        if not self.queues[url]:
            raise AssertionError(f"unexpected request to {url}")
        item = self.queues[url].pop(0)
        if isinstance(item, Exception):
            raise item
        return FakeResponse(*item)

    def urls(self) -> list[str]:
        return [call["url"] for call in self.calls]


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def client(session: FakeSession) -> GabbApiClient:
    return GabbApiClient("parent@example.com", "hunter2", session)


async def test_login_sends_username_and_password_only(session, client) -> None:
    """Sign-in posts the credentials with a plain user agent and no app keys."""
    session.add(LOGIN_URL, body=token_response())
    await client.async_login()

    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["json"] == {"username": "parent@example.com", "password": "hunter2"}
    assert call["headers"]["User-Agent"] == USER_AGENT == (
        f"gabb_wireless-homeassistant/{VERSION}"
    )
    assert "Authorization" not in call["headers"]
    assert "api-key" not in {name.lower() for name in call["headers"]}


@pytest.mark.parametrize("status", [401, 422])
async def test_login_rejected_raises_auth_error(session, client, status) -> None:
    """Wrong credentials (HTTP 422 on the live service) are an auth error."""
    session.add(LOGIN_URL, status=status, body={"result": "Invalid username or password"})
    with pytest.raises(GabbAuthError):
        await client.async_login()


async def test_login_server_error_raises_connection_error(session, client) -> None:
    session.add(LOGIN_URL, status=503, body=None)
    with pytest.raises(GabbConnectionError):
        await client.async_login()


async def test_login_without_token_raises_connection_error(session, client) -> None:
    session.add(LOGIN_URL, body={"result": "something else"})
    with pytest.raises(GabbConnectionError):
        await client.async_login()


@pytest.mark.parametrize("error", [aiohttp.ClientError("boom"), TimeoutError()])
async def test_network_failure_raises_connection_error(session, client, error) -> None:
    session.add_error(LOGIN_URL, error)
    with pytest.raises(GabbConnectionError):
        await client.async_login()


async def test_get_lines_and_locations(session, client) -> None:
    """Both data calls sign in once, send the bearer token, and parse the body."""
    tokens = token_response()
    session.add(LOGIN_URL, body=tokens)
    session.add(LINES_URL, body=load_fixture("devices_full.json"))
    session.add(LOCATIONS_URL, body=load_fixture("location_get_all.json"))

    lines = await client.async_get_lines()
    locations = await client.async_get_locations()

    assert [line["sku"] for line in lines] == ["gabb-watch-3e-silver"]
    assert locations[0]["battery_level"] == 88
    assert session.urls() == [LOGIN_URL, LINES_URL, LOCATIONS_URL]
    for call in session.calls[1:]:
        assert call["method"] == "GET"
        assert call["headers"]["Authorization"] == f"Bearer {tokens['access_token']}"
    # The force parameter is never sent.
    assert "force" not in session.calls[2]["url"]


async def test_lines_without_gabb_id_are_dropped(session, client) -> None:
    session.add(LOGIN_URL, body=token_response())
    session.add(LINES_URL, body={"lines": [{"sku": "x"}, "junk", {"gabb_id": "g"}]})
    assert await client.async_get_lines() == [{"gabb_id": "g"}]


@pytest.mark.parametrize(
    ("url", "method", "body"),
    [
        (LINES_URL, "async_get_lines", {"unexpected": True}),
        (LINES_URL, "async_get_lines", ValueError("not json")),
        (LOCATIONS_URL, "async_get_locations", {"errors": []}),
    ],
)
async def test_unexpected_payload_raises_connection_error(
    session, client, url, method, body
) -> None:
    session.add(LOGIN_URL, body=token_response())
    session.add(url, body=body)
    with pytest.raises(GabbConnectionError):
        await getattr(client, method)()


async def test_expiring_token_is_refreshed_before_the_request(session, client) -> None:
    """A token inside the expiry margin is refreshed with {"token": ...} first."""
    session.add(LOGIN_URL, body=token_response(expires_in=30, refresh="refresh-1"))
    await client.async_login()

    renewed = token_response(refresh="refresh-2")
    session.add(REFRESH_URL, body=renewed)
    session.add(LOCATIONS_URL, body=[])
    await client.async_get_locations()

    assert session.urls() == [LOGIN_URL, REFRESH_URL, LOCATIONS_URL]
    assert session.calls[1]["json"] == {"token": "refresh-1"}
    assert session.calls[2]["headers"]["Authorization"] == (
        f"Bearer {renewed['access_token']}"
    )


async def test_valid_token_is_reused(session, client) -> None:
    session.add(LOGIN_URL, body=token_response())
    session.add(LOCATIONS_URL, body=[])
    session.add(LOCATIONS_URL, body=[])
    await client.async_get_locations()
    await client.async_get_locations()
    assert session.urls() == [LOGIN_URL, LOCATIONS_URL, LOCATIONS_URL]


async def test_rejected_refresh_falls_back_to_login(session, client) -> None:
    session.add(LOGIN_URL, body=token_response(expires_in=30))
    await client.async_login()

    session.add(REFRESH_URL, status=401, body={"message": "Unable to Parse Refresh token"})
    session.add(LOGIN_URL, body=token_response())
    session.add(LOCATIONS_URL, body=[])
    await client.async_get_locations()

    assert session.urls() == [LOGIN_URL, REFRESH_URL, LOGIN_URL, LOCATIONS_URL]


async def test_401_triggers_refresh_then_retry(session, client) -> None:
    session.add(LOGIN_URL, body=token_response())
    await client.async_login()
    session.add(LOCATIONS_URL, status=401, body={"message": "Unauthorized"})
    session.add(REFRESH_URL, body=token_response(refresh="refresh-2"))
    session.add(LOCATIONS_URL, body=load_fixture("location_get_all.json"))

    assert len(await client.async_get_locations()) == 1
    assert session.urls() == [LOGIN_URL, LOCATIONS_URL, REFRESH_URL, LOCATIONS_URL]


async def test_401_after_refresh_triggers_full_login(session, client) -> None:
    session.add(LOGIN_URL, body=token_response())
    await client.async_login()
    session.add(LOCATIONS_URL, status=401, body=None)
    session.add(REFRESH_URL, body=token_response(refresh="refresh-2"))
    session.add(LOCATIONS_URL, status=401, body=None)
    session.add(LOGIN_URL, body=token_response(refresh="refresh-3"))
    session.add(LOCATIONS_URL, body=[])

    assert await client.async_get_locations() == []
    assert session.urls() == [
        LOGIN_URL,
        LOCATIONS_URL,
        REFRESH_URL,
        LOCATIONS_URL,
        LOGIN_URL,
        LOCATIONS_URL,
    ]


async def test_401_after_a_fresh_sign_in_is_a_connection_error(session, client) -> None:
    """A good password and a token still turned down is not an auth failure."""
    session.add(LOGIN_URL, body=token_response())
    await client.async_login()
    session.add(LOCATIONS_URL, status=401, body=None)
    session.add(REFRESH_URL, body=token_response())
    session.add(LOCATIONS_URL, status=401, body=None)
    session.add(LOGIN_URL, body=token_response())
    session.add(LOCATIONS_URL, status=401, body=None)

    with pytest.raises(GabbConnectionError):
        await client.async_get_locations()
    assert session.urls() == [
        LOGIN_URL,
        LOCATIONS_URL,
        REFRESH_URL,
        LOCATIONS_URL,
        LOGIN_URL,
        LOCATIONS_URL,
    ]


async def test_401_right_after_signing_in_is_not_retried(session) -> None:
    """With no token yet the client signs in; a 401 on that token ends it."""
    client = GabbApiClient("parent@example.com", "hunter2", session)
    session.add(LOGIN_URL, body=token_response())
    session.add(LOCATIONS_URL, status=401, body=None)

    with pytest.raises(GabbConnectionError):
        await client.async_get_locations()
    assert session.urls() == [LOGIN_URL, LOCATIONS_URL]


async def test_403_on_a_data_call_is_a_connection_error(session, client) -> None:
    """A 403 (firewall, IP block) says nothing about the tokens or password."""
    session.add(LOGIN_URL, body=token_response())
    await client.async_login()
    session.add(LOCATIONS_URL, status=403, body=None)

    with pytest.raises(GabbConnectionError):
        await client.async_get_locations()
    # No refresh and no second sign-in were attempted.
    assert session.urls() == [LOGIN_URL, LOCATIONS_URL]


async def test_403_on_sign_in_is_a_connection_error(session, client) -> None:
    session.add(LOGIN_URL, status=403, body=None)
    with pytest.raises(GabbConnectionError):
        await client.async_login()


async def test_403_on_refresh_is_a_connection_error(session, client) -> None:
    """A blocked refresh keeps the refresh token and does not sign in again."""
    session.add(LOGIN_URL, body=token_response(expires_in=30))
    await client.async_login()
    session.add(REFRESH_URL, status=403, body=None)

    with pytest.raises(GabbConnectionError):
        await client.async_get_locations()
    assert session.urls() == [LOGIN_URL, REFRESH_URL]


async def test_password_rejected_during_renewal_raises_auth_error(
    session, client
) -> None:
    """A changed password surfaces as an auth error, not a connection error."""
    session.add(LOGIN_URL, body=token_response())
    await client.async_login()
    session.add(LOCATIONS_URL, status=401, body=None)
    session.add(REFRESH_URL, status=401, body=None)
    session.add(LOGIN_URL, status=422, body={"result": "Invalid username or password"})

    with pytest.raises(GabbAuthError):
        await client.async_get_locations()


async def test_server_error_on_data_call_raises_connection_error(
    session, client
) -> None:
    session.add(LOGIN_URL, body=token_response())
    session.add(LOCATIONS_URL, status=500, body=None)
    with pytest.raises(GabbConnectionError):
        await client.async_get_locations()


async def test_unreadable_token_expiry_uses_fallback_lifetime(session, client) -> None:
    """A token that is not a JWT is still usable for the fallback lifetime."""
    session.add(LOGIN_URL, body={"access_token": "opaque", "refresh_token": "r"})
    session.add(LOCATIONS_URL, body=[])
    await client.async_get_locations()
    assert session.urls() == [LOGIN_URL, LOCATIONS_URL]


async def test_stored_refresh_token_avoids_a_full_sign_in(session) -> None:
    """A refresh token kept from an earlier run is used instead of signing in."""
    client = GabbApiClient(
        "parent@example.com", "hunter2", session, refresh_token="kept"
    )
    session.add(REFRESH_URL, body=token_response(refresh="rotated"))
    session.add(LOCATIONS_URL, body=[])
    await client.async_get_locations()
    assert session.urls() == [REFRESH_URL, LOCATIONS_URL]
    assert session.calls[0]["json"] == {"token": "kept"}


async def test_stale_stored_refresh_token_falls_back_to_sign_in(session) -> None:
    client = GabbApiClient(
        "parent@example.com", "hunter2", session, refresh_token="expired"
    )
    session.add(REFRESH_URL, status=401, body={"message": "expired"})
    session.add(LOGIN_URL, body=token_response())
    session.add(LOCATIONS_URL, body=[])
    await client.async_get_locations()
    assert session.urls() == [REFRESH_URL, LOGIN_URL, LOCATIONS_URL]


async def test_new_refresh_tokens_are_reported_to_the_caller(session) -> None:
    """Each rotated refresh token is handed over once, for storing."""
    stored: list[str] = []
    client = GabbApiClient(
        "parent@example.com", "hunter2", session, on_refresh_token=stored.append
    )
    session.add(LOGIN_URL, body=token_response(expires_in=30, refresh="refresh-1"))
    session.add(REFRESH_URL, body=token_response(expires_in=30, refresh="refresh-2"))
    session.add(REFRESH_URL, body=token_response(refresh="refresh-2"))
    session.add(LOCATIONS_URL, body=[])
    session.add(LOCATIONS_URL, body=[])
    await client.async_login()
    await client.async_get_locations()
    await client.async_get_locations()
    assert stored == ["refresh-1", "refresh-2"]


async def test_concurrent_requests_share_one_renewal(session) -> None:
    """Two requests arriving with no valid token cause a single refresh."""
    client = GabbApiClient(
        "parent@example.com", "hunter2", session, refresh_token="kept"
    )
    session.add(REFRESH_URL, body=token_response(refresh="rotated"))
    session.add(LOCATIONS_URL, body=[])
    session.add(LINES_URL, body={"lines": []})
    await asyncio.gather(client.async_get_locations(), client.async_get_lines())
    assert session.urls().count(REFRESH_URL) == 1
    assert LOGIN_URL not in session.urls()


async def test_concurrent_401s_share_one_renewal(session) -> None:
    """When two requests are both rejected, only the first one renews."""
    session.add(LOGIN_URL, body=token_response())
    client = GabbApiClient("parent@example.com", "hunter2", session)
    await client.async_login()

    session.add(LOCATIONS_URL, status=401, body=None)
    session.add(LINES_URL, status=401, body=None)
    session.add(REFRESH_URL, body=token_response(refresh="rotated"))
    session.add(LOCATIONS_URL, body=[])
    session.add(LINES_URL, body={"lines": []})
    await asyncio.gather(client.async_get_locations(), client.async_get_lines())
    assert session.urls().count(REFRESH_URL) == 1
    assert session.urls().count(LOGIN_URL) == 1
