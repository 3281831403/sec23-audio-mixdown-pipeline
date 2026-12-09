"""Filing, unified scoring and compact routing structure.

Every accepted stem is reconciled once onto the same routing sheet:

* the feed matrix decides whether a stem can reach a bus at all
  (``stem rate >= bus rate`` and ``stem channels >= bus channels``;
  the target sample rate and channel count on the send list are real
  constraints, not comments);
* the headroom score is the single peak-protection estimate used by both
  live queries and the persisted structure;
* each bus keeps its rows best-first, tie-broken by stem id, so a request
  only walks the ordered prefix it needs.

The same :func:`build_tables` result backs :func:`query.run` and the
round-tripped payload, which keeps the retained sheet and the in-memory
structure同源同值.

Serialisation is a deterministic canonical columnar JSON payload: the
routing-relevant fields of every stem are packed into parallel arrays with
the fixed contract sample-rate set coded as indices (rates are a closed
enum) while channels and peak stay raw integers (both are ranges, not
fixed pools).  There is no wall clock, no randomness and no indentation,
so ``serialize(deserialize(data)) == data`` byte for byte and two builds of
the same batch emit identical bytes.
"""

from __future__ import annotations

import json

from . import Meter
from .ingest import ALLOWED_RATES, PEAK_MAX, PEAK_MIN

BUSES = (
    {"name": "b16", "rate": 16000, "ch": 1, "room": 900, "unit": 7000},
    {"name": "b44", "rate": 44100, "ch": 2, "room": 700, "unit": 16000},
    {"name": "b48", "rate": 48000, "ch": 2, "room": 600, "unit": 19000},
    {"name": "b96", "rate": 96000, "ch": 6, "room": 1000, "unit": 30000},
)

BUS_BY_NAME = {tgt["name"]: tgt for tgt in BUSES}

SCORE_MAX = 1000
SCORE_MIN = 0

_MAGIC = "MDN2"


def score_of(record, tgt):
    """Predicted headroom score for one stem at one bus.

    This is the one scoring formula the whole pipeline agrees on; it is
    integer arithmetic so answers are exact and stable across runs.
    """
    peak = min(int(record["peak"]), int(tgt["room"]))
    score = 200 + 6 * ((peak * 1000) // int(tgt["unit"]))
    return min(SCORE_MAX, max(SCORE_MIN, score))


def feeds(record, tgt):
    """True when the stem's rate and channel count can feed the bus."""
    return int(record["rate"]) >= int(tgt["rate"]) and int(record["ch"]) >= int(tgt["ch"])


def build_table(records, tgt):
    """Return the bus's ordered routing rows.

    Rows are ``(stem, peak, quality)`` sorted by best quality first and by
    stem id ascending on ties — exactly the order a reference reader uses.
    """
    rows = []
    for record in records:
        if not feeds(record, tgt):
            continue
        rows.append((record["stem"], int(record["peak"]), score_of(record, tgt)))
    rows.sort(key=lambda row: (-row[2], row[0]))
    return rows


def build_tables(records):
    """Build every bus table from one accepted record list."""
    return {tgt["name"]: build_table(records, tgt) for tgt in BUSES}


def _structure(records, tables):
    postings = {name: [row[0] for row in rows] for name, rows in tables.items()}
    return {
        "records": records,
        "levels": [dict(tgt) for tgt in BUSES],
        "postings": postings,
        "tables": tables,
        "indexed": len(records),
    }


def build(records, meter=None):
    """File every accepted stem onto the unified routing sheet.

    One unit is charged per accepted stem reconciled (the single pass that
    derives all four bus placements and scores); the per-bus walks themselves
    are part of that reconciliation.
    """
    meter = meter if meter is not None else Meter()
    for _record in records:
        meter.charge(1)
    return _structure(records, build_tables(records))


def serialize(index):
    """Write the routing structure out as deterministic compact bytes."""
    records = index["records"]
    payload = {
        "m": _MAGIC,
        "s": [record["stem"] for record in records],
        "r": [ALLOWED_RATES.index(int(record["rate"])) for record in records],
        "c": [int(record["ch"]) for record in records],
        "p": [int(record["peak"]) for record in records],
    }
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def deserialize(data):
    """Rebuild an index from :func:`serialize` output."""
    payload = json.loads(bytes(data).decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("m") != _MAGIC:
        raise ValueError("unknown index payload")

    stems = payload.get("s")
    rate_codes = payload.get("r")
    channels = payload.get("c")
    peak_codes = payload.get("p")
    if not (
        isinstance(stems, list)
        and isinstance(rate_codes, list)
        and isinstance(channels, list)
        and isinstance(peak_codes, list)
        and len(stems) == len(rate_codes) == len(channels) == len(peak_codes)
    ):
        raise ValueError("malformed index payload")

    records = []
    for position, (stem, rate_code, channel, peak) in enumerate(
        zip(stems, rate_codes, channels, peak_codes)
    ):
        if not isinstance(stem, str):
            raise ValueError("malformed stem in index payload")
        if (
            not isinstance(rate_code, int)
            or isinstance(rate_code, bool)
            or not 0 <= rate_code < len(ALLOWED_RATES)
        ):
            raise ValueError("malformed rate code in index payload")
        if (
            not isinstance(peak, int)
            or isinstance(peak, bool)
            or not PEAK_MIN <= peak <= PEAK_MAX
        ):
            raise ValueError("malformed peak in index payload")
        if (
            not isinstance(channel, int)
            or isinstance(channel, bool)
            or not 1 <= channel <= 8
        ):
            raise ValueError("malformed channel in index payload")
        records.append(
            {
                "id": position,
                "stem": stem,
                "codec": "pcm",
                "rate": ALLOWED_RATES[rate_code],
                "ch": channel,
                "peak": peak,
                "ms": 0,
            }
        )
    return _structure(records, build_tables(records))
