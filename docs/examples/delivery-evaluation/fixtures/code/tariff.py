def contains_minute(minute, start, end):
    """Return whether minute belongs to the half-open daily interval."""
    return start <= minute < end
