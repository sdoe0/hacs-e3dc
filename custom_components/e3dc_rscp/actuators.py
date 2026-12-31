"""Smart home actuators which are paired with the E3DC, for example radio sockets.

This module must not import Home Assistant, so that it can be used stand-alone.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Final

from e3dc._rscpTags import RscpTag, RscpType

from .rscp_item import RscpItem

READ_REQUESTS: Final = (
    RscpItem(RscpTag.HA_REQ_DATAPOINT_LIST.value),
    RscpItem(RscpTag.HA_REQ_ACTUATOR_STATES.value),
)

# The state is a character, all others stand for unknown states and groups
_STATES: Final[dict[int, bool]] = {ord("1"): True, ord("2"): False}


@dataclass(frozen=True)
class Actuator:
    """An actuator that can be turned on and off."""

    index: int
    name: str
    is_on: bool | None
    # Whether the E3DC turns it on and off on its own, e.g. depending on PV surplus
    automatic: bool


def _value(item: RscpItem, tag: RscpTag) -> Any:
    """Return the value of a child or None if it is missing."""
    child = item.find(tag.value)
    return None if child is None or child.error else child.value


def parse_actuators(answers: Iterable[RscpItem]) -> dict[int, Actuator]:
    """Return all actuators of the answers to READ_REQUESTS by index."""
    items = {item.tag: item for item in answers}
    datapoints = items.get(RscpTag.HA_DATAPOINT_LIST.value)
    states = items.get(RscpTag.HA_ACTUATOR_STATES.value)
    names = {
        _value(item, RscpTag.HA_DATAPOINT_INDEX): _value(
            item, RscpTag.HA_DATAPOINT_NAME
        )
        for item in (datapoints.children if datapoints else ())
    }
    actuators: dict[int, Actuator] = {}
    for item in states.children if states else ():
        index = _value(item, RscpTag.HA_DATAPOINT_INDEX)
        if isinstance(index, int):
            actuators[index] = Actuator(
                index=index,
                name=names.get(index) or str(index),
                is_on=_STATES.get(_value(item, RscpTag.HA_DATAPOINT_STATE)),
                automatic=_value(item, RscpTag.HA_DATAPOINT_MODE) == ord("A"),
            )
    return actuators


def switch_request(index: int, on: bool) -> RscpItem:
    """Create the request to turn an actuator on or off."""
    return RscpItem.container(
        RscpTag.HA_REQ_COMMAND_ACTUATOR.value,
        [
            RscpItem.plain(
                RscpTag.HA_DATAPOINT_INDEX.value, RscpType.Uint16.value, index
            ),
            RscpItem.plain(
                RscpTag.HA_REQ_COMMAND.value,
                RscpType.CString.value,
                "on" if on else "off",
            ),
        ],
    )
