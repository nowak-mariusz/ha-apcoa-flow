"""Where each car is parked, and until when."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ApcoaConfigEntry, Parking
from .entity import CarEntity

NOT_PARKED = "not_parked"


@dataclass(frozen=True, kw_only=True)
class ParkingSensorDescription(SensorEntityDescription):
    """A sensor and how it reads the running parking, None when there is none."""

    value: Callable[[Parking | None], str | datetime | None]
    attributes: Callable[[Parking | None], dict[str, Any]] | None = None


SENSORS = (
    ParkingSensorDescription(
        key="car_park",
        translation_key="car_park",
        value=lambda parking: parking.name if parking else NOT_PARKED,
    ),
    ParkingSensorDescription(
        key="parking_end",
        translation_key="parking_end",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda parking: parking.end if parking else None,
        # A dashboard badge reads one entity, so the end also says where.
        attributes=lambda parking: {
            "car_park": parking.name if parking else None,
            "started": parking.start if parking else None,
        },
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ApcoaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of every car."""
    entry.runtime_data.for_each_car(
        entry,
        lambda car: async_add_entities(
            ParkingSensor(entry.runtime_data, car, description)
            for description in SENSORS
        ),
    )


class ParkingSensor(CarEntity, SensorEntity):
    """One fact about a car's running parking."""

    entity_description: ParkingSensorDescription

    @property
    def native_value(self) -> str | datetime | None:
        """Return the fact."""
        return self.entity_description.value(self.parking)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return what goes with the fact."""
        if self.entity_description.attributes is None:
            return None
        return self.entity_description.attributes(self.parking)
