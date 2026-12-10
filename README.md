# HailMary (showcase)

This is a small, public slice of HailMary, a paper options trading desk I built on Alpaca.

The full system stays private. That's on purpose. What's here is the plumbing I'm comfortable
showing: how the desk writes down everything it does and how it tracks its own health.
What it trades, when it trades and how it decides are not in this repo, and they won't be.

## How I got here

I started out at Online Trading Academy. I had a little office, my wife was in the room, and I
was trading the news while Ben Bernanke was speaking for the Fed. She asked me something, I
turned to answer her, and turned back to the trade. That moment stuck with me. A person can't
watch everything at once, and I figured a program could. So I started learning to code.

The real turning point came later, during the AMC run. I was having a great day and then
trading got halted. After that I stopped trying to do it all by hand. I've been building
trading robots ever since.

The goal is to be a quant. I don't want to depend on sitting in front of a screen at 6 AM
for the rest of my life, and maybe one day this turns into a fund. I finally got everything
working: the desk runs on its own on market days, on paper, and it logs every step.

## What the desk does (big picture)

- Pulls market data in, narrows down what's worth looking at, and runs it through a private
  signal layer.
- Every trade idea has to clear a risk gate before an order goes out. The caps are enforced in
  code, not by me remembering them.
- Every decision is written as a structured event. If something goes wrong, I can replay the
  day from the log and see exactly what the desk saw and why it did what it did.
- It's paper only. No real money runs through it.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the block diagram.

## What's in this repo

| Path | What it is |
|---|---|
| `src/hailmary_core/models/events.py` | The event shapes every part of the desk writes to the log |
| `src/hailmary_core/audit_sinks.py` | Writes those events to JSONL files, one file per session, and reads them back |
| `src/hailmary_core/health.py` | Heartbeat and degraded mode: stale data blocks new entries instead of being ignored |
| `src/hailmary_core/utils/` | Readable IDs and Pacific-time helpers (the window values are placeholders) |
| `tests/unit/` | The unit tests for the files above |

Some names and values were swapped for neutral placeholders on the way out. That's why a few
things read a little generic.

## Run the tests

Python 3.11 or newer, plus pytest.

```
pip install pytest
PYTHONPATH=src python -m pytest -q
```

On Windows PowerShell use `$env:PYTHONPATH="src"` first.

## License

MIT. See [LICENSE](LICENSE).
