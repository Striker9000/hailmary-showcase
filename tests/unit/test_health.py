"""
tests/unit/test_health.py — Unit tests for HealthMonitor, HeartbeatSnapshot, and
DegradedCondition.

Proves:
    - HealthMonitor starts in INITIALIZING mode
    - set_running() advances to RUNNING
    - mark_degraded() transitions RUNNING → DEGRADED and returns a DegradedCondition
    - clear_degraded() removes a condition; reverts DEGRADED → RUNNING when last one removed
    - clear_all_degraded() removes all conditions and reverts to RUNNING
    - snapshot() reflects current mode, counts, and degraded list
    - HeartbeatSnapshot.is_degraded, entry_blocked, exit_blocked properties
    - HeartbeatSnapshot.summary() returns a non-empty string
    - DataFeedHealth, DataHealthSnapshot (types) still work correctly
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from hailmary_core.health import (
    DataFeedHealth,
    DataFeedStatus,
    DataHealthSnapshot,
    DegradedCondition,
    HealthMonitor,
    HeartbeatSnapshot,
    RuntimeMode,
)


_NOW = datetime(2024, 1, 15, 14, 0, 0, tzinfo=timezone.utc)


def _monitor() -> HealthMonitor:
    return HealthMonitor(
        session_id="SESSION_HEALTH_001",
        config_hash="abc123def456abc123def456abc123def456abc123def456abc123def456abc1",
        policy_version="1.0",
        bot_version="0.1.0",
    )


# ---------------------------------------------------------------------------
# HealthMonitor — mode lifecycle
# ---------------------------------------------------------------------------

class TestHealthMonitorMode:

    def test_starts_in_initializing(self) -> None:
        monitor = _monitor()
        assert monitor.mode == RuntimeMode.INITIALIZING

    def test_set_running_changes_mode(self) -> None:
        monitor = _monitor()
        monitor.set_running()
        assert monitor.mode == RuntimeMode.RUNNING

    def test_set_shutdown_changes_mode(self) -> None:
        monitor = _monitor()
        monitor.set_running()
        monitor.set_shutdown()
        assert monitor.mode == RuntimeMode.SHUTDOWN

    def test_mark_degraded_from_running_sets_degraded(self) -> None:
        monitor = _monitor()
        monitor.set_running()
        monitor.mark_degraded("STALE_BARS", "Bar data is stale.", timestamp=_NOW)
        assert monitor.mode == RuntimeMode.DEGRADED

    def test_mark_degraded_from_initializing_stays_initializing(self) -> None:
        """Degraded from INITIALIZING stays INITIALIZING, not DEGRADED."""
        monitor = _monitor()
        monitor.mark_degraded("STALE_BARS", "Bar data is stale.", timestamp=_NOW)
        # Mode should not flip to DEGRADED if not yet RUNNING
        assert monitor.mode == RuntimeMode.INITIALIZING

    def test_clear_last_degraded_reverts_to_running(self) -> None:
        monitor = _monitor()
        monitor.set_running()
        monitor.mark_degraded("STALE_BARS", "Stale.", timestamp=_NOW)
        monitor.clear_degraded("STALE_BARS")
        assert monitor.mode == RuntimeMode.RUNNING

    def test_clear_one_of_two_stays_degraded(self) -> None:
        monitor = _monitor()
        monitor.set_running()
        monitor.mark_degraded("STALE_BARS", "Stale.", timestamp=_NOW)
        monitor.mark_degraded("NO_QUOTES", "No quotes.", timestamp=_NOW)
        monitor.clear_degraded("STALE_BARS")
        assert monitor.mode == RuntimeMode.DEGRADED

    def test_clear_all_reverts_to_running(self) -> None:
        monitor = _monitor()
        monitor.set_running()
        monitor.mark_degraded("STALE_BARS", "Stale.", timestamp=_NOW)
        monitor.mark_degraded("NO_QUOTES", "No quotes.", timestamp=_NOW)
        monitor.clear_all_degraded()
        assert monitor.mode == RuntimeMode.RUNNING

    def test_clear_nonexistent_returns_false(self) -> None:
        monitor = _monitor()
        assert monitor.clear_degraded("DOES_NOT_EXIST") is False

    def test_clear_existing_returns_true(self) -> None:
        monitor = _monitor()
        monitor.set_running()
        monitor.mark_degraded("STALE_BARS", "Stale.", timestamp=_NOW)
        assert monitor.clear_degraded("STALE_BARS") is True


# ---------------------------------------------------------------------------
# HealthMonitor — degraded conditions
# ---------------------------------------------------------------------------

class TestDegradedConditions:

    def test_mark_degraded_returns_condition(self) -> None:
        monitor = _monitor()
        condition = monitor.mark_degraded("STALE_BARS", "Bar data is stale.", timestamp=_NOW)
        assert isinstance(condition, DegradedCondition)
        assert condition.code == "STALE_BARS"
        assert condition.description == "Bar data is stale."

    def test_default_blocks_entry_true(self) -> None:
        monitor = _monitor()
        condition = monitor.mark_degraded("STALE_BARS", "Stale.", timestamp=_NOW)
        assert condition.blocks_entry is True

    def test_default_blocks_exit_false(self) -> None:
        monitor = _monitor()
        condition = monitor.mark_degraded("STALE_BARS", "Stale.", timestamp=_NOW)
        assert condition.blocks_exit is False

    def test_custom_blocks_exit_true(self) -> None:
        monitor = _monitor()
        condition = monitor.mark_degraded(
            "BROKER_DOWN", "Broker unreachable.",
            blocks_entry=True, blocks_exit=True, timestamp=_NOW,
        )
        assert condition.blocks_exit is True

    def test_is_degraded_property(self) -> None:
        monitor = _monitor()
        assert not monitor.is_degraded
        monitor.mark_degraded("X", "desc", timestamp=_NOW)
        assert monitor.is_degraded

    def test_multiple_conditions_tracked(self) -> None:
        monitor = _monitor()
        monitor.mark_degraded("STALE_BARS", "Stale.", timestamp=_NOW)
        monitor.mark_degraded("NO_QUOTES", "No quotes.", timestamp=_NOW)
        snap = monitor.snapshot(_NOW)
        assert len(snap.degraded_conditions) == 2

    def test_duplicate_code_overwrites(self) -> None:
        monitor = _monitor()
        monitor.mark_degraded("STALE_BARS", "First.", timestamp=_NOW)
        monitor.mark_degraded("STALE_BARS", "Second.", timestamp=_NOW)
        snap = monitor.snapshot(_NOW)
        assert len(snap.degraded_conditions) == 1
        assert snap.degraded_conditions[0].description == "Second."


# ---------------------------------------------------------------------------
# HealthMonitor — snapshot
# ---------------------------------------------------------------------------

class TestSnapshot:

    def test_snapshot_reflects_mode(self) -> None:
        monitor = _monitor()
        monitor.set_running()
        snap = monitor.snapshot(_NOW)
        assert snap.mode == RuntimeMode.RUNNING

    def test_snapshot_reflects_session_id(self) -> None:
        monitor = _monitor()
        snap = monitor.snapshot(_NOW)
        assert snap.session_id == "SESSION_HEALTH_001"

    def test_snapshot_reflects_open_positions(self) -> None:
        monitor = _monitor()
        monitor.update_open_positions(3)
        snap = monitor.snapshot(_NOW)
        assert snap.open_positions == 3

    def test_snapshot_reflects_pending_actions(self) -> None:
        monitor = _monitor()
        monitor.update_pending_actions(2)
        snap = monitor.snapshot(_NOW)
        assert snap.pending_actions == 2

    def test_snapshot_includes_data_health(self) -> None:
        monitor = _monitor()
        dh = DataHealthSnapshot(snapshot_time=_NOW)
        monitor.update_data_health(dh)
        snap = monitor.snapshot(_NOW)
        assert snap.data_health is dh

    def test_snapshot_without_data_health_is_none(self) -> None:
        monitor = _monitor()
        snap = monitor.snapshot(_NOW)
        assert snap.data_health is None


# ---------------------------------------------------------------------------
# HeartbeatSnapshot — properties
# ---------------------------------------------------------------------------

class TestHeartbeatSnapshotProperties:

    def _snap(self, conditions: list[DegradedCondition] | None = None, mode: RuntimeMode = RuntimeMode.RUNNING) -> HeartbeatSnapshot:
        return HeartbeatSnapshot(
            timestamp=_NOW,
            mode=mode,
            session_id="SID",
            config_hash="hash",
            policy_version="1.0",
            bot_version="0.1.0",
            open_positions=0,
            pending_actions=0,
            degraded_conditions=conditions or [],
        )

    def test_not_degraded_when_running_no_conditions(self) -> None:
        assert not self._snap().is_degraded

    def test_is_degraded_when_mode_degraded(self) -> None:
        snap = self._snap(mode=RuntimeMode.DEGRADED)
        assert snap.is_degraded

    def test_is_degraded_when_conditions_present(self) -> None:
        cond = DegradedCondition(code="X", description="d", detected_at=_NOW)
        assert self._snap(conditions=[cond]).is_degraded

    def test_entry_blocked_when_condition_blocks_entry(self) -> None:
        cond = DegradedCondition(code="X", description="d", detected_at=_NOW, blocks_entry=True)
        assert self._snap(conditions=[cond]).entry_blocked

    def test_entry_not_blocked_when_no_conditions(self) -> None:
        assert not self._snap().entry_blocked

    def test_exit_blocked_when_condition_blocks_exit(self) -> None:
        cond = DegradedCondition(code="X", description="d", detected_at=_NOW, blocks_exit=True)
        assert self._snap(conditions=[cond]).exit_blocked

    def test_exit_not_blocked_by_default(self) -> None:
        cond = DegradedCondition(code="X", description="d", detected_at=_NOW)
        assert not self._snap(conditions=[cond]).exit_blocked

    def test_summary_returns_nonempty_string(self) -> None:
        snap = self._snap()
        assert isinstance(snap.summary(), str)
        assert len(snap.summary()) > 0

    def test_summary_includes_degraded_codes(self) -> None:
        cond = DegradedCondition(code="STALE_BARS", description="d", detected_at=_NOW)
        snap = self._snap(conditions=[cond])
        assert "STALE_BARS" in snap.summary()


# ---------------------------------------------------------------------------
# data-feed types (regression — must still work)
# ---------------------------------------------------------------------------

class TestDataFeedHealthRegression:

    def test_fresh_is_healthy(self) -> None:
        feed = DataFeedHealth(feed_name="bars", status=DataFeedStatus.FRESH)
        assert feed.is_healthy

    def test_stale_is_not_healthy(self) -> None:
        feed = DataFeedHealth(feed_name="bars", status=DataFeedStatus.STALE)
        assert not feed.is_healthy

    def test_snapshot_all_healthy(self) -> None:
        snap = DataHealthSnapshot(snapshot_time=_NOW)
        snap.register(DataFeedHealth("bars", DataFeedStatus.FRESH))
        snap.register(DataFeedHealth("quotes", DataFeedStatus.FRESH))
        assert snap.all_healthy

    def test_snapshot_unhealthy_feeds(self) -> None:
        snap = DataHealthSnapshot(snapshot_time=_NOW)
        snap.register(DataFeedHealth("bars", DataFeedStatus.STALE))
        snap.register(DataFeedHealth("quotes", DataFeedStatus.FRESH))
        assert not snap.all_healthy
        assert len(snap.unhealthy_feeds) == 1

    def test_snapshot_summary_string(self) -> None:
        snap = DataHealthSnapshot(snapshot_time=_NOW)
        snap.register(DataFeedHealth("bars", DataFeedStatus.FRESH))
        assert "1/1" in snap.summary()
