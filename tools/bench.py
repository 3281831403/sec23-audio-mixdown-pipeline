"""Print the current value of every counted target next to its threshold.

Run from the repository root::

    python tools/bench.py

The batch is generated here, so the numbers move only when the implementation
moves.  Every line is one target: current value, comparison, threshold, verdict.
"""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mixdwn import Meter, index, pipeline  # noqa: E402

CODECS = ('pcm', 'flac', 'aac', 'opus')
POOLS = (
    (22050, 24000, 44100, 48000, 96000, 192000),
    (1, 2, 4, 6, 8),
    (0, 150, 300, 450, 600, 750, 900, 1000),
    (4000, 15000, 30000, 60000, 120000, 600000)
)
RATES = (22050, 24000, 44100, 48000, 96000, 192000)
CH_MIN, CH_MAX = 1, 8
PEAK_MIN, PEAK_MAX = 0, 1000
MS_MIN, MS_MAX = 1000, 3600000
LEVELS = index.BUSES
LEVEL_BY_NAME = index.BUS_BY_NAME

FLOORS = (250, 400, 550, 700)
TIGHT_FLOORS = (200, 250, 300, 350, 400, 450, 500, 600, 700, 800)
LIMITS = (3, 5, 8, 12)

CORPUS = 200
BAD = 20
REQUESTS = 36
CAPACITY = 8

SCALE_CORPUS = 2000
SCALE_BAD = 200

BUILD_OPS_MAX = 399
INDEX_BYTES_MAX = 3452
PLAN_OPS_MAX = 300
TIGHT_OPS_MAX = 59
WARM_RATIO_MAX = 0.05
ACC_MIN = 0.98
SCALE_BUILD_OPS_MAX = 3990
SCALE_BYTES_MAX = 33789
SCALE_PLAN_OPS_MAX = 326
SCALE_TIGHT_OPS_MAX = 61
ACCEPTED_EXPECT = CORPUS - BAD
SCALE_ACCEPTED_EXPECT = SCALE_CORPUS - SCALE_BAD
SUMMARY_FIELDS = 11

_KEY = re.compile(r"[a-z][a-z0-9_-]{1,15}\Z")
_DIGITS = re.compile(r"[0-9]{1,7}\Z")


def make_lines(seed, n):
    """Deterministic batch of well formed manifest lines."""
    rng = random.Random(seed)
    lines = []
    for position in range(n):
        key = "c%04d" % (position + 1)
        codec = rng.choice(CODECS)
        if rng.random() < 0.15:
            codec = codec.upper()
        values = [rng.choice(pool) for pool in POOLS]
        lines.append("|".join([key, codec] + [str(value) for value in values]))
    return lines


def bad_lines():
    """Twenty malformed manifest lines, covering every rejection reason."""
    return ["not-a-mixdown-line", "s0001|pcm|48000|2|600", "s0001|pcm|48000|2|600|30000|extra", "", "S0001|pcm|48000|2|600|30000", "0001|pcm|48000|2|600|30000", "s|pcm|48000|2|600|30000", "s0001|mp3|48000|2|600|30000", "s0001||48000|2|600|30000", "s0001|pcmx|48000|2|600|30000", "s0001|pcm|44099|2|600|30000", "s0001|pcm|48000|12|600|30000", "s0001|pcm|48000|two|600|30000", "s0001|pcm|48000|0|600|30000", "s0001|pcm|48000|2|1001|30000", "s0001|pcm|48000|2|-1|30000", "s0001|pcm|48000|2|loud|30000", "s0001|pcm|48000|2|600|999", "s0001|pcm|48000|2|600|3600001", "s0001|pcm|48000|2|600|30s"]


