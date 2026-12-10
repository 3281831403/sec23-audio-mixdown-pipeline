"""Request validation and result assembly.

A request names one target bus, an integer score floor and a positive trim
limit.  Validation is strict and happens before any state is touched: a
rejected request is answered with ``ok=False`` by the pipeline and never
charges the meter, touches the cache or moves the run counters.

Assembly reads the bus's pre-ordered routing table (the same sheet the
index serialises).  Because rows are best-first, the scan stops as soon as
the floor fails or the limit is filled, so one request touches at most
``limit + 1`` rows and the cost does not grow with the corpus size.
"""

from __future__ import annotations

from . import Meter
from . import index as index_mod

SCORE_MAX = 1000
LIMIT_MAX = 50
LIMIT_MIN = 1
FLOOR_MIN = 0

_FIELDS = ("bus", "min_score", "limit")


def _is_int(value):
    """True for real ints only (``bool`` is an int subclass but not a score)."""
    return isinstance(value, int) and not isinstance(value, bool)


def validate(spec):
    """Return ``(ok, reason)`` for a request.

    The request must be a mapping with exactly the three documented fields,
    a known bus name, an integer floor in ``[0, 1000]`` and an integer
    limit in ``[1, 50]``.
    """
    if not isinstance(spec, dict):
        return False, "bad_spec"
    if set(spec.keys()) != set(_FIELDS):
        return False, "bad_keys"

    bus = spec["bus"]
    if not isinstance(bus, str) or bus not in index_mod.BUS_BY_NAME:
        return False, "bad_target"

    floor = spec["min_score"]
    if not _is_int(floor) or not FLOOR_MIN <= floor <= SCORE_MAX:
        return False, "bad_floor"

    limit = spec["limit"]
    if not _is_int(limit) or not LIMIT_MIN <= limit <= LIMIT_MAX:
        return False, "bad_limit"

    return True, ""


def _hit(record_row, name):
    stem, peak, quality = record_row
    return {
        "id": stem,
        "bus": name,
        "quality": quality,
        "peak": peak,
    }


def run(index, cache, spec, meter=None):
    """Assemble the hits for one already-validated request."""
    meter = meter if meter is not None else Meter()

    cached = cache.get(spec)
    if cached is not None:
        return cached

    name = spec["bus"]
    floor = spec["min_score"]
    limit = spec["limit"]
    rows = index["tables"][name]

    hits = []
    for row in rows:
        meter.charge(1)
        _stem, _peak, quality = row
        if quality < floor:
            # Rows are sorted by descending quality: nothing later can pass.
            break
        hits.append(_hit(row, name))
        if len(hits) >= limit:
            break

    cache.put(spec, hits)
    return hits
