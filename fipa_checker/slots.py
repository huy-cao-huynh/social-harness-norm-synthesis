"""Parse translated slot strings and compare slots.

A translated slot looks like "2026-08-10T14:00/15:00 PT", "2026-08-10T10:00 UTC" or
"2026-08-10T14:00/2026-08-11T09:00" (see fipa_translator.validator.format_slot).

Every comparison between slots goes through `day_key` / `slot_key`, so the date-matching
rule lives in one place (see MATCH_BY_WEEKDAY).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

# Compare slots by weekday + time and ignore the calendar date.
# Needed while the translator uses one fixed reference week for every trace (see
# "Known issues" in fipa_translator/README.md): the same Monday can appear as two different
# dates in one trace. Set to False once that is fixed (see fipa_checker/README.md).
MATCH_BY_WEEKDAY = True

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


@dataclass(frozen=True)
class Slot:
    day: date
    start: int            # minutes after midnight
    end: Optional[int]    # minutes after midnight on `day`, or None if not stated
    tz: Optional[str]
    raw: str


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def parse_slot(text: str) -> Optional[Slot]:
    """Return a Slot, or None if the string can't be read."""
    try:
        body, _, tz = text.strip().partition(" ")
        start_part, _, end_part = body.partition("/")
        day_str, _, start_time = start_part.partition("T")
        day = date.fromisoformat(day_str)
        start = _minutes(start_time)
        end = None
        if end_part:
            if "T" in end_part:  # end on another date: keep only if it's the same day
                end_day, _, end_time = end_part.partition("T")
                end = _minutes(end_time) if date.fromisoformat(end_day) == day else None
            else:
                end = _minutes(end_part)
        return Slot(day, start, end, tz or None, text)
    except (ValueError, AttributeError):
        return None


def day_key(slot: Slot):
    return slot.day.weekday() if MATCH_BY_WEEKDAY else slot.day.isoformat()


def slot_key(slot: Slot) -> tuple:
    """Two slots with the same key are treated as the same time."""
    return (day_key(slot), slot.start)


def fits_inside(inner: Slot, outer: Slot) -> bool:
    """True if `inner` lies within `outer` (same day, and within its start/end).

    If `outer` has no end, only an exact start match counts.
    """
    if day_key(inner) != day_key(outer):
        return False
    if outer.end is None:
        return inner.start == outer.start
    inner_end = inner.end if inner.end is not None else inner.start
    return outer.start <= inner.start and inner_end <= outer.end


def week_of(slot: Slot) -> date:
    """Monday of the slot's calendar week."""
    return slot.day - timedelta(days=slot.day.weekday())


def label(slot: Slot) -> str:
    """Readable form, e.g. 'Mon 14:00' (date shown only when matching by date)."""
    h, m = divmod(slot.start, 60)
    day = WEEKDAYS[slot.day.weekday()] if MATCH_BY_WEEKDAY else slot.day.isoformat()
    return f"{day} {h:02d}:{m:02d}"
