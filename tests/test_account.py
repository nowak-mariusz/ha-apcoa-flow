"""Signing in, the sensors, and the cars of the account."""

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.apcoa_flow.api import API, LOGIN
from custom_components.apcoa_flow.const import DOMAIN, UPDATE_INTERVAL
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER
from homeassistant.helpers import device_registry as dr

from .conftest import TOKENS, session

LOGIN_DATA = {"username": "+48 123 456 789", "password": "secret"}


async def refresh(hass, freezer):
    """Let the next read of the account come."""
    freezer.tick(UPDATE_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_an_account_is_added(hass, apcoa):
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=LOGIN_DATA
    )
    assert flow["type"] == "create_entry"
    assert flow["data"] == {
        "username": "+48123456789",
        "password": "secret",
        "refresh_token": "r1",
    }
    await hass.async_block_till_done()


async def test_the_same_account_is_not_added_twice(hass, apcoa, entry):
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=LOGIN_DATA
    )
    assert flow["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ({"status": 400}, "invalid_auth"),
        ({"status": 500}, "cannot_connect"),
        ({"exc": TimeoutError()}, "cannot_connect"),
    ],
)
async def test_a_failed_login_can_be_repeated(hass, apcoa, reply, error):
    apcoa.mock.clear_requests()
    apcoa.mock.post(LOGIN, **reply)
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=LOGIN_DATA
    )
    assert flow["errors"] == {"base": error}
    apcoa.load()
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], LOGIN_DATA)
    assert flow["type"] == "create_entry"
    await hass.async_block_till_done()


async def test_a_refused_login_asks_for_the_password(hass, apcoa, entry, freezer):
    apcoa.mock.clear_requests()
    apcoa.mock.post(LOGIN, status=400)
    freezer.tick(3600)
    entry.runtime_data.client._access_token = None
    await refresh(hass, freezer)
    [flow] = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH
    apcoa.load()
    done = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"password": "new"}
    )
    assert done["reason"] == "reauth_successful"
    assert entry.data["password"] == "new"
    await hass.async_block_till_done()


async def test_the_kept_key_is_used_before_the_password(hass, apcoa, entry):
    assert entry.data["refresh_token"] == "r1"
    apcoa.load()
    assert await hass.config_entries.async_reload(entry.entry_id)
    [login] = [d for m, u, d, _ in apcoa.mock.mock_calls if str(u) == LOGIN]
    assert login["grant_type"] == "refresh_token"


async def test_an_ended_token_is_renewed_and_the_request_repeated(hass, apcoa, entry):
    apcoa.mock.clear_requests()
    apcoa.mock.post(LOGIN, json=TOKENS | {"access_token": "a2"})
    apcoa.mock.get(API + "vehicles", status=403, json={"code": "Unauthenticated"})
    client = entry.runtime_data.client
    with pytest.raises(Exception, match="HTTP 403"):
        await client.vehicles()
    reads = [h for m, u, _, h in apcoa.mock.mock_calls if str(u) == API + "vehicles"]
    assert [h["Authorization"] for h in reads] == ["Bearer a1", "Bearer a2"]


async def test_the_sensor_shows_a_parking_started_elsewhere(
    hass, apcoa, entry, freezer
):
    assert hass.states.get("sensor.abc2_parking_end").state == "unknown"
    apcoa.answers["sessions"] = [session()]
    apcoa.load()
    await refresh(hass, freezer)
    state = hass.states.get("sensor.abc2_parking_end")
    assert state.state == "2026-12-22T17:40:00+00:00"
    assert hass.states.get("sensor.abc2_car_park").state == "Supermarket"
    assert state.attributes["car_park"] == "Supermarket"
    assert hass.states.get("sensor.red_car_car_park").state == "not_parked"
    assert hass.states.get("sensor.red_car_parking_end").state == "unknown"


async def test_each_parking_ends_on_time_between_two_reads(hass, apcoa, entry, freezer):
    apcoa.answers["sessions"] = [
        session(end="2026-12-22T15:46:30Z"),
        session(car="v1", end="2026-12-22T15:47:30Z") | {"id": "p2"},
    ]
    apcoa.load()
    await refresh(hass, freezer)
    seen = []
    for moment in ("15:46:29", "15:46:31", "15:47:31"):
        freezer.move_to(f"2026-12-22T{moment}Z")
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        seen.append(
            [
                hass.states.get(f"sensor.{car}_car_park").state
                for car in ("abc2", "red_car")
            ]
        )
    assert seen == [
        ["Supermarket", "Supermarket"],
        ["not_parked", "Supermarket"],
        ["not_parked", "not_parked"],
    ]
    state = hass.states.get("sensor.abc2_parking_end")
    assert state.state == "unknown"
    assert state.attributes["car_park"] is None


async def test_events_tell_of_a_parking_started_elsewhere(hass, apcoa, entry, freezer):
    told = []
    hass.bus.async_listen(
        "state_changed",
        lambda event: (
            told.append(event.data["new_state"].attributes)
            if event.data["entity_id"] == "event.abc2_parking"
            else None
        ),
    )

    def news():
        seen = [(one.get("event_type"), one.get("car_park")) for one in told]
        told.clear()
        return seen

    apcoa.answers["sessions"] = [session()]
    apcoa.load()
    await refresh(hass, freezer)
    assert told[0]["end"] == "2026-12-22T17:40:00+00:00"
    assert news() == [("parked", "Supermarket")]
    await refresh(hass, freezer)
    assert news() == []
    apcoa.answers["sessions"] = [session() | {"id": "p2"}]
    apcoa.load()
    await refresh(hass, freezer)
    assert news() == [("ended", "Supermarket"), ("parked", "Supermarket")]
    freezer.move_to("2026-12-22T17:41:00Z")
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert news() == [("ended", "Supermarket")]


async def test_a_parking_that_runs_at_the_start_is_not_news(hass, apcoa, entry):
    apcoa.answers["sessions"] = [session()]
    apcoa.load()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.abc2_car_park").state == "Supermarket"
    assert hass.states.get("event.abc2_parking").state == "unknown"


async def test_a_parking_without_an_end_still_says_where(hass, apcoa, entry, freezer):
    apcoa.answers["sessions"] = [session(end=None)]
    apcoa.load()
    await refresh(hass, freezer)
    assert hass.states.get("sensor.abc2_car_park").state == "Supermarket"
    state = hass.states.get("sensor.abc2_parking_end")
    assert state.state == "unknown"
    assert state.attributes["car_park"] == "Supermarket"


async def test_cars_come_and_go_with_the_account(hass, apcoa, entry, freezer):
    apcoa.answers["vehicles"] = [
        {"id": "v1", "licensePlate": "ABC1", "description": "Red car"},
        {"id": "v3", "licensePlate": "ABC3", "description": "Blue car"},
    ]
    apcoa.load()
    await refresh(hass, freezer)
    assert hass.states.get("sensor.blue_car_parking_end")
    assert hass.states.get("sensor.abc2_parking_end") is None
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert {device.name for device in devices} == {"Red car", "Blue car"}


async def test_an_account_is_unloaded(hass, entry):
    assert await hass.config_entries.async_unload(entry.entry_id)
