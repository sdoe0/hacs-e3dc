"""Limits for charging and discharging the battery and locks which are based on them.

The E3DC calls them operating range (SmartPower). They only apply if they are used, this
is what "manual" stands for in the portal.

A lock is a limit of 0 W. In contrast to an idle period, it is independent of the time
and applies until it is removed, even if Home Assistant is not running.

This module must not import Home Assistant, so that it can be used stand-alone.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Final

from e3dc._rscpTags import RscpTag, RscpType

from .rscp_item import RscpItem

CHARGE: Final = "charge"
DISCHARGE: Final = "discharge"

_TAGS: Final[dict[str, int]] = {
    CHARGE: RscpTag.EMS_MAX_CHARGE_POWER.value,
    DISCHARGE: RscpTag.EMS_MAX_DISCHARGE_POWER.value,
    "start": RscpTag.EMS_DISCHARGE_START_POWER.value,
}


@dataclass(frozen=True)
class PowerLimits:
    """Limits in W, start is the power from which on the battery is discharged."""

    used: bool
    charge: int
    discharge: int
    start: int

    def is_locked(self, direction: str) -> bool:
        """Return whether charging or discharging is locked."""
        return self.used and self.power(direction) == 0

    def power(self, direction: str) -> int:
        """Return the limit for charging or discharging."""
        return self.charge if direction == CHARGE else self.discharge

    def with_power(self, direction: str, power: int) -> PowerLimits:
        """Return a copy with another limit for charging or discharging."""
        if direction == CHARGE:
            return replace(self, charge=power)
        return replace(self, discharge=power)


@dataclass(frozen=True)
class LockMemory:
    """What has to be restored once the last lock is removed."""

    before: PowerLimits
    locked: PowerLimits


def set_lock(
    current: PowerLimits,
    direction: str,
    unlimited: PowerLimits,
    memory: LockMemory | None,
) -> tuple[PowerLimits, LockMemory]:
    """Return the limits which lock a direction without affecting the other one.

    Limits that have not been used so far do not apply all of a sudden, unlimited
    contains the default of the E3DC.
    """
    base = current if current.used else replace(unlimited, used=True)
    target = base.with_power(direction, 0)
    return target, LockMemory(memory.before if memory else current, target)


def remove_lock(
    current: PowerLimits,
    direction: str,
    unlimited: PowerLimits,
    memory: LockMemory | None,
) -> tuple[PowerLimits, LockMemory | None]:
    """Return the limits without the lock of a direction.

    Without a memory, for example after a restart, the direction becomes unlimited. The
    limits are not used any longer if none of them is left.
    """
    other = CHARGE if direction == DISCHARGE else DISCHARGE
    before = memory.before if memory else None
    if before is not None and not before.used and not current.is_locked(other):
        return before, None

    power = before.power(direction) if before and before.used else 0
    target = current.with_power(direction, power or unlimited.power(direction))
    if before is None:
        target = replace(target, used=target != replace(unlimited, used=True))
    if before is None or not target.is_locked(other):
        return target, None
    return target, LockMemory(before, target)


def observe(memory: LockMemory | None, limits: PowerLimits) -> LockMemory | None:
    """Update the memory if somebody else has changed the limits in the meantime."""
    if memory is None or not limits.is_locked(CHARGE) | limits.is_locked(DISCHARGE):
        return None
    if limits == memory.locked:
        return memory
    # Limits have been set by hand, so they have to remain in use.
    return LockMemory(replace(memory.before, used=True), limits)


def write_request(current: PowerLimits, target: PowerLimits) -> RscpItem:
    """Create the request to change the limits, unchanged ones are omitted."""
    return RscpItem.container(
        RscpTag.EMS_REQ_SET_POWER_SETTINGS.value,
        [
            RscpItem.plain(
                RscpTag.EMS_POWER_LIMITS_USED.value, RscpType.Bool.value, target.used
            ),
            *(
                RscpItem.plain(tag, RscpType.Uint32.value, getattr(target, name))
                for name, tag in _TAGS.items()
                if getattr(target, name) != getattr(current, name)
            ),
        ],
    )


def is_rejected(answer: RscpItem) -> bool:
    """Return whether the E3DC has rejected one of the limits.

    There is a code for each value: 0 is OK, 1 means that the limit is lower than
    recommended, -1 that it is out of range and -2 that it cannot be set at the moment.
    """
    return any(
        child.error or isinstance(child.value, int) and child.value < 0
        for child in answer.children
    )
