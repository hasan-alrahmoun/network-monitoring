"""UC-06 availability decisions, independent of adapters and persistence."""
from dataclasses import dataclass


@dataclass(frozen=True)
class AvailabilityDecision:
    status: str
    consecutive_failures: int


def evaluate(status, failures, outcome):
    if status not in {'UNKNOWN','UP','DOWN'} or type(failures) is not int or not 0 <= failures <= 2:
        raise ValueError('invalid_availability_state')
    if outcome == 'SUCCESS':
        return AvailabilityDecision('UP',0)
    if outcome == 'NO_RESPONSE':
        failures=min(2,failures+1)
        return AvailabilityDecision('DOWN' if failures==2 else status,failures)
    if outcome == 'EXECUTION_ERROR':
        return AvailabilityDecision(status,failures)
    raise ValueError('invalid_probe_outcome')
