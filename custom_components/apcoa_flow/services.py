"""The actions: check, start and stop a parking.

Nothing here ever pays. A parking is started only when APCOA quotes zero for the
whole time.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_LATITUDE, ATTR_LONGITUDE
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.target import (
    TargetSelection,
    async_extract_referenced_entity_ids,
)
from homeassistant.util import dt as dt_util

from .api import ApcoaAuthError, ApcoaClient, ApcoaError, read_price
from .const import DEFAULT_RADIUS, DOMAIN
from .coordinator import ApcoaCoordinator, Parking

ATTR_LOCATION = "location"
ATTR_DURATION = "duration"
ATTR_RADIUS = "radius"

DURATION = vol.All(cv.positive_time_period, vol.Range(min=timedelta(minutes=1)))
CAR_SCHEMA = vol.Schema(cv.TARGET_SERVICE_FIELDS)
PLACE_SCHEMA = CAR_SCHEMA.extend(
    {
        vol.Required(ATTR_LOCATION): vol.Schema(
            {
                vol.Required(ATTR_LATITUDE): cv.latitude,
                vol.Required(ATTR_LONGITUDE): cv.longitude,
            },
            extra=vol.REMOVE_EXTRA,
        ),
        vol.Optional(ATTR_DURATION): DURATION,
        vol.Optional(ATTR_RADIUS, default=DEFAULT_RADIUS): vol.All(
            vol.Coerce(int), vol.Range(min=1)
        ),
    }
)


@dataclass(frozen=True)
class Offer:
    """What APCOA offers a car at a location from now on."""

    space_id: str
    car_park: str
    distance: int
    startable: bool
    start: datetime
    end: datetime
    price: Decimal
    currency: str


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    hass.services.async_register(
        DOMAIN, "check_parking", _check, PLACE_SCHEMA, SupportsResponse.ONLY
    )
    hass.services.async_register(
        DOMAIN, "start_parking", _start, PLACE_SCHEMA, SupportsResponse.OPTIONAL
    )
    hass.services.async_register(DOMAIN, "stop_parking", _stop, CAR_SCHEMA)


async def _check(call: ServiceCall) -> ServiceResponse:
    """Try everything a start does, short of starting."""
    coordinator, car_id = _car(call)
    async with _asking(coordinator):
        offer = await _offer(coordinator.client, car_id, call.data)
        reason = None
        try:
            await _ready(coordinator.client, car_id, offer)
        except ServiceValidationError as err:
            reason = err.translation_key
    return {
        "can_start": reason is None,
        "reason": reason,
        "car_park": offer.car_park,
        "distance": offer.distance,
        "price": float(offer.price),
        "currency": offer.currency,
        "end": dt_util.as_local(offer.end).isoformat(),
    }


async def _start(call: ServiceCall) -> ServiceResponse:
    """Start a free parking."""
    coordinator, car_id = _car(call)
    client = coordinator.client
    async with _asking(coordinator):
        offer = await _offer(client, car_id, call.data)
        method = await _ready(client, car_id, offer)
        try:
            started = await client.start(
                offer.space_id, car_id, offer.start, offer.end, method
            )
        finally:
            # Also after an error: a start that got no answer may still run.
            await coordinator.async_refresh()
        if not started or not started.get("id"):
            raise _failed("not_confirmed")
    return {
        "car_park": offer.car_park,
        "end": dt_util.as_local(offer.end).isoformat(),
    }


async def _stop(call: ServiceCall) -> None:
    """End a running parking."""
    coordinator, car_id = _car(call)
    async with _asking(coordinator):
        parking = await _running(coordinator.client, car_id)
        if parking is None:
            raise _invalid("not_parked")
        try:
            await coordinator.client.stop(parking.id)
        finally:
            await coordinator.async_refresh()


def _car(call: ServiceCall) -> tuple[ApcoaCoordinator, str]:
    """Return the account and APCOA's id of the one car the action targets."""
    entities = er.async_get(call.hass)
    selected = async_extract_referenced_entity_ids(
        call.hass, TargetSelection(call.data)
    )
    device_ids = set(selected.referenced_devices)
    for entity_id in selected.referenced | selected.indirectly_referenced:
        if (entity := entities.async_get(entity_id)) and entity.device_id:
            device_ids.add(entity.device_id)
    cars = []
    for device_id in device_ids:
        device = dr.async_get(call.hass).async_get(device_id)
        if device is None or device.config_entry_id is None:
            continue
        entry = call.hass.config_entries.async_get_entry(device.config_entry_id)
        if entry is None or entry.domain != DOMAIN:
            continue
        if entry.state is not ConfigEntryState.LOADED:
            raise _invalid("not_loaded")
        cars += [
            (entry.runtime_data, key)
            for domain, key in device.identifiers
            if domain == DOMAIN
        ]
    if len(cars) != 1:
        raise _invalid("not_one_car")
    return cars[0]


