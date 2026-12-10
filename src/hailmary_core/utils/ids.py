"""
utils/ids.py — Deterministic ID generation for hailmary_core runtime objects.

Purpose:
    Generate stable, traceable IDs for signal candidates and sessions.
    IDs embed the symbol, timestamp, and a short random suffix so they
    are human-readable in logs and unique across a session.

Non-goals:
    - No persistence.
    - No database identity logic.
    - No UUID-only opaque IDs (must be human-readable).
"""

from __future__ import annotations

import uuid
from datetime import datetime


def make_candidate_id(symbol: str, evaluated_at: datetime) -> str:
    """
    Generate a unique, traceable signal candidate ID.

    Format: SIG_{SYMBOL}_{YYYYMMDD_HHMMSS}_{short_uuid}

    Args:
        symbol:       The underlying symbol (e.g. "XYZ").
        evaluated_at: The evaluation timestamp (must be timezone-aware).

    Returns:
        A human-readable candidate ID string.
    """
    ts = evaluated_at.strftime("%Y%m%d_%H%M%S")
    suffix = uuid.uuid4().hex[:8].upper()
    return f"SIG_{symbol.upper()}_{ts}_{suffix}"


def make_session_id(started_at: datetime) -> str:
    """
    Generate a session ID for a trading session.

    Format: SESSION_{YYYYMMDD_HHMMSS}_{short_uuid}

    Args:
        started_at: When the session started (must be timezone-aware).

    Returns:
        A human-readable session ID string.
    """
    ts = started_at.strftime("%Y%m%d_%H%M%S")
    suffix = uuid.uuid4().hex[:8].upper()
    return f"SESSION_{ts}_{suffix}"
