"""
audit_sinks.py — File and structured-output audit sinks for hailmary_core.

Purpose:
    Provide persistent, machine-readable audit trails for every trading
    session. Events are written to JSONL (JSON Lines) files — one JSON
    object per line — so they can be replayed, queried, and reviewed
    after-the-fact without a database.

    File sinks are the primary observability mechanism.
    The in-memory InMemorySink remains available for tests
    and same-process queries.

Format:
    Each line in a JSONL file is a complete, self-contained audit event:
        {
            "timestamp": "2024-01-15T10:00:00+00:00",
            "event_type": "STARTUP",
            "event_family": "system",
            "severity": "INFO",
            "session_id": "...",
            ...
        }

    Files are UTF-8 encoded and append-only during a session.
    A new file is created for each session (keyed by session_id).

Thread safety:
    JsonlFileSink uses a threading.Lock for write serialization.
    Concurrent emit calls from multiple threads are safe.

Non-goals:
    - No database persistence.
    - No remote/network transmission.
    - No log rotation by size (sessions are bounded by market hours).
    - No encryption at rest.
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, fields
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from hailmary_core.models.events import (
    AnomalyEvent,
    AuditEvent,
    PolicyViolationEvent,
    EventFamily,
    EventSeverity,
    RejectionEvent,
    StateTransitionEvent,
)


# ---------------------------------------------------------------------------
# Event serialization
# ---------------------------------------------------------------------------

class EventSerializer:
    """
    Serialize and deserialize AuditEvent objects to/from plain dicts.

    Handles:
      - datetime → ISO 8601 string with timezone
      - Enum → .value string
      - None fields → preserved as null

    Deserialization reconstructs the richest matching subclass when
    distinguishing fields are present; otherwise returns AuditEvent.
    """

    @staticmethod
    def to_dict(event: AuditEvent) -> dict[str, Any]:
        """Serialize an AuditEvent (or subclass) to a plain JSON-safe dict."""
        d: dict[str, Any] = {}
        for f in fields(event):
            val = getattr(event, f.name)
            if isinstance(val, datetime):
                val = val.isoformat()
            elif hasattr(val, "value"):   # Enum
                val = val.value
            d[f.name] = val
        # Tag the concrete class so deserialization can pick the right type
        d["_event_class"] = type(event).__name__
        return d

    @staticmethod
    def from_dict(d: dict[str, Any]) -> AuditEvent:
        """
        Deserialize a plain dict (from JSONL) back to an AuditEvent subclass.

        Unknown or future fields are silently ignored to preserve forward
        compatibility. Missing required fields default to empty string / None.
        """
        d = dict(d)   # copy — we'll pop internal keys
        event_class_name = d.pop("_event_class", "AuditEvent")

        # Parse datetime
        ts_raw = d.get("timestamp")
        if isinstance(ts_raw, str):
            d["timestamp"] = datetime.fromisoformat(ts_raw)

        # Parse enums
        if isinstance(d.get("event_family"), str):
            try:
                d["event_family"] = EventFamily(d["event_family"])
            except ValueError:
                d["event_family"] = EventFamily.SYSTEM

        if isinstance(d.get("severity"), str):
            try:
                d["severity"] = EventSeverity(d["severity"])
            except ValueError:
                d["severity"] = EventSeverity.INFO

        # Map class name to constructor
        constructors: dict[str, type] = {
            "AuditEvent": AuditEvent,
            "StateTransitionEvent": StateTransitionEvent,
            "RejectionEvent": RejectionEvent,
            "PolicyViolationEvent": PolicyViolationEvent,
            "AnomalyEvent": AnomalyEvent,
        }
        cls = constructors.get(event_class_name, AuditEvent)

        # Keep only fields the constructor accepts
        known = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in d.items() if k in known}

        return cls(**filtered)

    @staticmethod
    def to_jsonl_line(event: AuditEvent) -> str:
        """Return a single JSONL line (no trailing newline) for the event."""
        return json.dumps(EventSerializer.to_dict(event), ensure_ascii=False)

    @staticmethod
    def from_jsonl_line(line: str) -> Optional[AuditEvent]:
        """
        Parse a single JSONL line into an AuditEvent.

        Returns None on parse errors (malformed lines are skipped during replay).
        """
        line = line.strip()
        if not line:
            return None
        try:
            d = json.loads(line)
            return EventSerializer.from_dict(d)
        except (json.JSONDecodeError, TypeError, KeyError, ValueError):
            return None


# ---------------------------------------------------------------------------
# JsonlFileSink
# ---------------------------------------------------------------------------

class JsonlFileSink:
    """
    Audit sink that appends events to a JSONL file.

    Each call appends exactly one JSON line to the file. Parent directories
    are created automatically. The file is opened in append mode so that
    a crash does not lose previously written events.

    Thread-safe: a lock serializes concurrent writes.

    Usage:
        sink = JsonlFileSink(Path("logs/session_001.jsonl"))
        emitter.add_sink(sink)
    """

    def __init__(self, path: Path) -> None:
        """
        Args:
            path: Absolute or relative path to the JSONL log file.
                  Parent directories are created if they do not exist.
        """
        self._path = Path(path)
        self._lock = threading.Lock()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._error_count = 0

    def __call__(self, event: AuditEvent) -> None:
        """Write one JSONL line for the event. Thread-safe."""
        try:
            line = EventSerializer.to_jsonl_line(event)
            with self._lock:
                with self._path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except Exception:
            # File write failures must never crash the trading loop.
            # Increment a counter so tests/health can detect problems.
            self._error_count += 1

    @property
    def path(self) -> Path:
        return self._path

    @property
    def error_count(self) -> int:
        """Number of write failures since construction. Should be 0."""
        return self._error_count

    def line_count(self) -> int:
        """Return the number of lines written (= events written if no errors)."""
        try:
            with self._path.open("r", encoding="utf-8") as f:
                return sum(1 for line in f if line.strip())
        except FileNotFoundError:
            return 0


# ---------------------------------------------------------------------------
# RotatingSessionSink
# ---------------------------------------------------------------------------

class RotatingSessionSink:
    """
    Creates one JSONL log file per session, named by session_id.

    Each session gets its own file:
        <log_dir>/<session_id>.jsonl

    This makes per-session replay trivial — each replay just opens one file.

    Usage:
        sink = RotatingSessionSink(Path("logs/sessions"))
        emitter.add_sink(sink)
    """

    def __init__(self, log_dir: Path) -> None:
        self._log_dir = Path(log_dir)
        self._log_dir.mkdir(parents=True, exist_ok=True)
        self._sinks: dict[str, JsonlFileSink] = {}
        self._lock = threading.Lock()

    def __call__(self, event: AuditEvent) -> None:
        """Route the event to the sink for its session_id."""
        session_id = event.session_id or "UNKNOWN"
        sink = self._get_or_create(session_id)
        sink(event)

    def _get_or_create(self, session_id: str) -> JsonlFileSink:
        with self._lock:
            if session_id not in self._sinks:
                safe_name = "".join(c if c.isalnum() or c in "-_." else "_"
                                    for c in session_id)
                path = self._log_dir / f"{safe_name}.jsonl"
                self._sinks[session_id] = JsonlFileSink(path)
            return self._sinks[session_id]

    def path_for_session(self, session_id: str) -> Optional[Path]:
        """Return the JSONL file path for the given session_id, if it exists."""
        sink = self._sinks.get(session_id)
        return sink.path if sink else None

    @property
    def log_dir(self) -> Path:
        return self._log_dir

    @property
    def active_sessions(self) -> list[str]:
        """List of session IDs that have had events written."""
        return list(self._sinks.keys())


# ---------------------------------------------------------------------------
# Factory helpers
# ---------------------------------------------------------------------------

def open_session_sink(log_dir: Path, session_id: str) -> JsonlFileSink:
    """
    Open a JsonlFileSink for a specific session.

    Convenience function for when the session_id is known at construction time.

    Args:
        log_dir:    Directory to store JSONL files.
        session_id: Session identifier (used as filename).

    Returns:
        A ready-to-use JsonlFileSink.
    """
    safe_name = "".join(c if c.isalnum() or c in "-_." else "_"
                        for c in session_id)
    path = Path(log_dir) / f"{safe_name}.jsonl"
    return JsonlFileSink(path)
