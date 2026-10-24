"""UC-14 acknowledgement rule; recovery belongs to the existing ICMP lifecycle."""

ALERT_STATUSES = frozenset({'OPEN', 'ACKNOWLEDGED', 'RESOLVED'})


class AlertConflict(ValueError):
    pass


class AlertTimeError(ValueError):
    pass


def acknowledgement_time(status, created_at, now):
    if status != 'OPEN':
        raise AlertConflict('alert_not_open')
    if (type(created_at) is not int or type(now) is not int or
            not 0 <= created_at <= now <= 2**63-1):
        raise AlertTimeError('invalid_alert_time')
    return now
