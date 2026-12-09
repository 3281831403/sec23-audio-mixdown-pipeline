"""Public checks for the Audio mixdown planning pipeline.

The batch below is generated deterministically so a failure is reproducible.
Nothing here measures a budget; it pins the contract the counted targets are
built on: what a batch reports about itself, what a hit looks like, how the
score floor narrows a result, that the payload round-trips and that the summary
carries the documented fields.
"""

from __future__ import annotations

import json
import random
import re

from mixdwn import cache, index, pipeline, query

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


def test_batch_counts_clean_and_malformed():
    lines = make_lines(11, 40) + bad_lines()
    state = pipeline.build(lines)
    report = pipeline.summarize(state)
    assert report["clips"] == 40
    assert report["rejected"] == len(bad_lines())
    assert report["total"] == len(lines)
    assert sum(report["reject_reasons"].values()) == len(bad_lines())


def test_request_shape_and_order():
    lines = make_lines(12, 60)
    state = pipeline.build(lines)
    spec = {"bus": "b16", "min_score": 300, "limit": 5}
    answer = pipeline.plan(state, spec)
    assert answer["ok"] is True
    hits = answer["hits"]
    assert isinstance(hits, list) and 0 < len(hits) <= spec["limit"]
    for hit in hits:
        assert set(hit) == {"id", "bus", "quality", "peak"}
        assert isinstance(hit["id"], str)
        assert hit["bus"] == spec["bus"]
        assert isinstance(hit["quality"], int) and not isinstance(hit["quality"], bool)
        assert isinstance(hit["peak"], int) and not isinstance(hit["peak"], bool)
    order = [(-hit["quality"], hit["id"]) for hit in hits]
    assert order == sorted(order)


def test_score_floor_narrows_result():
    lines = make_lines(13, 80)
    records = parse_reference(lines)
    state = pipeline.build(lines)
    for spec in ([
        {"bus": "b16", "min_score": 400, "limit": 4},
        {"bus": "b44", "min_score": 350, "limit": 3},
        {"bus": "b48", "min_score": 300, "limit": 6},
    ]):
        got = [hit["id"] for hit in pipeline.plan(state, spec)["hits"]]
        want = [hit["id"] for hit in reference_hits(records, spec)]
        assert got == want, spec


def test_serialized_payload_roundtrips():
    lines = make_lines(14, 60) + bad_lines()
    records = parse_reference(lines)
    state = pipeline.build(lines)
    data = index.serialize(state["index"])
    assert isinstance(data, bytes) and data
    restored = index.deserialize(data)
    assert index.serialize(restored) == data
    for spec in ([
        {"bus": "b16", "min_score": 300, "limit": 4},
        {"bus": "b48", "min_score": 350, "limit": 3},
        {"bus": "b96", "min_score": 250, "limit": 6},
    ]):
        from_copy = query.run(restored, cache.Cache(8), spec)
        assert [hit["id"] for hit in from_copy] == [
            hit["id"] for hit in reference_hits(records, spec)
        ], spec


def test_summary_schema_and_rendered_text():
    lines = make_lines(15, 50)
    state = pipeline.build(lines)
    assert pipeline.plan(state, {"bus": "b44", "min_score": 300, "limit": 3})["ok"] is True
    report = pipeline.summarize(state)
    expected = {
        "clips",
        "rejected",
        "reject_reasons",
        "total",
        "indexed",
        "plans",
        "candidates",
        "cache_hits",
        "cache_misses",
        "top_codecs",
        "version",
    }
    assert set(report) == expected
    assert report["version"] == "1"
    assert report["plans"] == 1
    assert report["clips"] == 50
    rendered = pipeline.text(state)
    parsed = json.loads(rendered)
    assert parsed == report
    assert parsed["top_codecs"]
    for entry in parsed["top_codecs"]:
        assert isinstance(entry, list) and len(entry) == 2
        assert isinstance(entry[0], str) and isinstance(entry[1], int)