"""Tests for the Gabb Wireless config, reauth and options flows."""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gabb_wireless.api import GabbAuthError, GabbConnectionError
from custom_components.gabb_wireless.const import DOMAIN

USER_INPUT = {"username": "Parent@Example.com", "password": "hunter2"}
CLIENT = "custom_components.gabb_wireless.config_flow.GabbApiClient"


@contextmanager
def mock_validation(login=None, lines=({"gabb_id": "g"},)):
    """Patch sign-in and the device list used to validate credentials."""
    with (
        patch(f"{CLIENT}.async_login", AsyncMock(side_effect=login)) as mock_login,
        patch(
            f"{CLIENT}.async_get_lines", AsyncMock(return_value=list(lines))
        ) as mock_lines,
        patch("custom_components.gabb_wireless.async_setup_entry", return_value=True),
    ):
        yield mock_login, mock_lines


async def _start_user_flow(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_user_flow_success(hass: HomeAssistant) -> None:
    """A valid sign-in creates a version 2 entry keyed by the lowercased username."""
    result = await _start_user_flow(hass)
    with mock_validation() as (mock_login, mock_lines):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Parent@Example.com"
    assert result["data"] == USER_INPUT
    assert result["result"].unique_id == "parent@example.com"
    assert result["result"].version == 2
    assert result["result"].minor_version == 2
    mock_login.assert_awaited_once()
    mock_lines.assert_awaited_once()


@pytest.mark.parametrize(
    ("login_error", "lines", "expected"),
    [
        (GabbAuthError, ({"gabb_id": "g"},), "invalid_auth"),
        (GabbConnectionError, ({"gabb_id": "g"},), "cannot_connect"),
        (RuntimeError, ({"gabb_id": "g"},), "unknown"),
        (None, (), "no_devices"),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant, login_error, lines, expected
) -> None:
    """Each failure shows its own error and the form can be resubmitted."""
    result = await _start_user_flow(hass)
    with mock_validation(login=login_error, lines=lines):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}

    with mock_validation():
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_device_list_failure(hass: HomeAssistant) -> None:
    """A failure while listing devices is a connection error, not no_devices."""
    result = await _start_user_flow(hass)
    with mock_validation() as (_, mock_lines):
        mock_lines.side_effect = GabbConnectionError
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_flow_already_configured(hass: HomeAssistant) -> None:
    """The same account (case-insensitive) cannot be added twice."""
    MockConfigEntry(
        domain=DOMAIN, unique_id="parent@example.com", data=USER_INPUT, version=2
    ).add_to_hass(hass)

    result = await _start_user_flow(hass)
    with mock_validation():
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def _start_reauth(hass: HomeAssistant) -> tuple[MockConfigEntry, dict]:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="parent@example.com",
        data={
            "username": "parent@example.com",
            "password": "old",
            "refresh_token": "stale",
        },
        version=2,
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    return entry, result


async def test_reauth_updates_password(hass: HomeAssistant) -> None:
    """Reauth stores the new password; it does not require devices."""
    entry, result = await _start_reauth(hass)
    with mock_validation(lines=()) as (mock_login, mock_lines):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": "new"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    # The new password is stored and the old refresh token is dropped.
    assert entry.data == {
        "username": "parent@example.com",
        "password": "new",
        "refresh_token": None,
    }
    mock_login.assert_awaited_once()
    mock_lines.assert_not_awaited()


@pytest.mark.parametrize(
    ("login_error", "expected"),
    [
        (GabbAuthError, "invalid_auth"),
        (GabbConnectionError, "cannot_connect"),
        (RuntimeError, "unknown"),
    ],
)
async def test_reauth_errors_keep_old_password(
    hass: HomeAssistant, login_error, expected
) -> None:
    entry, result = await _start_reauth(hass)
    with mock_validation(login=login_error):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": "wrong"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}
    assert entry.data["password"] == "old"


async def test_options_flow_clamps_interval(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="parent@example.com", data=USER_INPUT, version=2
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 120}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {"scan_interval": 120}


async def test_reauth_on_a_loaded_entry_reloads_it_quietly(
    hass: HomeAssistant, caplog
) -> None:
    """Reauth on a running entry reloads it once and logs no deprecation."""
    from .conftest import load_fixture
    from .test_init import make_entry, mock_api

    lines = load_fixture("devices_full.json")["lines"]
    locations = load_fixture("location_get_all.json")
    entry = make_entry(hass)
    with mock_api(lines, locations) as (get_lines, _):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is config_entries.ConfigEntryState.LOADED
        first = entry.runtime_data

        result = await entry.start_reauth_flow(hass)
        assert result["step_id"] == "reauth_confirm"
        caplog.clear()
        with patch(f"{CLIENT}.async_login", AsyncMock()) as mock_login:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"password": "new"}
            )
            await hass.async_block_till_done()

        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "reauth_successful"
        mock_login.assert_awaited_once()
        assert entry.data["password"] == "new"
        assert entry.data.get("refresh_token") is None
        # Reloaded exactly once: a new coordinator, one more line fetch.
        assert entry.state is config_entries.ConfigEntryState.LOADED
        assert entry.runtime_data is not first
        assert get_lines.await_count == 2

    for record in caplog.records:
        message = record.getMessage().lower()
        assert "deprecat" not in message, message
        assert "create a bug report" not in message, message
        assert "async_update_reload_and_abort" not in message, message
