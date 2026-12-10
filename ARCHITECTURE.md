# Architecture (block level)

This is the shape of the desk, not the recipe. The signal layer is a black box on purpose.

```mermaid
flowchart LR
    A[Market data in<br/>quotes, bars, option chains] --> B[Screener<br/>narrows the list]
    B --> C[[Signal layer<br/>private]]
    C --> D{Risk gate<br/>caps enforced in code}
    D -- pass --> E[Orders<br/>paper broker]
    D -- block --> L
    E --> F[Open positions<br/>and exits]
    F --> E
    H[Health monitor<br/>stale data blocks entries] -.-> D
    A -.-> H

    A --> L[(Audit log<br/>JSONL, one file per session)]
    B --> L
    C --> L
    E --> L
    F --> L
    H --> L
```

## How the pieces talk

- **Everything is an event.** Each block writes what it saw and what it decided as a typed event
  (see `models/events.py`). Events go to a JSONL file per session (see `audit_sinks.py`), so a
  whole day can be read back and replayed later.
- **The risk gate sits in front of every order.** If a trade idea doesn't clear it, no order goes
  out, and the rejection itself gets logged with a reason.
- **Health is explicit.** When a data feed goes stale the monitor marks the desk degraded and new
  entries stop until it clears (see `health.py`). It never just keeps going quietly.
- **Paper only.** Orders go to a paper trading account.

## What's not in this repo

The signal layer, the screener rules, the risk numbers, the exit logic, the config and the list
of what it trades. Those stay private.
