"""E3DC Time platform."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import E3DCCoordinator
from .idle_period_entity import (
    IdlePeriodStart,
    IdlePeriodStop,
    async_add_idle_period_entities,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Initialize Time Platform."""
    assert isinstance(entry.unique_id, str)
    coordinator: E3DCCoordinator = hass.data[DOMAIN][entry.unique_id]
    async_add_idle_period_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda coordinator, number: [
            IdlePeriodStart(coordinator, number),
            IdlePeriodStop(coordinator, number),
        ],
    )