def parse_reference(lines):
    """Independent reading of a batch, used as ground truth."""
    records = []
    for line in lines:
        parts = line.strip().split("|")
        if len(parts) != 6:
            continue
        stem, codec, rate_text, ch_text, peak_text, ms_text = parts
        if not _KEY.match(stem):
            continue
        codec = codec.lower()
        if codec not in CODECS:
            continue
        if not _DIGITS.match(rate_text) or int(rate_text) not in RATES:
            continue
        rate = int(rate_text)
        if not _DIGITS.match(ch_text):
            continue
        ch = int(ch_text)
        if not CH_MIN <= ch <= CH_MAX:
            continue
        if not _DIGITS.match(peak_text):
            continue
        peak = int(peak_text)
        if not PEAK_MIN <= peak <= PEAK_MAX:
            continue
        if not _DIGITS.match(ms_text):
            continue
        ms = int(ms_text)
        if not MS_MIN <= ms <= MS_MAX:
            continue
        records.append(
            {
                "id": len(records),
                "stem": stem,
                "codec": codec,
                "stem": stem,
                "codec": codec,
                "rate": rate,
                "ch": ch,
                "peak": peak,
                "ms": ms,
            }
        )
    return records


def reference_score(record, target):
    score = 200 + 6 * ((min(record["peak"], target["room"]) * 1000) // target["unit"])
    return min(1000, max(0, score))


def reference_feeds(record, target):
    return record["rate"] >= target["rate"] and record["ch"] >= target["ch"]


def reference_hits(records, spec):
    target = LEVEL_BY_NAME[spec["bus"]]
    rows = []
    for record in records:
        if not reference_feeds(record, target):
            continue
        score = reference_score(record, target)
        if score < spec["min_score"]:
            continue
        rows.append((score, record))
    rows.sort(key=lambda pair: (-pair[0], pair[1]["stem"]))
    return [
        {
            "id": record["stem"],
            "bus": target["name"],
            "quality": score,
            "peak": record["peak"],
        }
        for score, record in rows[: spec["limit"]]
    ]


def make_requests(seed, n, limit=None):
    rng = random.Random(seed)
    floors = FLOORS if limit is None else TIGHT_FLOORS
    requests = []
    seen = set()
    attempts = 0
    while len(requests) < n:
        attempts += 1
        if attempts > 40000:
            raise ValueError("cannot build %d distinct requests" % n)
        spec = {
            "bus": rng.choice([target["name"] for target in LEVELS]),
            "min_score": rng.choice(floors),
            "limit": limit if limit is not None else rng.choice(LIMITS),
        }
        key = (spec["bus"], spec["min_score"], spec["limit"])
        if key in seen:
            continue
        seen.add(key)
        requests.append(spec)
    return requests


def batch_with_rejects(seed, total, bad):
    good = make_lines(seed, total - bad)
    half = len(good) // 2
    noisy = bad_lines() * (bad // len(bad_lines()))
    return good[:half] + noisy + good[half:]


def f1(got, want):
    got_ids = {hit["id"] for hit in got}
    want_ids = {hit["id"] for hit in want}
    if not want_ids:
        return 1.0 if not got_ids else 0.0
    if not got_ids:
        return 0.0
    common = len(got_ids & want_ids)
    if not common:
        return 0.0
    precision = common / len(got_ids)
    recall = common / len(want_ids)
    return 2 * precision * recall / (precision + recall)


def count_floats(node):
    if isinstance(node, dict):
        return sum(count_floats(value) for value in node.values())
    if isinstance(node, list):
        return sum(count_floats(value) for value in node)
    return 1 if isinstance(node, float) else 0


def canonical(text):
    return json.dumps(
        json.loads(text), sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )


BAD_REQUESTS = (
    {"bus": "b16", "min_score": 400, "limit": 5, "extra": 1},
    {"bus": "nope", "min_score": 400, "limit": 5},
    {"bus": "B16", "min_score": 400, "limit": 5},
    {"bus": "b16", "min_score": -1, "limit": 5},
    {"bus": "b16", "min_score": 1001, "limit": 5},
    {"bus": "b16", "min_score": 400, "limit": 0},
    {"bus": "b16", "min_score": 400, "limit": 51},
    {"bus": "b16", "min_score": True, "limit": 5},
    {"bus": "b16", "min_score": 400.5, "limit": 5},
    {"bus": "b16", "min_score": 400, "limit": True},
    {"bus": "b16", "min_score": 400, "limit": "5"},
    {"bus": "b16", "min_score": 400},
    {"bus": 7, "min_score": 400, "limit": 5},
    {"min_score": 400, "limit": 5},
    "not a request",
    7,
    None,
    [],
)


def rows():
    out = []
    lines = batch_with_rejects(49, CORPUS, BAD)

    build_meter = Meter()
    state = pipeline.build(lines, capacity=CAPACITY, meter=build_meter)
    out.append(("intake ops", build_meter.ops, "<=", BUILD_OPS_MAX))

    report = pipeline.summarize(state)
    out.append(("clips accepted", report.get("clips"), "==", ACCEPTED_EXPECT))
    out.append(("lines rejected", report.get("rejected"), "==", BAD))
    out.append(("summary fields", len(report), "==", SUMMARY_FIELDS))

    payload_lines = batch_with_rejects(48, CORPUS, BAD)
    payload_state = pipeline.build(payload_lines, capacity=CAPACITY)
    payload = index.serialize(payload_state["index"])
    out.append(("serialized bytes", len(payload), "<=", INDEX_BYTES_MAX))
    out.append(("payload round trip", 1 if index.serialize(index.deserialize(payload)) == payload else 0, "==", 1))

    plan_lines = batch_with_rejects(44, CORPUS, BAD)
    plan_reference = parse_reference(plan_lines)
    plan_state = pipeline.build(plan_lines, capacity=CAPACITY)
    requests = make_requests(103, REQUESTS)
    scores = []
    for spec in requests:
        got = pipeline.plan(plan_state, spec)["hits"]
        scores.append(f1(got, reference_hits(plan_reference, spec)))
    out.append(("mean quality f1", round(sum(scores) / len(scores), 4), ">=", ACC_MIN))
    out.append(("request ops (36)", plan_state["meter"].ops, "<=", PLAN_OPS_MAX))

    tight_lines = batch_with_rejects(45, CORPUS, BAD)
    tight_state = pipeline.build(tight_lines, capacity=CAPACITY)
    for spec in make_requests(111, REQUESTS, limit=1):
        pipeline.plan(tight_state, spec)
    out.append(("request ops (limit 1)", tight_state["meter"].ops, "<=", TIGHT_OPS_MAX))

    warm_lines = batch_with_rejects(46, CORPUS, BAD)
    warm_reference = parse_reference(warm_lines)
    warm_state = pipeline.build(warm_lines, capacity=CAPACITY)
    warm_specs = [
        {"bus": LEVELS[position % len(LEVELS)]["name"],
         "min_score": FLOORS[position % len(FLOORS)], "limit": 5}
        for position in range(8)
    ]
    before = warm_state["meter"].ops
    first = [pipeline.plan(warm_state, spec)["hits"] for spec in warm_specs]
    first_cost = warm_state["meter"].ops - before
    before = warm_state["meter"].ops
    second = [pipeline.plan(warm_state, spec)["hits"] for spec in warm_specs]
    second_cost = warm_state["meter"].ops - before
    ratio = 1.0 if not first_cost else round(second_cost / first_cost, 3)
    out.append(("warm/cold ops ratio", ratio, "<=", WARM_RATIO_MAX))
    warm_wrong = sum(
        1
        for spec, hits in zip(warm_specs, second)
        if f1(hits, reference_hits(warm_reference, spec)) < 1.0
    )
    out.append(("warm requests wrong", warm_wrong, "==", 0))

    cold = pipeline.build(plan_lines, capacity=CAPACITY)
    mismatches = 0
    for spec in requests[:12]:
        want = reference_hits(plan_reference, spec)
        a = pipeline.plan(cold, spec)["hits"]
        b = pipeline.plan(cold, spec)["hits"]
        if a != b or f1(a, want) < 1.0:
            mismatches += 1
    out.append(("consistency mismatches", mismatches, "==", 0))

    capacity_wrong = 0
    for capacity in (0, 1, 3, 8):
        probe = pipeline.build(plan_lines, capacity=capacity)
        for spec in requests[:8]:
            if pipeline.plan(probe, spec)["hits"] != reference_hits(plan_reference, spec):
                capacity_wrong += 1
    out.append(("answers vs capacity", capacity_wrong, "==", 0))

    store = pipeline.build(plan_lines, capacity=4)
    for spec in make_requests(33, 20):
        pipeline.plan(store, spec)
    out.append(("store size at cap 4", store["cache"].stats()["size"], "<=", 4))

    poisoned = pipeline.build(
        make_lines(24, CORPUS - BAD)[:90]
        + ["zzclip|h265|1920|1080|9000|60000"]
        + make_lines(24, CORPUS - BAD)[90:],
        capacity=CAPACITY,
    )
    out.append(("clips kept", pipeline.summarize(poisoned).get("clips"), "==", ACCEPTED_EXPECT))

    probe = pipeline.build(plan_lines, capacity=CAPACITY)
    before_text = pipeline.text(probe)
    before_bytes = index.serialize(probe["index"])
    leaked = 0
    for spec in BAD_REQUESTS:
        try:
            answer = pipeline.plan(probe, spec)
            if answer.get("ok"):
                leaked += 1
        except Exception:
            leaked += 1
    if pipeline.text(probe) != before_text or index.serialize(probe["index"]) != before_bytes:
        leaked += 1
    out.append(("bad requests accepted", leaked, "==", 0))

    malformed_state = pipeline.build(bad_lines(), capacity=CAPACITY)
    out.append(
        (
            "malformed rejected",
            pipeline.summarize(malformed_state).get("rejected"),
            "==",
            len(bad_lines()),
        )
    )

    one = pipeline.build(plan_lines, capacity=CAPACITY)
    two = pipeline.build(plan_lines, capacity=CAPACITY)
    out.append(
        (
            "identical bytes",
            1 if index.serialize(one["index"]) == index.serialize(two["index"]) else 0,
            "==",
            1,
        )
    )
    out.append(("identical summary", 1 if pipeline.text(one) == pipeline.text(two) else 0, "==", 1))
    summary = pipeline.summarize(one)
    out.append(("summary floats", count_floats(summary), "==", 0))
    out.append(
        (
            "canonical text",
            1 if pipeline.text(one) == canonical(pipeline.text(one)) else 0,
            "==",
            1,
        )
    )

    scale_lines = batch_with_rejects(71, SCALE_CORPUS, SCALE_BAD)
    scale_reference = parse_reference(scale_lines)
    scale_meter = Meter()
    scale_state = pipeline.build(scale_lines, capacity=CAPACITY, meter=scale_meter)
    out.append(("intake ops (2000)", scale_meter.ops, "<=", SCALE_BUILD_OPS_MAX))
    out.append(
        (
            "clips accepted (2000)",
            pipeline.summarize(scale_state).get("clips"),
            "==",
            SCALE_ACCEPTED_EXPECT,
        )
    )
    out.append(
        (
            "serialized bytes (2000)",
            len(index.serialize(scale_state["index"])),
            "<=",
            SCALE_BYTES_MAX,
        )
    )
    scale_scores = []
    for spec in make_requests(72, REQUESTS):
        got = pipeline.plan(scale_state, spec)["hits"]
        scale_scores.append(f1(got, reference_hits(scale_reference, spec)))
    out.append(
        (
            "mean quality f1 (2000)",
            round(sum(scale_scores) / len(scale_scores), 4),
            ">=",
            ACC_MIN,
        )
    )
    out.append(("request ops (2000, 36)", scale_state["meter"].ops, "<=", SCALE_PLAN_OPS_MAX))
    scale_tight = pipeline.build(scale_lines, capacity=CAPACITY)
    for spec in make_requests(73, REQUESTS, limit=1):
        pipeline.plan(scale_tight, spec)
    out.append(
        ("request ops (2000, limit 1)", scale_tight["meter"].ops, "<=", SCALE_TIGHT_OPS_MAX)
    )
    return out


def main():
    print("%-28s %14s %5s %-10s %s" % ("target", "value", "", "threshold", "verdict"))
    failures = 0
    try:
        measured = rows()
    except Exception as exc:  # pragma: no cover - the initial build can raise
        print("measurement failed: %r" % (exc,))
        return 1
    for name, value, op, limit in measured:
        if op == "<=":
            ok = value is not None and value <= limit
        elif op == ">=":
            ok = value is not None and value >= limit
        else:
            ok = value == limit
        failures += 0 if ok else 1
        print(
            "%-28s %14s %5s %-10s %s"
            % (name, value, "", op + " " + str(limit), "PASS" if ok else "FAIL")
        )
    print("\n%d/%d targets met" % (len(measured) - failures, len(measured)))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())