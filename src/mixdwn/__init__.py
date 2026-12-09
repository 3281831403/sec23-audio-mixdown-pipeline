"""Audio mixdown planning pipeline

A mixdown service keeps a handful of output buses with their own sample
rate, channel count and headroom budget.  Every stem is routed to the buses
it can feed, and a request picks the stems with the most headroom for one bus.

Stages talk to each other through plain dicts.  The shapes below are part of the
public contract and must stay stable:

    Record = {"id": int, "stem": str, "codec": str, "rate": int, "ch": int, "peak": int, "ms": int}
    Hit    = {"id": str, "bus": str, "quality": int, "peak": int}
    Request = {"bus": str, "min_score": int, "limit": int}
    State  = see :mod:`mixdwn.pipeline`

Target buses are ``b16``, ``b44``, ``b48``, ``b96``; the bus table
lives in :mod:`mixdwn.index`.

Work is accounted in abstract units.  Every stage charges a unit for each item
it touches (a manifest line, a filed stem, a posting entry, an emitted hit).
When a caller supplies a meter the stage charges that one, otherwise it charges
a throw-away meter; that keeps the accounting free of module level state and
reproducible from run to run.
"""

__all__ = ["Meter", "__version__"]

__version__ = "1"


class Meter:
    """Accumulates abstract work units."""

    __slots__ = ("ops",)

    def __init__(self):
        self.ops = 0

    def charge(self, units=1):
        units = int(units)
        if units > 0:
            self.ops += units

    def reset(self):
        self.ops = 0

    def __repr__(self):  # pragma: no cover - debugging aid
        return "Meter(ops=%d)" % self.ops