"""Whether a restaurant is open now, from its open_hours."""

import os
from datetime import datetime
from zoneinfo import ZoneInfo

INDIA = ZoneInfo("Asia/Kolkata")


def open_now(row):
    """Whether the restaurant is in service (is_open) and inside its open_hours, India time."""
    start, end = row["open_hours"].split("-")
    # RESTAURANT_CLOCK=HH:MM fixes the time for tests and demos.
    now = os.getenv("RESTAURANT_CLOCK") or datetime.now(INDIA).strftime("%H:%M")
    inside = start <= now < end if start < end else now >= start or now < end
    return row["is_open"] and inside


def live(rows):
    """The rows with is_open meaning open at this moment."""
    return [dict(r, is_open=open_now(r)) for r in rows]
