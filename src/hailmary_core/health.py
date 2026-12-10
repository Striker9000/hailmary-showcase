"""
health.py — Runtime health, heartbeat, and degraded-mode for hailmary_core.

Purpose:
    Track the operational health of the runtime at two levels:
      1. Data feed health   — bar, quote and chain freshness
      2. Runtime health     — orchestrator mode, degraded conditions,
                             open positions, config and policy identity

    Degraded mode is explicit, structured, and auditable.
    Silent "we'll just keep going" behavior is forbidden.

Classes:
    DataFeedStatus, DataFeedHealth, DataHealthSnapshot
        data-feed layer (unchanged interface).
    RuntimeMode
        Enum of operational states: INITIALIZING → RUNNING → DEGRADED → SHUTDOWN.
    DegradedCondition
        Structured degraded-mode entry with code, description, and timestamp.
    HeartbeatSnapshot
        Point-in-time operational health snapshot.
    HealthMonitor
        Tracks runtime mode, degraded conditions, and builds HeartbeatSnapshot.

Non-goals:
    - No broker connectivity checks.
    - No Prometheus or metrics push.
    - No automatic degraded-mode recovery (operator decision).
    - No alert routing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional

from hailmary_core.utils.time import now_pt


# ---------------------------------------------------------------------------
# data-feed health types (unchanged interface)
# ---------------------------------------------------------------------------

class DataFeedStatus(str, Enum):
    """Freshness status of a data feed."""
    FRESH = "fresh"
    STALE = "stale"
    MISSING = "missing"
    UNKNOWN = "unknown"


@dataclass
class DataFeedHealth:
    """Health status of a single data feed."""
    feed_name: str
    status: DataFeedStatus
    last_update: Optional[datetime] = None
    age_seconds: Optional[float] = None
    note: str = ""

    @property
    def is_healthy(self) -> bool:
        return self.status == DataFeedStatus.FRESH


@dataclass
class DataHealthSnapshot:
    """
    Snapshot of all monitored data feed health states.

    Produced before any entry evaluation to confirm all required
    data sources are in a usable state.
    """
    snapshot_time: datetime = field(default_factory=now_pt)
    feeds: dict[str, DataFeedHealth] = field(default_factory=dict)

    def register(self, feed: DataFeedHealth) -> None:
        """Add or update a feed's health record."""
        self.feeds[feed.feed_name] = feed

    @property
    def all_healthy(self) -> bool:
        return all(f.is_healthy for f in self.feeds.values())

    @property
    def unhealthy_feeds(self) -> list[DataFeedHealth]:
        return [f for f in self.feeds.values() if not f.is_healthy]

    def summary(self) -> str:
        total = len(self.feeds)
        healthy = sum(1 for f in self.feeds.values() if f.is_healthy)
        return (
            f"DataHealth: {healthy}/{total} feeds healthy "
            f"at {self.snapshot_time.strftime('%H:%M:%S %Z')}"
        )


# ---------------------------------------------------------------------------
# runtime health types
# ---------------------------------------------------------------------------

class RuntimeMode(str, Enum):
    """Operational mode of the orchestrator runtime."""
    INITIALIZING = "INITIALIZING"
    RUNNING = "RUNNING"
    DEGRADED = "DEGRADED"
    SHUTDOWN = "SHUTDOWN"


@dataclass(frozen=True)
class DegradedCondition:
    """
    A single degraded-mode condition.

    Degraded mode is explicit — every condition that causes degradation
    must be registered with a code and description.
    """
    code: str           # e.g. "STALE_BARS", "CONFIG_HASH_MISSING"
    description: str
    detected_at: datetime

    # True if this condition blocks all entry evaluation
    blocks_entry: bool = True

    # True if this condition blocks all exit evaluation (rare — be careful)
    blocks_exit: bool = False


@dataclass
class HeartbeatSnapshot:
    """
    Point-in-time operational health snapshot.

    Includes all context needed to understand current runtime state.
    Emitted by the orchestrator on a regular interval and on-demand.
    """
    timestamp: datetime
    mode: RuntimeMode
    session_id: str
    config_hash: str
    policy_version: str
    bot_version: str
    open_positions: int
    pending_actions: int
    degraded_conditions: list[DegradedCondition] = field(default_factory=list)
    data_health: Optional[DataHealthSnapshot] = None

    @property
    def is_degraded(self) -> bool:
        return self.mode == RuntimeMode.DEGRADED or bool(self.degraded_conditions)

    @property
    def entry_blocked(self) -> bool:
        """True if any degraded condition blocks entry evaluation."""
        return any(c.blocks_entry for c in self.degraded_conditions)

    @property
    def exit_blocked(self) -> bool:
        """True if any degraded condition blocks exit evaluation."""
        return any(c.blocks_exit for c in self.degraded_conditions)

    def summary(self) -> str:
        parts = [
            f"mode={self.mode.value}",
            f"session={self.session_id[:12]}",
            f"open_positions={self.open_positions}",
        ]
        if self.degraded_conditions:
            codes = [c.code for c in self.degraded_conditions]
            parts.append(f"degraded=[{','.join(codes)}]")
        return f"Heartbeat {self.timestamp.strftime('%H:%M:%S')}: " + ", ".join(parts)


