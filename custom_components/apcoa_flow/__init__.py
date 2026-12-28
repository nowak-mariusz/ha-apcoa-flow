"""Free parking at the car parks run by APCOA."""

from __future__ import annotations

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import ApcoaClient
from .const import CONF_REFRESH_TOKEN, DOMAIN
from .coordinator import ApcoaConfigEntry, ApcoaCoordinator
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.EVENT, Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ApcoaConfigEntry) -> bool:
    """Set up one APCOA account."""

    @callback
    def keep(refresh_token: str) -> None:
        # Kept so that a restart does not wait for the slow login with a password.
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_REFRESH_TOKEN: refresh_token}
        )

    client = ApcoaClient(
        async_get_clientsession(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        entry.data.get(CONF_REFRESH_TOKEN),
        keep,
    )
    coordinator = ApcoaCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    @callback
    def drop_removed_cars() -> None:
        registry = dr.async_get(hass)
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            if not any((DOMAIN, car) in device.identifiers for car in coordinator.data):
                registry.async_remove_device(device.id)

    drop_removed_cars()
    entry.async_on_unload(coordinator.async_add_listener(drop_removed_cars))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ApcoaConfigEntry) -> bool:
    """Unload one APCOA account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
