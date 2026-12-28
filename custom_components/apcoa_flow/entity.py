"""What every entity of a car shares."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import ApcoaCoordinator, Parking


class CarEntity(CoordinatorEntity[ApcoaCoordinator]):
    """An entity about a car's running parking."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: ApcoaCoordinator,
        car_id: str,
        description: EntityDescription,
    ) -> None:
        """Take the car and what to say about it."""
        super().__init__(coordinator)
        car = coordinator.data[car_id]
        self.entity_description = description
        self._car_id = car_id
        self._attr_unique_id = f"{car_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, car_id)},
            name=car.name,
            manufacturer="APCOA",
            model=car.plate,
        )

    @property
    def parking(self) -> Parking | None:
        """Return the parking, unless its time is up."""
        car = self.coordinator.data.get(self._car_id)
        parking = car.parking if car else None
        if parking and parking.end and parking.end <= dt_util.utcnow():
            return None
        return parking

    @property
    def available(self) -> bool:
        """Return whether the car is still in the account and APCOA answers."""
        return super().available and self._car_id in self.coordinator.data
