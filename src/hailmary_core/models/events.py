"""
models/events.py — Typed audit event models.

Purpose:
    Define the domain types used for the audit event stream. Every major
    runtime decision — state transition, rejection, policy violation,
    anomaly — must be representable as a structured event.

    These models exist so the audit layer has a clean schema
    to emit against, and so the replay layer has a schema to
    reconstruct from.

    These are data containers only. No emission logic here. That belongs
    in audit.py.

Non-goals:
    - No logging framework wiring.
    - No database persistence.
    - No event bus routing.
    - No emission logic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Optional


class EventSeverity(str, Enum):
    """Severity level for audit events."""
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class EventFamily(str, Enum):
    """
    High-level category of an audit event.

    Maps to the 10 event families in the private audit design doc:
    system, universe, filter, signal, contract, allocation, order,
    position, exit, violation.
    """
    SYSTEM = "system"
    UNIVERSE = "universe"
    FILTER = "filter"
    SIGNAL = "signal"
    CONTRACT = "contract"
    ALLOCATION = "allocation"
    ORDER = "order"
    POSITION = "position"
    EXIT = "exit"
    VIOLATION = "violation"


@dataclass
class AuditEvent:
    """
    Base audit event. All events carry identity context.

    Required identity fields (from the private audit design doc):
        timestamp, event_type, event_family, severity,
        session_id, bot_name, bot_version, policy_version, config_hash.
    """
    # Required identity
    timestamp: datetime
    event_type: str
    event_family: EventFamily
    severity: EventSeverity
    session_id: str
    bot_name: str
    bot_version: str
    policy_version: str
    config_hash: str

    # Optional context (populated when relevant)
    symbol: Optional[str] = None
    position_id: Optional[str] = None
    trade_id: Optional[str] = None
    source_module: Optional[str] = None
    market_label: Optional[str] = None

    # Arbitrary structured payload
    payload: dict[str, Any] = field(default_factory=dict)

    # Human-readable summary
    message: str = ""


@dataclass
class StateTransitionEvent(AuditEvent):
    """
    Records a position state machine transition.

    Emitted whenever a position moves from one PositionState to another.
    Required for replay and audit reconstruction.
    """
    from_state: Optional[str] = None
    to_state: Optional[str] = None
    trigger: Optional[str] = None        # what caused the transition


@dataclass
class RejectionEvent(AuditEvent):
    """
    Records a candidate or contract rejection.

    Emitted when a signal candidate, contract, or trade is rejected
    at any stage of the entry pipeline.
    """
    rejection_code: Optional[str] = None
    rejection_reason: Optional[str] = None
    rejected_at_stage: Optional[str] = None   # e.g. "filter", "signal", "selector", "allocation"


@dataclass
class PolicyViolationEvent(AuditEvent):
    """
    Records a policy violation detected at runtime or during config validation.

    These events are always CRITICAL severity.
    """
    violation_code: Optional[str] = None
    violation_path: Optional[str] = None
    violation_message: Optional[str] = None

    def __post_init__(self) -> None:
        self.severity = EventSeverity.CRITICAL
        self.event_family = EventFamily.VIOLATION


@dataclass
class AnomalyEvent(AuditEvent):
    """
    Records an unexpected condition that does not cleanly map to a known
    violation or rejection category.

    Examples: unexpected position state, missing identity fields,
    fill quantity mismatch, config identity missing.
    """
    anomaly_code: Optional[str] = None
    anomaly_description: Optional[str] = None
    requires_review: bool = True
