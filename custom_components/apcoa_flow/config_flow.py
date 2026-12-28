"""Adding an APCOA FLOW account."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import ApcoaAuthError, ApcoaClient, ApcoaError
from .const import CONF_REFRESH_TOKEN, DOMAIN

_LOGGER = logging.getLogger(__name__)

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class ApcoaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Asks for the login and checks it."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add an account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].replace(" ", "")
            data = await self._sign_in(username, user_input[CONF_PASSWORD], errors)
            if data:
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=username, data=data)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_USERNAME): str,
                        vol.Required(CONF_PASSWORD): PASSWORD,
                    }
                ),
                user_input,
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """APCOA has refused the kept login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            data = await self._sign_in(
                entry.data[CONF_USERNAME], user_input[CONF_PASSWORD], errors
            )
            if data:
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD}),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )

    async def _sign_in(
        self, username: str, password: str, errors: dict[str, str]
    ) -> dict[str, Any] | None:
        """Return what to keep of a login that works, else name the error."""
        client = ApcoaClient(async_get_clientsession(self.hass), username, password)
        try:
            profile = await client.profile()
            await self.async_set_unique_id(profile["userId"])
        except ApcoaAuthError:
            errors["base"] = "invalid_auth"
        except ApcoaError:
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected answer from APCOA")
            errors["base"] = "unknown"
        else:
            return {
                CONF_USERNAME: username,
                CONF_PASSWORD: password,
                CONF_REFRESH_TOKEN: client.refresh_token,
            }
        return None
