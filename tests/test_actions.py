"""The three actions."""

from datetime import timedelta

import pytest

from custom_components.apcoa_flow.api import API
from custom_components.apcoa_flow.const import DOMAIN
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .conftest import PLACE, session

START = "sessions/startParking"


async def call(hass, action, car, answer=True, **data):
    """Run an action."""
    return await hass.services.async_call(
        DOMAIN,
        action,
        {"device_id": car, **data},
        blocking=True,
        return_response=answer,
    )


async def test_a_car_is_parked_for_the_whole_free_time(hass, apcoa, car):
    answer = await call(hass, "start_parking", car, location=PLACE)
    assert answer["car_park"] == "Supermarket"
    assert answer["end"].startswith("2026-12-22T09:40:00")
    [body] = apcoa.sent(START)
    assert (body["spaceId"], body["licensePlateId"]) == ("s1", "v2")
    assert body["startDate"] == "2026-12-22T15:40:00.000Z"
    assert body["endDate"] == "2026-12-22T17:40:00.000Z"
    assert body["paymentMethodId"] == "hosted-checkout"
    [quote] = apcoa.asked("prices")
    assert (quote["LicensePlateId"], quote["Duration"]) == ("v2", "7200")
    assert quote["StartDate"] == body["startDate"]


async def test_a_given_duration_is_quoted_and_started(hass, apcoa, car):
    await call(hass, "start_parking", car, location=PLACE, duration={"minutes": 30})
    assert apcoa.asked("prices")[0]["Duration"] == "1800"
    assert apcoa.sent(START)[0]["endDate"] == "2026-12-22T16:10:00.000Z"


async def test_the_default_method_is_named_without_a_payment_page(hass, apcoa, car):
    apcoa.answers["paymentMethods"] = [
        {"id": "old", "flow": "saved", "isDefault": False},
        {"id": "card", "flow": "saved", "isDefault": True},
    ]
    apcoa.load()
    await call(hass, "start_parking", car, location=PLACE)
    assert apcoa.sent(START)[0]["paymentMethodId"] == "card"


@pytest.mark.parametrize("price", ["PLN 0.01", "PLN 5.00", "PLN 1,200.00", "EUR 10.00"])
async def test_a_priced_stay_is_never_started(hass, apcoa, car, price):
    apcoa.answers["prices"] = {"totalPrice": price}
    apcoa.load()
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "start_parking", car, location=PLACE)
    assert error.value.translation_key == "not_free"
    assert apcoa.sent(START) == []


@pytest.mark.parametrize("price", [None, "", "free", "PLN x"])
async def test_an_unreadable_price_starts_nothing(hass, apcoa, car, price):
    apcoa.answers["prices"] = {"totalPrice": price}
    apcoa.load()
    with pytest.raises(HomeAssistantError):
        await call(hass, "start_parking", car, location=PLACE)
    assert apcoa.sent(START) == []


@pytest.mark.parametrize(
    ("path", "change", "key"),
    [
        ("search", {"spaces": []}, "no_car_park"),
        ("search", {"spaces": [{"id": "s1", "distance": 0.16}]}, "no_car_park"),
        ("spaces/s1", {"ctaButtonType": "none"}, "cannot_start"),
        ("spaces/s1", {"sessionsStartAutomatically": True}, "cannot_start"),
        ("spaces/s1", {"defaultLengthOfStayInMinutes": None}, "no_usual_time"),
        ("paymentMethods", [], "no_payment_method"),
    ],
)
async def test_what_stops_a_start_is_named(hass, apcoa, car, path, change, key):
    if path == "spaces/s1":
        change = apcoa.answers[path] | change
    apcoa.answers[path] = change
    apcoa.load()
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "start_parking", car, location=PLACE)
    assert error.value.translation_key == key
    assert apcoa.sent(START) == []


async def test_a_wider_radius_reaches_further(hass, apcoa, car):
    apcoa.answers["search"]["spaces"][0]["distance"] = 0.16
    apcoa.load()
    assert await call(hass, "start_parking", car, location=PLACE, radius=200)


async def test_a_start_that_waits_for_money_is_an_error(hass, apcoa, car):
    apcoa.answers[START] = {"id": None, "pendingId": "x"}
    apcoa.load()
    with pytest.raises(HomeAssistantError) as error:
        await call(hass, "start_parking", car, location=PLACE)
    assert error.value.translation_key == "not_confirmed"


async def test_a_start_without_an_answer_is_sent_once_and_checked(hass, apcoa, car):
    sent = []

    async def runs_but_does_not_answer(method, url, data):
        sent.append(data)
        apcoa.answers["sessions"] = [session()]
        apcoa.load()
        raise TimeoutError

    apcoa.mock.post(API + START, side_effect=runs_but_does_not_answer)
    apcoa.mock._mocks.insert(0, apcoa.mock._mocks.pop())
    with pytest.raises(HomeAssistantError):
        await call(hass, "start_parking", car, location=PLACE)
    assert len(sent) == 1
    assert apcoa.sent(START) == []
    assert (
        hass.states.get("sensor.abc2_parking_end").state == "2026-12-22T17:40:00+00:00"
    )


