"""Fixtures für die HA-Integrationstests (pytest-homeassistant-custom-component)."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """custom_components/ in jedem Test laden."""
    yield


@pytest.fixture(autouse=True)
async def setup_homeassistant(hass: HomeAssistant) -> None:
    """Core-Komponente zuerst — conversation braucht deren exposed_entities."""
    assert await async_setup_component(hass, "homeassistant", {})
