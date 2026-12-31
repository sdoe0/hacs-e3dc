"""E3DC Button platform."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
import logging
from typing import Any, Final

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import E3DCCoordinator
from .mypv_entity import (
    BUTTONS as MYPV_BUTTONS,
    MyPvBoostButton,
    async_add_mypv_entities,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True, frozen=True)
class E3DCButtonEntityDescription(ButtonEntityDescription):
    """Derived helper for advanced configs."""

    icon: str | None = None
    async_press_action: (
        Callable[[E3DCCoordinator], Coroutine[Any, Any, bool]] | None
    ) = None


BUTTONS: Final[tuple[E3DCButtonEntityDescription, ...]] = (
    E3DCButtonEntityDescription(
        key="confirm-errors",
        translation_key="confirm-errors",
        icon="mdi:alert-circle-check-outline",
        entity_category=EntityCategory.CONFIG,
        async_press_action=lambda coordinator: coordinator.async_send_command(
            "EMS_REQ_CONFIRM_ERRORS"
        ),
    ),
    # These interrupt the operation of the E3DC, so they have to be enabled first.
    E3DCButtonEntityDescription(
        key="restart-application",
        translation_key="restart-application",
        icon="mdi:restart",
        device_class=ButtonDeviceClass.RESTART,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        async_press_action=lambda coordinator: coordinator.async_send_command(
            "SYS_REQ_RESTART_APPLICATION"
        ),
    ),
    E3DCButtonEntityDescription(
        key="reboot",
        translation_key="reboot",
        icon="mdi:restart-alert",
        device_class=ButtonDeviceClass.RESTART,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        async_press_action=lambda coordinator: coordinator.async_send_command(
            "SYS_REQ_SYSTEM_REBOOT"
        ),
    ),
    E3DCButtonEntityDescription(
        key="check-for-updates",
        translation_key="check-for-updates",
        icon="mdi:update",
        device_class=ButtonDeviceClass.UPDATE,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        async_press_action=lambda coordinator: coordinator.async_send_command(
            "UM_REQ_CHECK_FOR_UPDATES"
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Initialize Button Platform."""
    assert isinstance(entry.unique_id, str)
    coordinator: E3DCCoordinator = hass.data[DOMAIN][entry.unique_id]

    entities: list[E3DCButton] = [
        E3DCButton(coordinator, description, entry.unique_id) for description in BUTTONS
    ]

    for wallbox in coordinator.wallboxes:
        # Get the UID & Key for the given wallbox
        device_info = wallbox["deviceInfo"]
        unique_id = wallbox["key"]
        wallbox_key = wallbox["key"]

        wallbox_toggle_wallbox_phases_description = E3DCButtonEntityDescription(
            key=f"{wallbox_key}-toggle-wallbox-phases",
            translation_key="wallbox-toggle-wallbox-phases",
            icon="mdi:sine-wave",
            async_press_action=lambda coordinator, index=wallbox["index"]: (
                coordinator.async_toggle_wallbox_phases(index)
            ),
        )
        entities.append(
            E3DCButton(
                coordinator,
                wallbox_toggle_wallbox_phases_description,
                unique_id,
                device_info,
            )
        )

        wallbox_toggle_wallbox_charging_description = E3DCButtonEntityDescription(
            key=f"{wallbox_key}-toggle-wallbox-charging",
            translation_key="wallbox-toggle-wallbox-charging",
            icon="mdi:car-electric",
            async_press_action=lambda coordinator, index=wallbox["index"]: (
                coordinator.async_toggle_wallbox_charging(index)
            ),
        )
        entities.append(
            E3DCButton(
                coordinator,
                wallbox_toggle_wallbox_charging_description,
                unique_id,
                device_info,
            )
        )

    async_add_entities(entities)
    async_add_mypv_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda coordinator, serial: [
            MyPvBoostButton(coordinator, serial, description)
            for description in MYPV_BUTTONS
        ],
    )


class E3DCButton(CoordinatorEntity, ButtonEntity):
    """Custom E3DC Button Implementation."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: E3DCCoordinator,
        description: E3DCButtonEntityDescription,
        uid: str,
        device_info: DeviceInfo | None = None,
    ) -> None:
        """Initialize the Button."""
        super().__init__(coordinator)
        self.coordinator: E3DCCoordinator = coordinator
        self.entity_description: E3DCButtonEntityDescription = description
        self._attr_unique_id = f"{uid}_{description.key}"
        self._has_custom_icons: bool = self.entity_description.icon is not None
        if device_info is not None:
            self._deviceInfo = device_info
        else:
            self._deviceInfo = self.coordinator.device_info()

    @property
    def icon(self) -> str | None:
        """Return icon reference."""
        if self._has_custom_icons:
            return self.entity_description.icon

        return self._attr_icon

    async def async_press(self, **kwargs: Any) -> None:
        """Press the button asynchronnously."""
        if self.entity_description.async_press_action is not None:
            await self.entity_description.async_press_action(self.coordinator)

    @property
    def device_info(self) -> DeviceInfo:
        """Return the device information."""
        return self._deviceInfo
