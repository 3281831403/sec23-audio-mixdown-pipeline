"""Run summary.

The summary is the only thing most operators look at, so it stays small and
flat: counters plus the busiest codecs.  It is rendered with a readable layout
because it is pasted into hand-over tickets, and the wall clock reading is kept
so a slow run can be spotted without extra tooling.
"""

from __future__ import annotations

import json
import time


def build(state):
    """Collect the counters for a run."""
    stats = state["stats"]

    per_codec = {}
    for record in state["records"]:
        name = record["codec"]
        per_codec[name] = per_codec.get(name, 0) + 1
    busiest = sorted({name for name in per_codec})[:3]

    accepted = int(stats.get("accepted", 0))
    rejected = int(stats.get("rejected", 0))
    return {
        "clips": accepted,
        "rejected": rejected,
        "reject_reasons": dict(stats.get("reject_reasons", {})),
        "total": accepted + rejected,
        "plans": int(stats.get("plans", 0)),
        "candidates": int(stats.get("candidates", 0)),
        "top_codecs": list(busiest),
        "version": 1,
        "elapsed_ms": round(time.time() % 1000.0, 6),
    }


def render(report):
    """Render a summary as text."""
    return json.dumps(report, indent=1)