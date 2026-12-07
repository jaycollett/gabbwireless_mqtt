"""Fixtures for the Gabb Wireless custom integration tests.

These tests require pytest-homeassistant-custom-component. Every value in the
fixture files is made up; the files only mirror the shape of the Gabb cloud
API responses.
"""

import base64
import copy
import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

# Make the repo root importable so `custom_components.gabb_wireless` resolves.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

FIXTURES = Path(__file__).parent / "fixtures"

GABB_ID = "11111111-1111-4111-8111-111111111111"
ENTRY_DATA = {"username": "parent@example.com", "password": "hunter2"}


def load_fixture(name: str) -> Any:
    """Load a JSON fixture by file name."""
    return json.loads((FIXTURES / name).read_text())


def make_jwt(expires_in: float = 900) -> str:
    """Build an unsigned token with an ``exp`` claim, like the API's JWTs."""

    def _segment(data: dict[str, Any]) -> str:
        raw = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
        return raw.rstrip("=")

    claims = {"exp": time.time() + expires_in, "type": "access"}
    return f"{_segment({'alg': 'none'})}.{_segment(claims)}.signature"


def token_response(expires_in: float = 900, refresh: str = "refresh-1") -> dict:
    """A sign-in or refresh response body."""
    return {
        "access_token": make_jwt(expires_in),
        "refresh_token": refresh,
        "account": {"security_pin": "0000", "first_name": "Pat"},
    }


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading custom integrations in all tests."""
    yield


@pytest.fixture
def lines() -> list[dict[str, Any]]:
    """The lines of the devices/full fixture."""
    return copy.deepcopy(load_fixture("devices_full.json")["lines"])


@pytest.fixture
def locations() -> list[dict[str, Any]]:
    """The records of the location get-all fixture."""
    return copy.deepcopy(load_fixture("location_get_all.json"))
