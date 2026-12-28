"""What the APCOA account holds now: the cars and their running parkings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ApcoaAuthError, ApcoaClient, ApcoaError, read_moment
from .const import DOMAIN, UPDATE_INTERVAL

_LOGGER = logging.getLogger(__name__)

type ApcoaConfigEntry = ConfigEntry[ApcoaCoordinator]


@dataclass(frozen=True)
class Parking:
    """A running parking. `end` is None when APCOA has set no end."""

    id: str
    name: str
    start: datetime
    end: datetime | None

    @classmethod
    def read(cls, session: dict[str, Any]) -> Parking:
        """Read a parking from APCOA's session."""
        end = session.get("endDate")
        return cls(
            id=session["id"],
            name=session["space"]["name"],
            start=read_moment(session["startDate"]),
            end=read_moment(end) if end else None,
        )


@dataclass(frozen=True)
class Car:
    """A car of the account."""

    id: str
    name: str
    plate: str
    parking: Parking | None


class ApcoaCoordinator(DataUpdateCoordinator[dict[str, Car]]):
    """Reads the account. The data is its cars by their id."""

    config_entry: ApcoaConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ApcoaConfigEntry, client: ApcoaClient
    ) -> None:
        """Take the account's client."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self._forget_end: CALLBACK_TYPE | None = None
        entry.async_on_unload(self._stop_waiting)

    def for_each_car(self, entry: ApcoaConfigEntry, add: Callable[[str], None]) -> None:
        """Call `add` for every car, also for one added to the account later."""
        known: set[str] = set()

        @callback
        def add_new_cars() -> None:
            known.intersection_update(self.data)
            for car_id in self.data.keys() - known:
                known.add(car_id)
                add(car_id)

        add_new_cars()
        entry.async_on_unload(self.async_add_listener(add_new_cars))

    @callback
    def _stop_waiting(self) -> None:
        """Forget the end that is waited for."""
        if self._forget_end:
            self._forget_end()
            self._forget_end = None

    @callback
    def _wait_for_next_end(self, cars: dict[str, Car]) -> None:
        """Have the entities look again when the next parking ends.

        A parking may run out between two reads.
        """

        @callback
        def ended(_: datetime) -> None:
            self._forget_end = None
            self.async_update_listeners()
            self._wait_for_next_end(self.data)

        self._stop_waiting()
        now = dt_util.utcnow()
        ends = [
            car.parking.end
            for car in cars.values()
            if car.parking and car.parking.end and car.parking.end > now
        ]
        if ends:
            self._forget_end = async_track_point_in_utc_time(
                self.hass, ended, min(ends)
            )

    async def _async_update_data(self) -> dict[str, Car]:
        cars = await self._read()
        self._wait_for_next_end(cars)
        return cars

    async def _read(self) -> dict[str, Car]:
        """Read the cars and their running parkings."""
        try:
            vehicles = await self.client.vehicles()
            sessions = await self.client.sessions()
            parkings = {
                session["vehicle"]["id"]: Parking.read(session)
                for session in sessions
                if session.get("vehicle") and session.get("type") == "Parking"
            }
            return {
                vehicle["id"]: Car(
                    id=vehicle["id"],
                    name=vehicle.get("description") or vehicle["licensePlate"],
                    plate=vehicle["licensePlate"],
                    parking=parkings.get(vehicle["id"]),
                )
                for vehicle in vehicles
            }
        except ApcoaAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ApcoaError as err:
            raise UpdateFailed(str(err)) from err
        except (KeyError, TypeError, ValueError) as err:
            raise UpdateFailed(f"APCOA's answer has changed: {err!r}") from err
