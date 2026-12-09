"""Run summary.

The summary is the only thing most operators look at, so it stays small,
flat and deterministic: counters plus the busiest codecs as
``[name, count]`` pairs.  Rendering is canonical JSON (sorted keys, compact
separators, ASCII escaped) so the hand-over ticket is byte-identical for
two replays of the same batch and the rendered text is itself the canonical
form.  No wall-clock reading is kept: a ticket that changes bytes on every
read is exactly the "two versions of one list" failure this pipeline forbids.
"""

from __future__ import annotations

import json


def build(state):
    """Collect the counters for a run."""
    stats = state["stats"]

    per_codec = {}
    for record in state["records"]:
        name = record["codec"]
        per_codec[name] = per_codec.get(name, 0) + 1

    # Busiest first; ties broken by codec name so the ticket is stable.
    busiest = sorted(per_codec.items(), key=lambda item: (-item[1], item[0]))[:3]
    top_codecs = [[name, count] for name, count in busiest]

    accepted = int(stats.get("accepted", 0))
    rejected = int(stats.get("rejected", 0))
    cache_stats = state["cache"].stats()

    return {
        "clips": accepted,
        "rejected": rejected,
        "reject_reasons": dict(stats.get("reject_reasons", {})),
        "total": accepted + rejected,
        "indexed": len(state["records"]),
        "plans": int(stats.get("plans", 0)),
        "candidates": int(stats.get("candidates", 0)),
        "cache_hits": int(cache_stats.get("hits", 0)),
        "cache_misses": int(cache_stats.get("misses", 0)),
        "top_codecs": top_codecs,
        "version": "1",
    }


def render(report):
    """Render a summary as canonical, deterministic JSON text."""
    return json.dumps(
        report, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
