"""An event for each time a car's parking begins or ends."""

from __future__ import annotations

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ApcoaConfigEntry, Parking
from .entity import CarEntity

PARKED = "parked"
ENDED = "ended"

PARKING = EventEntityDescription(
    key="parking", translation_key="parking", event_types=[PARKED, ENDED]
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ApcoaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the event of every car."""
    entry.runtime_data.for_each_car(
        entry,
        lambda car: async_add_entities(
            [ParkingEvent(entry.runtime_data, car, PARKING)]
        ),
    )


class ParkingEvent(CarEntity, EventEntity):
    """Says that a car was parked, or that its parking ended.

    It compares what runs now with what ran before, so it also tells of a parking
    started in the app. What runs when Home Assistant starts is not news.
    """

    _before: Parking | None = None

    async def async_added_to_hass(self) -> None:
        """Take what runs now as known."""
        self._before = self.parking
        await super().async_added_to_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Tell what has changed."""
        before, now = self._before, self.parking
        self._before = now
        if (before and before.id) != (now and now.id):
            if before:
                self._tell(ENDED, before)
            if now:
                self._tell(PARKED, now)
        super()._handle_coordinator_update()

    def _tell(self, what: str, parking: Parking) -> None:
        end = parking.end.isoformat() if parking.end else None
        self._trigger_event(what, {"car_park": parking.name, "end": end})
        self.async_write_ha_state()