# ---------------------------------------------------------------------------
# Health monitor
# ---------------------------------------------------------------------------

class HealthMonitor:
    """
    Tracks runtime mode and degraded conditions.

    Usage:
        monitor = HealthMonitor(session_id=..., config_hash=..., ...)
        monitor.mark_degraded("STALE_BARS", "Bar data is 120s old.")
        snapshot = monitor.snapshot()
        assert snapshot.is_degraded

    Non-goals:
        - No automatic recovery.
        - No alert routing.
        - No broker connectivity checks.
    """

    def __init__(
        self,
        session_id: str,
        config_hash: str,
        policy_version: str = "1.0",
        bot_version: str = "0.1.0",
    ) -> None:
        self._session_id = session_id
        self._config_hash = config_hash
        self._policy_version = policy_version
        self._bot_version = bot_version
        self._mode = RuntimeMode.INITIALIZING
        self._degraded: dict[str, DegradedCondition] = {}
        self._open_positions = 0
        self._pending_actions = 0
        self._data_health: Optional[DataHealthSnapshot] = None

    # ------------------------------------------------------------------
    # Mode management
    # ------------------------------------------------------------------

    def set_running(self) -> None:
        """Transition to RUNNING mode (all startup checks passed)."""
        self._mode = RuntimeMode.RUNNING

    def set_shutdown(self) -> None:
        """Transition to SHUTDOWN mode."""
        self._mode = RuntimeMode.SHUTDOWN

    # ------------------------------------------------------------------
    # Degraded conditions
    # ------------------------------------------------------------------

    def mark_degraded(
        self,
        code: str,
        description: str,
        blocks_entry: bool = True,
        blocks_exit: bool = False,
        timestamp: Optional[datetime] = None,
    ) -> DegradedCondition:
        """
        Register a degraded condition.

        Args:
            code:         Short stable code (e.g. "STALE_BARS").
            description:  Human-readable explanation.
            blocks_entry: If True, entry evaluation must be suspended.
            blocks_exit:  If True, exit evaluation must be suspended (rare).
        """
        condition = DegradedCondition(
            code=code,
            description=description,
            detected_at=timestamp or now_pt(),
            blocks_entry=blocks_entry,
            blocks_exit=blocks_exit,
        )
        self._degraded[code] = condition
        if self._mode == RuntimeMode.RUNNING:
            self._mode = RuntimeMode.DEGRADED
        return condition

    def clear_degraded(self, code: str) -> bool:
        """
        Remove a degraded condition by code.

        Returns True if the condition was present and removed.
        If all conditions are cleared and mode was DEGRADED, reverts to RUNNING.
        """
        removed = self._degraded.pop(code, None) is not None
        if removed and not self._degraded and self._mode == RuntimeMode.DEGRADED:
            self._mode = RuntimeMode.RUNNING
        return removed

    def clear_all_degraded(self) -> None:
        """Remove all degraded conditions."""
        self._degraded.clear()
        if self._mode == RuntimeMode.DEGRADED:
            self._mode = RuntimeMode.RUNNING

    # ------------------------------------------------------------------
    # State updates
    # ------------------------------------------------------------------

    def update_open_positions(self, count: int) -> None:
        self._open_positions = count

    def update_pending_actions(self, count: int) -> None:
        self._pending_actions = count

    def update_data_health(self, snapshot: DataHealthSnapshot) -> None:
        self._data_health = snapshot

    # ------------------------------------------------------------------
    # Snapshot
    # ------------------------------------------------------------------

    def snapshot(self, timestamp: Optional[datetime] = None) -> HeartbeatSnapshot:
        """Build and return a HeartbeatSnapshot at the current moment."""
        return HeartbeatSnapshot(
            timestamp=timestamp or now_pt(),
            mode=self._mode,
            session_id=self._session_id,
            config_hash=self._config_hash,
            policy_version=self._policy_version,
            bot_version=self._bot_version,
            open_positions=self._open_positions,
            pending_actions=self._pending_actions,
            degraded_conditions=list(self._degraded.values()),
            data_health=self._data_health,
        )

    @property
    def mode(self) -> RuntimeMode:
        return self._mode

    @property
    def is_degraded(self) -> bool:
        return bool(self._degraded)
