"""Dehumidifier rule of variant 12 («Вологість архіву») as a pure state machine.

The dehumidifier is switched on when the relative humidity stays above 65 %RH for 5 minutes
and switched off when it drops below 55 %RH. «Stays above» means an unbroken run of valid
readings: a reading of 65.0 %RH or lower, or a gap between readings longer than MAX_GAP,
restarts the 5 minutes. The function takes only validated, in-order readings; validation,
deduplication and freshness checks happen before it is called.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

HUMID_THRESHOLD = 65.0    # %RH; the dehumidifier starts only for values strictly above it
DRY_THRESHOLD = 55.0      # %RH; the dehumidifier stops only for values strictly below it
HUMID_HOLD = timedelta(minutes=5)
# The device reports every 10 s; two missing readings in a row break the run.
MAX_GAP = timedelta(seconds=25)

TURN_ON = "dehumidifier_on"
TURN_OFF = "dehumidifier_off"


@dataclass(frozen=True)
class PolicyState:
    """What the rule remembers between readings of one device."""

    dehumidifier_on: bool = False
    humid_since: datetime | None = None      # first reading of the current run above 65 %RH
    last_observed_at: datetime | None = None


def advance(state: PolicyState, observed_at: datetime, value: float) -> tuple[PolicyState, str | None]:
    """Applies one reading and returns the new state and the action to send, if any.

    Raises ValueError for a reading that is not later than the previous one, because the
    caller must filter out-of-order readings before the rule sees them.
    """
    if state.last_observed_at is not None and observed_at <= state.last_observed_at:
        raise ValueError(f"reading at {observed_at.isoformat()} is not after {state.last_observed_at.isoformat()}")
    humid_since = state.humid_since
    if state.last_observed_at is not None and observed_at - state.last_observed_at > MAX_GAP:
        humid_since = None
    state = replace(state, last_observed_at=observed_at, humid_since=humid_since)

    if state.dehumidifier_on:
        if value < DRY_THRESHOLD:
            return replace(state, dehumidifier_on=False, humid_since=None), TURN_OFF
        return state, None

    if value <= HUMID_THRESHOLD:
        return replace(state, humid_since=None), None
    humid_since = state.humid_since or observed_at
    if observed_at - humid_since >= HUMID_HOLD:
        return replace(state, dehumidifier_on=True, humid_since=None), TURN_ON
    return replace(state, humid_since=humid_since), None
