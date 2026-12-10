"""Intake for raw stem manifest lines.

The manifest is a ``|`` separated line with six segments::

    stem|codec|rate|channels|peak|duration_ms

Every segment is validated against the fixed mixdown contract before a stem
is accepted.  A line that fails any check is counted exactly once under a
stable reason code and never reaches the routing table, so the rejection
ledger always adds up to the number of lines dropped.

Each raw line costs one abstract action unit (the touch-and-split pass).
Validation is pure parsing and does not charge per segment; the unified
routing reconciliation is charged once per accepted stem by
:mod:`mixdwn.index`.
"""

from __future__ import annotations

import re

from . import Meter

CODECS = ("pcm", "flac", "aac", "opus")

#: Sample rates a delivered stem may carry (the send list speaks in these).
ALLOWED_RATES = (22050, 24000, 44100, 48000, 96000, 192000)
CHANNEL_MIN, CHANNEL_MAX = 1, 8
PEAK_MIN, PEAK_MAX = 0, 1000
DURATION_MIN_MS, DURATION_MAX_MS = 1000, 3600000

_KEY_RE = re.compile(r"[a-z][a-z0-9_-]{1,15}\Z")
_DIGITS_RE = re.compile(r"[0-9]{1,7}\Z")

# Stable rejection codes, one per contract clause.
REASON_BAD_FIELDS = "bad_fields"
REASON_BAD_STEM = "bad_stem"
REASON_BAD_CODEC = "bad_codec"
REASON_BAD_RATE = "bad_rate"
REASON_BAD_CHANNELS = "bad_channels"
REASON_BAD_PEAK = "bad_peak"
REASON_BAD_DURATION = "bad_duration"


def clean_codec(codec):
    """Normalise a codec spelling: case is irrelevant to the contract."""
    return codec.lower()


def _bump(reasons, code):
    reasons[code] = reasons.get(code, 0) + 1


def _digits(text):
    """Return the int for a strictly decimal field, else ``None``."""
    if not isinstance(text, str) or _DIGITS_RE.match(text) is None:
        return None
    return int(text)


def validate_line(line):
    """Validate one raw manifest line.

    Returns ``(record, None)`` for an accepted line or ``(None, reason)``
    for a rejected one.  The check order mirrors the independent reference
    reader so a line violating several clauses is charged to its first one.
    """
    text = line.strip()
    parts = text.split("|")
    if len(parts) != 6:
        return None, REASON_BAD_FIELDS

    stem, codec_text, rate_text, ch_text, peak_text, ms_text = parts

    if _KEY_RE.match(stem) is None:
        return None, REASON_BAD_STEM

    codec = clean_codec(codec_text)
    if codec not in CODECS:
        return None, REASON_BAD_CODEC

    rate = _digits(rate_text)
    if rate is None or rate not in ALLOWED_RATES:
        return None, REASON_BAD_RATE

    channels = _digits(ch_text)
    if channels is None or not CHANNEL_MIN <= channels <= CHANNEL_MAX:
        return None, REASON_BAD_CHANNELS

    peak = _digits(peak_text)
    if peak is None or not PEAK_MIN <= peak <= PEAK_MAX:
        return None, REASON_BAD_PEAK

    duration_ms = _digits(ms_text)
    if duration_ms is None or not DURATION_MIN_MS <= duration_ms <= DURATION_MAX_MS:
        return None, REASON_BAD_DURATION

    return (
        {
            "stem": stem,
            "codec": codec,
            "rate": rate,
            "ch": channels,
            "peak": peak,
            "ms": duration_ms,
        },
        None,
    )


def parse_lines(lines, meter=None):
    """Split and validate raw lines into records.

    Returns ``(records, reasons)`` where ``reasons`` maps a short reason code
    to the number of lines dropped for it.  Record ids are assigned in
    acceptance order inside this call; the pipeline re-numbers records across
    the whole batch afterwards.
    """
    meter = meter if meter is not None else Meter()
    records = []
    reasons = {}
    for line in lines:
        meter.charge(1)
        record, reason = validate_line(line)
        if record is None:
            _bump(reasons, reason)
            continue
        record["id"] = len(records)
        records.append(record)
    return records, reasons
