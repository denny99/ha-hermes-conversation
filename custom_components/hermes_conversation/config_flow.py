"""Config-Flow für Hermes Conversation."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_EXTRA_INSTRUCTIONS,
    CONF_HANDOFF,
    CONF_NOTIFY_SERVICE,
    CONF_REASONING_EFFORT,
    CONF_TIMEOUT,
    DEFAULT_HANDOFF,
    DEFAULT_NOTIFY_SERVICE,
    DEFAULT_REASONING_EFFORT,
    DEFAULT_TIMEOUT,
    DEFAULT_URL,
    DOMAIN,
    HANDOFF_MAX,
    LOGGER,
    REASONING_EFFORTS,
)
from .hermes_client import HermesAuthError, HermesClient, HermesConnectionError, HermesError


class HermesConfigFlow(ConfigFlow, domain=DOMAIN):
    """Fragt URL und API-Key der Hermes-API ab und prüft beides gegen /v1/models."""

    VERSION = 1
    MINOR_VERSION = 3

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            url = user_input[CONF_URL].rstrip("/")
            self._async_abort_entries_match({CONF_URL: url})
            client = HermesClient(async_get_clientsession(self.hass), url, user_input[CONF_API_KEY], DEFAULT_TIMEOUT)
            try:
                await client.validate()
            except HermesAuthError:
                errors["base"] = "invalid_auth"
            except HermesConnectionError:
                errors["base"] = "cannot_connect"
            except HermesError:
                LOGGER.exception("Unerwartete Antwort von Hermes")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(
                    title="Hermes",
                    data={CONF_URL: url, CONF_API_KEY: user_input[CONF_API_KEY]},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default=DEFAULT_URL): str,
                    vol.Required(CONF_API_KEY): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> HermesOptionsFlow:
        return HermesOptionsFlow()


class HermesOptionsFlow(OptionsFlow):
    """Übergabe aufs Handy, Laufzeitgrenze und zusätzliche Sprach-Instruktionen."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        options = self.config_entry.options
        # Legacy-Notify-Dienste (`notify.<name>`); eigene Werte erlaubt, falls einer gerade nicht geladen ist.
        notify_services = sorted(
            set(self.hass.services.async_services_for_domain("notify")) - {"send_message", "persistent_notification"}
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_REASONING_EFFORT, default=options.get(CONF_REASONING_EFFORT, DEFAULT_REASONING_EFFORT)
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=REASONING_EFFORTS, mode=selector.SelectSelectorMode.LIST)
                    ),
                    vol.Required(CONF_HANDOFF, default=options.get(CONF_HANDOFF, DEFAULT_HANDOFF)): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=5, max=HANDOFF_MAX, step=1, unit_of_measurement="s")
                    ),
                    vol.Required(
                        CONF_NOTIFY_SERVICE, default=options.get(CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICE)
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=notify_services, custom_value=True, mode=selector.SelectSelectorMode.DROPDOWN
                        )
                    ),
                    vol.Required(CONF_TIMEOUT, default=options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=60, max=1800, step=30, unit_of_measurement="s")
                    ),
                    vol.Optional(
                        CONF_EXTRA_INSTRUCTIONS,
                        description={"suggested_value": options.get(CONF_EXTRA_INSTRUCTIONS, "")},
                    ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
                }
            ),
        )