async def _offer(client: ApcoaClient, car_id: str, asked: dict[str, Any]) -> Offer:
    """Return the offer of the car park nearest to the asked location."""
    location = asked[ATTR_LOCATION]
    found = await client.search(location[ATTR_LATITUDE], location[ATTR_LONGITUDE])
    # APCOA gives the distance in kilometres.
    distance = round(float(found[0]["distance"]) * 1000) if found else None
    if distance is None or distance > asked[ATTR_RADIUS]:
        raise _invalid("no_car_park", radius=str(asked[ATTR_RADIUS]))
    space = await client.space(found[0]["id"])
    duration = asked.get(ATTR_DURATION)
    if duration is None:
        minutes = space.get("defaultLengthOfStayInMinutes")
        if not minutes:
            raise _invalid("no_usual_time", car_park=space["name"])
        duration = timedelta(minutes=minutes)
    start = dt_util.utcnow().replace(microsecond=0)
    price, currency = read_price(
        await client.price(space["id"], car_id, start, int(duration.total_seconds()))
    )
    return Offer(
        space_id=space["id"],
        car_park=space["name"],
        distance=distance,
        startable=space.get("ctaButtonType") == "startParking"
        and not space.get("sessionsStartAutomatically"),
        start=start,
        end=start + duration,
        price=price,
        currency=currency,
    )


async def _running(client: ApcoaClient, car_id: str) -> Parking | None:
    """Return the car's running parking, asked for now."""
    for session in await client.sessions():
        if (
            session.get("type") == "Parking"
            and (session.get("vehicle") or {}).get("id") == car_id
        ):
            return Parking.read(session)
    return None


async def _ready(client: ApcoaClient, car_id: str, offer: Offer) -> str:
    """Return the payment method to start with, or raise what is in the way."""
    if not offer.startable:
        raise _invalid("cannot_start", car_park=offer.car_park)
    if parking := await _running(client, car_id):
        raise _invalid("already_parked", car_park=parking.name)
    if offer.price != 0:
        price = f"{offer.price} {offer.currency}"
        raise _invalid("not_free", car_park=offer.car_park, price=price)
    return await _payment_method(client)


async def _payment_method(client: ApcoaClient) -> str:
    """Return the payment method to name, which APCOA demands even at zero.

    The payment page comes first, because nothing can be taken through it
    without the owner. A saved card is named only when there is no such page.
    """
    methods = await client.payment_methods()
    if not methods:
        raise _invalid("no_payment_method")
    methods.sort(
        key=lambda one: (one.get("flow") != "hostedCheckout", not one.get("isDefault"))
    )
    return methods[0]["id"]


@asynccontextmanager
async def _asking(coordinator: ApcoaCoordinator) -> AsyncIterator[None]:
    """Turn APCOA's errors into ones Home Assistant shows."""
    try:
        yield
    except ApcoaAuthError as err:
        coordinator.config_entry.async_start_reauth(coordinator.hass)
        raise _failed("login_refused") from err
    except ApcoaError as err:
        raise _failed("apcoa_error", error=str(err)) from err
    except (KeyError, TypeError, ValueError) as err:
        raise _failed("apcoa_error", error=f"unexpected answer, {err!r}") from err


def _invalid(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def _failed(key: str, **placeholders: str) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )
