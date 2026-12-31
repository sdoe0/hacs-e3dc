"""Settings of the E3DC and its wallboxes that consist of a single value.

RSCP has one request to read and another one to write each of them. All of them belong to
the user level in the tag list of E3DC or can be changed by the owner in the portal.

This module must not import Home Assistant, so that it can be used stand-alone.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import math
from typing import Any, Final

from e3dc._rscpTags import RscpTag, RscpType

from .rscp_item import RscpItem, answer_tag, build_request, parse_tag

# These errors are permanent. Others may be temporary, e.g. if a wallbox is switched off.
_PERMANENT_ERRORS: Final = (
    "RSCP_ERR_NOT_HANDLED",
    "RSCP_ERR_UNKNOWN_TAG",
    "RSCP_ERR_ACCESS_DENIED",
)


@dataclass(frozen=True)
class Setting:
    """A single value with the names of the requests to read and to write it.

    Several settings can share a value, then each one is a single bit of it.
    """

    key: str
    read: str
    write: str
    bit: int | None = None


SETTINGS: Final[tuple[Setting, ...]] = (
    # Idle periods
    Setting(
        "idle-periods-enabled",
        "EMS_REQ_GET_IDLE_PERIODS_ENABLE",
        "EMS_REQ_SET_IDLE_PERIODS_ENABLE",
    ),
    # Charging from the grid while the price is low
    Setting(
        "price-charging-enabled",
        "EMS_REQ_DPP_PRICE_BASED_BATTERY_CHARGE_ENABLED",
        "EMS_REQ_DPP_SET_BATTERY_CHARGE_ENABLED",
    ),
    Setting(
        "price-charging-limit",
        "EMS_REQ_DPP_PRICE_LIMIT_BATTERY",
        "EMS_REQ_DPP_SET_PRICE_LIMIT_BATTERY",
    ),
    Setting(
        "price-charging-soc",
        "EMS_REQ_DPP_SOC_BATTERY",
        "EMS_REQ_DPP_SET_SOC_BATTERY",
    ),
    *(
        Setting(
            f"price-charging-month-{month}",
            "EMS_REQ_DPP_MONTHS_ACTIVE",
            "EMS_REQ_DPP_SET_MONTHS_ACTIVE",
            bit=month - 1,
        )
        for month in range(1, 13)
    ),
    # Emergency power
    Setting("emergency-delay", "EMS_REQ_EP_DELAY", "EMS_REQ_SET_EP_DELAY"),
    Setting(
        "emergency-single-phase",
        "EMS_REQ_GET_PARTIAL_GRID",
        "EMS_REQ_SET_EP_PARTIAL_GRID",
    ),
    Setting(
        "emergency-wallbox-allowed",
        "EMS_REQ_GET_EP_WALLBOX_ALLOW",
        "EMS_REQ_SET_EP_WALLBOX_ALLOW",
    ),
    Setting(
        "emergency-wallbox-min-power",
        "EMS_REQ_GET_MIN_EP_WALLBOX_POWER_W",
        "EMS_REQ_SET_MIN_EP_WALLBOX_POWER_W",
    ),
    Setting(
        "emergency-wallbox-max-power",
        "EMS_REQ_GET_MAX_EP_WALLBOX_POWER_W",
        "EMS_REQ_SET_MAX_EP_WALLBOX_POWER_W",
    ),
    Setting(
        "emergency-wallbox-energy",
        "EMS_REQ_GET_EP_WALLBOX_ENERGY",
        "EMS_REQ_SET_EP_WALLBOX_ENERGY",
    ),
    # Priority of battery and wallbox
    Setting(
        "battery-before-car-soc",
        "EMS_REQ_GET_WB_CHARGE_BAT_UNTIL",
        "EMS_REQ_SET_WB_CHARGE_BAT_UNTIL",
    ),
    Setting(
        "error-buzzer",
        "EMS_REQ_ERROR_BUZZER_ENABLED",
        "EMS_REQ_SET_ERROR_BUZZER_ENABLED",
    ),
)

WALLBOX_SETTINGS: Final[tuple[Setting, ...]] = (
    Setting("abort-charging", "WB_REQ_ABORT_CHARGING", "WB_REQ_SET_ABORT_CHARGING"),
    Setting("charge-full", "WB_REQ_CHARGE_FULL", "WB_REQ_SET_CHARGE_FULL"),
    Setting(
        "charge-strategy",
        "WB_REQ_ACTIVE_CHARGE_STRATEGY",
        "WB_REQ_SET_ACTIVE_CHARGE_STRATEGY",
    ),
    Setting(
        "min-charge-current",
        "WB_REQ_MIN_CHARGE_CURRENT",
        "WB_REQ_SET_MIN_CHARGE_CURRENT",
    ),
    Setting(
        "charge-stop-hysteresis",
        "WB_REQ_CHARGE_STOP_HYSTERESIS",
        "WB_REQ_SET_CHARGE_STOP_HYSTERESIS",
    ),
    Setting("number-phases", "WB_REQ_NUMBER_PHASES", "WB_REQ_SET_NUMBER_PHASES"),
    Setting(
        "auto-phase-switch",
        "WB_REQ_AUTO_PHASE_SWITCH_ENABLED",
        "WB_REQ_SET_AUTO_PHASE_SWITCH_ENABLED",
    ),
    Setting("key-lock-mode", "WB_REQ_GET_KEY_LOCK_MODE", "WB_REQ_SET_KEY_LOCK_MODE"),
    Setting("auth-required", "WB_REQ_AUTH_REQUIRED", "WB_REQ_SET_AUTH_REQUIRED"),
    Setting(
        "rfid-reader", "WB_REQ_RFID_READER_ENABLED", "WB_REQ_SET_RFID_READER_ENABLED"
    ),
    Setting("bidi-mode", "WB_REQ_BIDI_MODE_ACTIVE", "WB_REQ_SET_BIDI_MODE_ACTIVE"),
    Setting("bidi-strategy", "WB_REQ_GET_BIC_MODE", "WB_REQ_SET_BIC_MODE"),
    Setting(
        "fallback-charging",
        "WB_REQ_CHARGE_IN_FALLBACK_MODE_ALLOWED",
        "WB_REQ_SET_CHARGE_IN_FALLBACK_MODE_ALLOWED",
    ),
    Setting(
        "fallback-current",
        "WB_REQ_MAX_CURRENT_FALLBACK",
        "WB_REQ_SET_MAX_CURRENT_FALLBACK",
    ),
    Setting("station-enabled", "WB_REQ_STATION_ENABLED", "WB_REQ_SET_STATION_ENABLED"),
    Setting("car-soc", "WB_REQ_SOC", "WB_REQ_SET_SOC"),
)


def read_requests(settings: Iterable[Setting]) -> list[RscpItem]:
    """Create the requests to read settings, shared values are only read once."""
    tags = dict.fromkeys(parse_tag(setting.read) for setting in settings)
    return [RscpItem(tag) for tag in tags]


def read_answers(
    settings: Iterable[Setting], answers: Iterable[RscpItem]
) -> tuple[dict[str, Any], set[str]]:
    """Return the values of settings and the keys of those which are not supported."""
    items = {item.tag: item for item in answers}
    values: dict[str, Any] = {}
    unsupported: set[str] = set()
    for setting in settings:
        item = items.get(answer_tag(parse_tag(setting.read)))
        if item is None:
            continue
        if item.error in _PERMANENT_ERRORS:
            unsupported.add(setting.key)
        elif isinstance(item.value, int | float) and not item.error:
            values[setting.key] = (
                item.value
                if setting.bit is None
                else bool(int(item.value) >> setting.bit & 1)
            )
    return values, unsupported


def write_request(
    setting: Setting, value: Any, answers: Iterable[RscpItem]
) -> RscpItem:
    """Create the request to write a setting, raises ValueError if it is impossible.

    The answers to a preceding read request are necessary for settings which share a
    value with others.
    """
    if setting.bit is not None:
        tag = answer_tag(parse_tag(setting.read))
        shared = next((item.value for item in answers if item.tag == tag), None)
        if not isinstance(shared, int):
            raise ValueError(f"the current value of {setting.read} is unknown")
        bit = 1 << setting.bit
        value = shared | bit if value else shared & ~bit
    return build_request(setting.write, None, value)


def is_same(first: Any, second: Any) -> bool:
    """Compare two values, the E3DC only knows floats with 32 bits."""
    if first is None or second is None:
        return False
    return math.isclose(first, second, rel_tol=1e-6, abs_tol=1e-6)


def for_wallbox(index: int, requests: Iterable[RscpItem]) -> RscpItem:
    """Address requests to one of the wallboxes."""
    return RscpItem.container(
        RscpTag.WB_REQ_DATA.value,
        [
            RscpItem.plain(RscpTag.WB_INDEX.value, RscpType.UChar8.value, index),
            *requests,
        ],
    )
