"""
tests/unit/test_audit_sinks.py — Unit tests for EventSerializer, JsonlFileSink,
and RotatingSessionSink.

Proves:
    - EventSerializer.to_dict serializes datetime to ISO string
    - EventSerializer.to_dict serializes Enum to .value
    - EventSerializer.to_dict tags _event_class
    - EventSerializer.from_dict reconstructs AuditEvent with correct types
    - EventSerializer.from_dict reconstructs StateTransitionEvent subclass
    - EventSerializer.from_dict handles unknown _event_class gracefully
    - EventSerializer.from_dict ignores unknown fields (forward compat)
    - EventSerializer roundtrip: event → dict → event preserves all fields
    - EventSerializer.from_jsonl_line returns None on malformed JSON
    - EventSerializer.from_jsonl_line returns None on empty line
    - JsonlFileSink creates parent directory
    - JsonlFileSink appends one line per event
    - JsonlFileSink.line_count() reflects written events
    - JsonlFileSink.error_count is 0 on success
    - JsonlFileSink is thread-safe (concurrent writes don't corrupt file)
    - RotatingSessionSink creates one file per session_id
    - RotatingSessionSink.active_sessions tracks written sessions
    - RotatingSessionSink.path_for_session returns correct path
    - open_session_sink creates file at expected location
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from hailmary_core.audit_sinks import (
    EventSerializer,
    JsonlFileSink,
    RotatingSessionSink,
    open_session_sink,
)
from hailmary_core.models.events import (
    AnomalyEvent,
    AuditEvent,
    EventFamily,
    EventSeverity,
    StateTransitionEvent,
)


_NOW = datetime(2024, 1, 15, 14, 0, 0, tzinfo=timezone.utc)


def _event(
    event_type: str = "STARTUP",
    family: EventFamily = EventFamily.SYSTEM,
    severity: EventSeverity = EventSeverity.INFO,
    session_id: str = "SESSION_TEST",
    symbol: str = None,
) -> AuditEvent:
    return AuditEvent(
        timestamp=_NOW,
        event_type=event_type,
        event_family=family,
        severity=severity,
        session_id=session_id,
        bot_name="hailmary_core",
        bot_version="0.1.0",
        policy_version="1.0",
        config_hash="abc123",
        symbol=symbol,
        message="test event",
    )


def _state_transition_event() -> StateTransitionEvent:
    return StateTransitionEvent(
        timestamp=_NOW,
        event_type="STATE_TRANSITION",
        event_family=EventFamily.POSITION,
        severity=EventSeverity.INFO,
        session_id="SESSION_TEST",
        bot_name="hailmary_core",
        bot_version="0.1.0",
        policy_version="1.0",
        config_hash="abc123",
        message="OPEN → CLOSING",
        from_state="OPEN",
        to_state="CLOSING",
        trigger="EXIT_RULE",
    )


# ---------------------------------------------------------------------------
# EventSerializer — to_dict
# ---------------------------------------------------------------------------

class TestEventSerializerToDict:

    def test_timestamp_serialized_as_iso_string(self) -> None:
        d = EventSerializer.to_dict(_event())
        assert isinstance(d["timestamp"], str)
        assert "2024-01-15" in d["timestamp"]

    def test_enum_serialized_as_value(self) -> None:
        d = EventSerializer.to_dict(_event())
        assert d["event_family"] == "system"
        assert d["severity"] == "INFO"

    def test_event_class_tagged(self) -> None:
        d = EventSerializer.to_dict(_event())
        assert d["_event_class"] == "AuditEvent"

    def test_subclass_tagged_correctly(self) -> None:
        d = EventSerializer.to_dict(_state_transition_event())
        assert d["_event_class"] == "StateTransitionEvent"

    def test_none_fields_preserved(self) -> None:
        d = EventSerializer.to_dict(_event())
        assert d["symbol"] is None

    def test_symbol_field_preserved(self) -> None:
        d = EventSerializer.to_dict(_event(symbol="XYZ"))
        assert d["symbol"] == "XYZ"

    def test_message_preserved(self) -> None:
        d = EventSerializer.to_dict(_event())
        assert d["message"] == "test event"


# ---------------------------------------------------------------------------
# EventSerializer — from_dict
# ---------------------------------------------------------------------------

class TestEventSerializerFromDict:

    def test_reconstructs_audit_event(self) -> None:
        d = EventSerializer.to_dict(_event())
        result = EventSerializer.from_dict(d)
        assert isinstance(result, AuditEvent)

    def test_reconstructs_state_transition_event(self) -> None:
        d = EventSerializer.to_dict(_state_transition_event())
        result = EventSerializer.from_dict(d)
        assert isinstance(result, StateTransitionEvent)
        assert result.from_state == "OPEN"
        assert result.to_state == "CLOSING"
        assert result.trigger == "EXIT_RULE"

    def test_timestamp_restored_as_datetime(self) -> None:
        d = EventSerializer.to_dict(_event())
        result = EventSerializer.from_dict(d)
        assert isinstance(result.timestamp, datetime)

    def test_enum_fields_restored(self) -> None:
        d = EventSerializer.to_dict(_event())
        result = EventSerializer.from_dict(d)
        assert result.event_family == EventFamily.SYSTEM
        assert result.severity == EventSeverity.INFO

    def test_unknown_event_class_falls_back_to_audit_event(self) -> None:
        d = EventSerializer.to_dict(_event())
        d["_event_class"] = "FutureEventType"
        result = EventSerializer.from_dict(d)
        assert isinstance(result, AuditEvent)

    def test_unknown_fields_ignored(self) -> None:
        d = EventSerializer.to_dict(_event())
        d["future_field_v9"] = "some value"
        # Should not raise
        result = EventSerializer.from_dict(d)
        assert isinstance(result, AuditEvent)

    def test_invalid_enum_falls_back_to_default(self) -> None:
        d = EventSerializer.to_dict(_event())
        d["event_family"] = "not_a_real_family"
        result = EventSerializer.from_dict(d)
        assert result.event_family == EventFamily.SYSTEM


# ---------------------------------------------------------------------------
# EventSerializer — roundtrip
# ---------------------------------------------------------------------------

class TestEventSerializerRoundtrip:

    def test_audit_event_roundtrip(self) -> None:
        original = _event(event_type="HEARTBEAT", symbol="ABC")
        d = EventSerializer.to_dict(original)
        restored = EventSerializer.from_dict(d)
        assert restored.event_type == "HEARTBEAT"
        assert restored.symbol == "ABC"
        assert restored.session_id == "SESSION_TEST"
        assert restored.severity == EventSeverity.INFO

    def test_state_transition_roundtrip(self) -> None:
        original = _state_transition_event()
        d = EventSerializer.to_dict(original)
        restored = EventSerializer.from_dict(d)
        assert isinstance(restored, StateTransitionEvent)
        assert restored.from_state == "OPEN"
        assert restored.trigger == "EXIT_RULE"

    def test_jsonl_line_roundtrip(self) -> None:
        original = _event()
        line = EventSerializer.to_jsonl_line(original)
        restored = EventSerializer.from_jsonl_line(line)
        assert restored is not None
        assert restored.event_type == original.event_type
        assert restored.session_id == original.session_id

    def test_from_jsonl_line_returns_none_on_empty(self) -> None:
        assert EventSerializer.from_jsonl_line("") is None
        assert EventSerializer.from_jsonl_line("   ") is None

    def test_from_jsonl_line_returns_none_on_malformed_json(self) -> None:
        assert EventSerializer.from_jsonl_line("{bad json}") is None
        assert EventSerializer.from_jsonl_line("not json at all") is None


# ---------------------------------------------------------------------------
# JsonlFileSink
# ---------------------------------------------------------------------------

class TestJsonlFileSink:

    def test_creates_parent_directory(self, tmp_path: Path) -> None:
        sink = JsonlFileSink(tmp_path / "nested" / "dir" / "events.jsonl")
        sink(_event())
        assert (tmp_path / "nested" / "dir" / "events.jsonl").exists()

    def test_appends_one_line_per_event(self, tmp_path: Path) -> None:
        sink = JsonlFileSink(tmp_path / "events.jsonl")
        sink(_event())
        sink(_event(event_type="HEARTBEAT"))
        assert sink.line_count() == 2

    def test_line_count_reflects_writes(self, tmp_path: Path) -> None:
        sink = JsonlFileSink(tmp_path / "events.jsonl")
        assert sink.line_count() == 0
        sink(_event())
        assert sink.line_count() == 1

    def test_error_count_zero_on_success(self, tmp_path: Path) -> None:
        sink = JsonlFileSink(tmp_path / "events.jsonl")
        sink(_event())
        assert sink.error_count == 0

    def test_path_property(self, tmp_path: Path) -> None:
        p = tmp_path / "events.jsonl"
        sink = JsonlFileSink(p)
        assert sink.path == p

    def test_each_line_is_valid_json(self, tmp_path: Path) -> None:
        import json
        sink = JsonlFileSink(tmp_path / "events.jsonl")
        sink(_event(event_type="STARTUP"))
        sink(_event(event_type="HEARTBEAT"))
        with (tmp_path / "events.jsonl").open() as f:
            lines = [l.strip() for l in f if l.strip()]
        assert all(json.loads(l) for l in lines)

    def test_events_survive_multiple_sink_instances(self, tmp_path: Path) -> None:
        """Opening a second sink on same path appends, not overwrites."""
        p = tmp_path / "events.jsonl"
        sink1 = JsonlFileSink(p)
        sink1(_event(event_type="STARTUP"))
        sink2 = JsonlFileSink(p)
        sink2(_event(event_type="HEARTBEAT"))
        assert sink2.line_count() == 2

    def test_thread_safe_concurrent_writes(self, tmp_path: Path) -> None:
        sink = JsonlFileSink(tmp_path / "concurrent.jsonl")
        n_threads = 10
        n_events_each = 20

        def write_events():
            for _ in range(n_events_each):
                sink(_event())

        threads = [threading.Thread(target=write_events) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert sink.line_count() == n_threads * n_events_each
        assert sink.error_count == 0


# ---------------------------------------------------------------------------
# RotatingSessionSink
# ---------------------------------------------------------------------------

class TestRotatingSessionSink:

    def test_creates_log_dir(self, tmp_path: Path) -> None:
        log_dir = tmp_path / "sessions"
        sink = RotatingSessionSink(log_dir)
        assert log_dir.exists()

    def test_creates_file_per_session(self, tmp_path: Path) -> None:
        sink = RotatingSessionSink(tmp_path)
        sink(_event(session_id="SESSION_A"))
        sink(_event(session_id="SESSION_B"))
        assert len(sink.active_sessions) == 2

    def test_same_session_goes_to_same_file(self, tmp_path: Path) -> None:
        sink = RotatingSessionSink(tmp_path)
        sink(_event(session_id="SESSION_A"))
        sink(_event(session_id="SESSION_A", event_type="HEARTBEAT"))
        path = sink.path_for_session("SESSION_A")
        assert path is not None
        inner = JsonlFileSink.__new__(JsonlFileSink)
        inner._path = path
        assert inner.line_count() == 2

    def test_different_sessions_go_to_different_files(self, tmp_path: Path) -> None:
        sink = RotatingSessionSink(tmp_path)
        sink(_event(session_id="SESSION_A"))
        sink(_event(session_id="SESSION_B"))
        path_a = sink.path_for_session("SESSION_A")
        path_b = sink.path_for_session("SESSION_B")
        assert path_a != path_b

    def test_path_for_unknown_session_returns_none(self, tmp_path: Path) -> None:
        sink = RotatingSessionSink(tmp_path)
        assert sink.path_for_session("NONEXISTENT") is None

    def test_active_sessions_tracks_written_ids(self, tmp_path: Path) -> None:
        sink = RotatingSessionSink(tmp_path)
        sink(_event(session_id="S1"))
        sink(_event(session_id="S2"))
        assert "S1" in sink.active_sessions
        assert "S2" in sink.active_sessions

    def test_log_dir_property(self, tmp_path: Path) -> None:
        sink = RotatingSessionSink(tmp_path / "logs")
        assert sink.log_dir == tmp_path / "logs"


# ---------------------------------------------------------------------------
# open_session_sink
# ---------------------------------------------------------------------------

class TestOpenSessionSink:

    def test_creates_file_with_session_id_name(self, tmp_path: Path) -> None:
        sink = open_session_sink(tmp_path, "SESSION_XYZ")
        assert sink.path.name == "SESSION_XYZ.jsonl"

    def test_sanitizes_special_characters(self, tmp_path: Path) -> None:
        sink = open_session_sink(tmp_path, "SESSION/WITH:SPECIAL")
        # Should not contain / or :
        assert "/" not in sink.path.name
        assert ":" not in sink.path.name

    def test_returns_jsonl_file_sink(self, tmp_path: Path) -> None:
        sink = open_session_sink(tmp_path, "S001")
        assert isinstance(sink, JsonlFileSink)
