"""End to end wiring.

``build`` turns a batch of manifest lines into the state every later call
works against; ``plan`` answers one request; ``summarize`` and ``text``
expose the run summary.

The intake is fed one line at a time so a very large batch never has to be
materialised twice, which keeps peak memory flat when the collector replays
a busy hour.

Meter accounting is deliberately split in two:

* the caller-supplied (or build-local) meter counts intake/index work and is
  the number the intake budget is measured against;
* ``state["meter"]`` is a fresh query-side meter that only ``plan`` charges,
  so the request budget never includes the cost of reading the batch.

A rejected request is validated before any stage runs: it returns
``{"ok": False, "error": ...}`` and leaves the cache, counters, meter,
summary text and serialized structure untouched.
"""

from __future__ import annotations

from . import Meter
from . import cache as cache_mod
from . import index as index_mod
from . import ingest as ingest_mod
from . import query as query_mod
from . import report as report_mod

DEFAULT_CAPACITY = 8


def build(lines, capacity=DEFAULT_CAPACITY, meter=None):
    """Build the state for a batch of manifest lines."""
    meter = meter if meter is not None else Meter()
    records = []
    reasons = {}
    for line in lines:
        kept, dropped = ingest_mod.parse_lines([line], meter=meter)
        records.extend(kept)
        for code, count in dropped.items():
            reasons[code] = reasons.get(code, 0) + count

    # Acceptance order is the canonical record id order for the whole batch.
    for position, record in enumerate(records):
        record["id"] = position

    index_obj = index_mod.build(records, meter=meter)
    rejected = sum(reasons.values())
    return {
        "capacity": capacity,
        "records": records,
        "index": index_obj,
        "cache": cache_mod.Cache(capacity),
        "meter": Meter(),
        "stats": {
            "accepted": len(records),
            "rejected": rejected,
            "reject_reasons": reasons,
            "plans": 0,
            "candidates": 0,
        },
    }


def plan(state, spec):
    """Answer one request; ``{"ok": True, "hits": [...]}`` or a refusal."""
    ok, reason = query_mod.validate(spec)
    if not ok:
        return {"ok": False, "error": reason}

    hits = query_mod.run(
        state["index"], state["cache"], spec, meter=state["meter"]
    )
    state["stats"]["plans"] += 1
    state["stats"]["candidates"] += len(hits)
    return {"ok": True, "hits": hits}


def summarize(state):
    """Return the run summary for a state."""
    return report_mod.build(state)


def text(state):
    """Return the rendered run summary for a state."""
    return report_mod.render(report_mod.build(state))
