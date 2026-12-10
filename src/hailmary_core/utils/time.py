"""
utils/time.py — Timezone-aware time utilities for hailmary_core.

Purpose:
    All clock operations in hailmary_core must use Pacific Time (PT).
    This module provides safe, PT-first helpers for session boundary
    checks, time arithmetic, and time string parsing.

Critical policy rule:
    All market hours are expressed in PT (America/Los_Angeles).
    Market open: 06:30 PT. Market close: 13:00 PT.
    Any arithmetic using raw `hour` values must account for PT, not ET.

Known bug pattern to avoid (from the private bug history):
    `(hour - 9)` assumes Eastern Time. Wrong on PT clock.
    Use `(hour - 6)` for PT, or better: use datetime.time comparisons
    directly against PT-aware datetimes — no raw hour arithmetic.

Non-goals:
    - No broker API calls.
    - No market data fetching.
    - No strategy logic.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

# ---------------------------------------------------------------------------
# Timezone constants
# ---------------------------------------------------------------------------

PT = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc

# Session boundaries (PT). Entry window values below are placeholders.
MARKET_OPEN_PT = time(6, 30)
MARKET_CLOSE_PT = time(13, 0)
ENTRY_ALLOWED_FROM_PT = MARKET_OPEN_PT   # placeholder: the real window is private config
ENTRY_CUTOFF_PT = MARKET_CLOSE_PT        # placeholder: the real window is private config


# ---------------------------------------------------------------------------
# Core helpers
# ---------------------------------------------------------------------------

def now_pt() -> datetime:
    """Return the current wall-clock time in PT as a timezone-aware datetime."""
    return datetime.now(tz=PT)


def to_pt(dt: datetime) -> datetime:
    """
    Convert any timezone-aware datetime to PT.

    Args:
        dt: A timezone-aware datetime. Must have tzinfo set.

    Returns:
        The same instant expressed in PT.

    Raises:
        ValueError: If dt is naive (no tzinfo).
    """
    if dt.tzinfo is None:
        raise ValueError(
            f"to_pt() requires a timezone-aware datetime, got naive datetime: {dt}. "
            f"All timestamps in hailmary_core must be timezone-aware."
        )
    return dt.astimezone(PT)


def parse_time_str(time_str: str) -> time:
    """
    Parse a 'HH:MM' string to a datetime.time object.

    Used to parse HH:MM config values.

    Args:
        time_str: String in 'HH:MM' format, e.g. '08:00'.

    Returns:
        datetime.time object (no timezone — used for comparison against PT datetimes).

    Raises:
        ValueError: If the format is wrong.
    """
    try:
        h, m = time_str.split(":")
        return time(int(h), int(m))
    except (ValueError, AttributeError) as exc:
        raise ValueError(
            f"Cannot parse time string '{time_str}'. Expected 'HH:MM' format."
        ) from exc


def age_seconds(ts: datetime, reference: Optional[datetime] = None) -> float:
    """
    Compute the age of a timestamp in seconds relative to a reference time.

    Args:
        ts:        The timestamp to check.
        reference: The reference time. Defaults to now_pt() if None.
                   Must be timezone-aware.

    Returns:
        Non-negative float representing seconds elapsed since ts.

    Raises:
        ValueError: If ts or reference is naive.
    """
    if ts.tzinfo is None:
        raise ValueError(f"age_seconds() requires timezone-aware timestamps, got: {ts}")

    ref = reference if reference is not None else now_pt()
    if ref.tzinfo is None:
        raise ValueError(f"age_seconds() reference must be timezone-aware, got: {ref}")

    delta = ref - ts
    return abs(delta.total_seconds())


def is_within_entry_window(
    dt: Optional[datetime] = None,
    entry_from: time = ENTRY_ALLOWED_FROM_PT,
    entry_cutoff: time = ENTRY_CUTOFF_PT,
) -> bool:
    """
    Check whether a datetime falls within the policy entry window.

    The policy entry window is: entry_from <= time < entry_cutoff (PT).

    Args:
        dt:           The time to check. Defaults to now_pt() if None.
        entry_from:   Start of allowed entry window (inclusive). Default: market open (placeholder).
        entry_cutoff: End of allowed entry window (exclusive). Default: market close (placeholder).

    Returns:
        True if dt is within the entry window.
    """
    check = to_pt(dt) if dt is not None else now_pt()
    t = check.time()
    return entry_from <= t < entry_cutoff


def is_market_open(dt: Optional[datetime] = None) -> bool:
    """
    Check whether the regular session is open at the given time.

    Args:
        dt: The time to check. Defaults to now_pt() if None.

    Returns:
        True if MARKET_OPEN_PT <= time < MARKET_CLOSE_PT in PT.
    """
    check = to_pt(dt) if dt is not None else now_pt()
    t = check.time()
    return MARKET_OPEN_PT <= t < MARKET_CLOSE_PT


def minutes_until_close(dt: Optional[datetime] = None) -> float:
    """
    Compute how many minutes remain until market close (13:00 PT).

    Args:
        dt: The reference time. Defaults to now_pt() if None.

    Returns:
        Positive float = minutes until close.
        Negative float = minutes past close.
    """
    check = to_pt(dt) if dt is not None else now_pt()
    close_today = check.replace(hour=13, minute=0, second=0, microsecond=0)
    return (close_today - check).total_seconds() / 60.0


def is_within_blackout_window(
    event_time: datetime,
    blackout_minutes: int,
    reference: Optional[datetime] = None,
) -> bool:
    """
    Check whether `reference` falls within `blackout_minutes` of `event_time`.

    Used for scheduled-event blackout windows.

    Args:
        event_time:       The center of the blackout window (timezone-aware).
        blackout_minutes: Half-width of the blackout window in minutes.
                          Window = [event_time - N, event_time + N].
        reference:        The time to check. Defaults to now_pt() if None.

    Returns:
        True if reference is within the blackout window.
    """
    if event_time.tzinfo is None:
        raise ValueError("event_time must be timezone-aware.")

    ref = to_pt(reference) if reference is not None else now_pt()
    event_pt = to_pt(event_time)
    delta = timedelta(minutes=blackout_minutes)
    return (event_pt - delta) <= ref <= (event_pt + delta)
