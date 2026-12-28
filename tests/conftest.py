"""An APCOA that answers from memory."""

from datetime import UTC, datetime
import re

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.apcoa_flow.api import API, LOGIN
from custom_components.apcoa_flow.const import DOMAIN
from homeassistant.helpers import device_registry as dr

NOW = datetime(2026, 12, 22, 15, 40, tzinfo=UTC)
PLACE = {"latitude": 52.0, "longitude": 21.0}
TOKENS = {"access_token": "a1", "refresh_token": "r1", "expires_in": 3600}


def session(car="v2", end="2026-12-22T17:40:00Z"):
    """A running parking as APCOA writes one."""
    return {
        "id": "p1",
        "type": "Parking",
        "startDate": "2026-12-22T15:40:00.6667498Z",
        "endDate": end,
        "space": {"id": "s1", "name": "Supermarket"},
        "vehicle": {"id": car},
    }


class Apcoa:
    """The answers, which a test may change, and the requests that were sent."""

    def __init__(self, mock):
        self.mock = mock
        self.answers = {
            "users/profile": {"userId": "u1"},
            "vehicles": [
                {"id": "v1", "licensePlate": "ABC1", "description": "Red car"},
                {"id": "v2", "licensePlate": "ABC2", "description": None},
            ],
            "sessions": [],
            "search": {
                "spaces": [{"id": "s1", "name": "Supermarket", "distance": 0.03}]
            },
            "spaces/s1": {
                "id": "s1",
                "name": "Supermarket",
                "defaultLengthOfStayInMinutes": 120,
                "ctaButtonType": "startParking",
                "sessionsStartAutomatically": False,
            },
            "prices": {"totalPrice": "PLN 0.00"},
            "paymentMethods": [
                {"id": "card", "flow": "saved", "isDefault": True},
                {"id": "hosted-checkout", "flow": "hostedCheckout", "isDefault": False},
            ],
            "sessions/startParking": {"id": "p1"},
        }
        self.load()

    def load(self):
        """Put the answers in place."""
        self.mock.clear_requests()
        self.mock.post(LOGIN, json=TOKENS)
        for path, answer in self.answers.items():
            method = "post" if path == "sessions/startParking" else "get"
            url = re.compile(re.escape(API + path) + r"(\?.*)?$")
            getattr(self.mock, method)(url, json=answer)
        self.mock.post(API + "sessions/stopParking/p1", status=204)

    def sent(self, path):
        """The bodies of the writes sent to `path`."""
        return [
            data
            for method, url, data, _ in self.mock.mock_calls
            if method.lower() == "post" and str(url) == API + path
        ]

    def asked(self, path):
        """The queries of the reads of `path`."""
        return [
            dict(url.query)
            for method, url, _, _ in self.mock.mock_calls
            if method.lower() == "get" and str(url).split("?")[0] == API + path
        ]


@pytest.fixture(autouse=True)
def custom_integrations(enable_custom_integrations):
    """Let Home Assistant load this integration."""


@pytest.fixture
def apcoa(aioclient_mock, freezer):
    """APCOA at 15:40 UTC."""
    freezer.move_to(NOW)
    return Apcoa(aioclient_mock)


@pytest.fixture
async def entry(hass, apcoa):
    """An account that is set up."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="u1",
        data={"username": "+48123456789", "password": "secret"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
async def car(hass, entry):
    """The device of the car v2."""
    return (
        dr.async_get(hass)
        .async_get_device_by_identifier((DOMAIN, "v2"), entry.entry_id)
        .id
    )