async def test_apcoas_own_words_reach_the_user(hass, apcoa, car):
    apcoa.mock.post(API + START, status=400, json={"message": "Already started."})
    apcoa.mock._mocks.insert(0, apcoa.mock._mocks.pop())
    with pytest.raises(HomeAssistantError) as error:
        await call(hass, "start_parking", car, location=PLACE)
    assert error.value.translation_placeholders == {"error": "Already started."}


async def test_a_check_answers_and_starts_nothing(hass, apcoa, car):
    answer = await call(hass, "check_parking", car, location=PLACE)
    assert answer.pop("end").startswith("2026-12-22T09:40:00")
    assert answer == {
        "can_start": True,
        "reason": None,
        "car_park": "Supermarket",
        "distance": 30,
        "price": 0.0,
        "currency": "PLN",
    }
    assert apcoa.sent(START) == []


@pytest.mark.parametrize(
    ("path", "change", "reason"),
    [
        ("prices", {"totalPrice": "PLN 5.00"}, "not_free"),
        ("sessions", [session()], "already_parked"),
        ("paymentMethods", [], "no_payment_method"),
        (
            "spaces/s1",
            {
                "id": "s1",
                "name": "Supermarket",
                "defaultLengthOfStayInMinutes": 90,
                "ctaButtonType": "none",
            },
            "cannot_start",
        ),
    ],
)
async def test_a_check_names_what_would_stop_a_start(
    hass, apcoa, car, path, change, reason
):
    apcoa.answers[path] = change
    apcoa.load()
    answer = await call(hass, "check_parking", car, location=PLACE)
    assert (answer["can_start"], answer["reason"]) == (False, reason)
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "start_parking", car, location=PLACE)
    assert error.value.translation_key == reason
    assert apcoa.sent(START) == []


async def test_another_cars_parking_does_not_stop_a_start(hass, apcoa, car):
    apcoa.answers["sessions"] = [session(car="v1")]
    apcoa.load()
    assert await call(hass, "start_parking", car, location=PLACE)


async def test_only_this_cars_parking_is_stopped(hass, apcoa, car):
    apcoa.answers["sessions"] = [session(car="v1")]
    apcoa.load()
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "stop_parking", car, answer=False)
    assert error.value.translation_key == "not_parked"
    apcoa.answers["sessions"] = [session()]
    apcoa.load()
    await call(hass, "stop_parking", car, answer=False)
    assert len(apcoa.sent("sessions/stopParking/p1")) == 1


async def test_only_parking_is_stopped(hass, apcoa, car):
    charging = session() | {"id": "c1", "type": "Charging"}
    apcoa.answers["sessions"] = [charging]
    apcoa.load()
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "stop_parking", car, answer=False)
    assert error.value.translation_key == "not_parked"
    apcoa.answers["sessions"] = [charging, session()]
    apcoa.load()
    await call(hass, "stop_parking", car, answer=False)
    assert len(apcoa.sent("sessions/stopParking/p1")) == 1


async def test_a_device_that_is_no_car_is_refused(hass, apcoa, entry):
    with pytest.raises(ServiceValidationError) as error:
        await call(hass, "stop_parking", "nothing", answer=False)
    assert error.value.translation_key == "not_one_car"


async def test_a_car_can_be_named_by_any_of_its_entities(hass, apcoa, entry):
    data = {"entity_id": "sensor.abc2_car_park", "location": PLACE}
    await hass.services.async_call(DOMAIN, "start_parking", data, blocking=True)
    assert apcoa.sent(START)[0]["licensePlateId"] == "v2"


async def test_two_cars_at_once_are_refused(hass, apcoa, entry):
    data = {
        "entity_id": ["sensor.abc2_car_park", "sensor.red_car_car_park"],
        "location": PLACE,
    }
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(DOMAIN, "start_parking", data, blocking=True)
    assert error.value.translation_key == "not_one_car"
    assert apcoa.sent(START) == []


async def test_the_editor_offers_the_actions_for_a_car(hass, entry, car):
    from homeassistant.components.websocket_api.automation import (
        async_get_services_for_target,
    )

    offered = await async_get_services_for_target(hass, {"device_id": [car]}, True)
    assert {name for name in offered if name.startswith(DOMAIN)} == {
        "apcoa_flow.check_parking",
        "apcoa_flow.start_parking",
        "apcoa_flow.stop_parking",
    }


def test_durations_are_whole_times():
    from custom_components.apcoa_flow.services import DURATION

    assert DURATION({"hours": 1}) == timedelta(hours=1)
