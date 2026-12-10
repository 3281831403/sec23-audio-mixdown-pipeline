"""Bounded, deterministic store for assembled request results.

The cache key is the full request identity ``(bus, min_score, limit)``: all
three fields decide the answer, so two requests that differ in the score
floor or the trim length never share a stale value.

The resident count is a hard bound: ``capacity <= 0`` stores nothing and a
positive capacity never holds more than that many entries.  Eviction is LRU
with insertion order (via :class:`collections.OrderedDict`), so repeated runs
on the same batch produce identical hit/miss and action counts — there is no
random victim choice to make the totals drift.

Values are handed back exactly as they were stored; callers must not mutate
the returned list.
"""

from __future__ import annotations

from collections import OrderedDict


class Cache:
    """A small key/value store with a bounded resident count."""

    def __init__(self, capacity=8):
        self.capacity = int(capacity)
        self._data = OrderedDict()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key_of(spec):
        """Canonical identity of a validated request."""
        return (spec["bus"], spec["min_score"], spec["limit"])

    def get(self, spec):
        key = self.key_of(spec)
        if key in self._data:
            self.hits += 1
            self._data.move_to_end(key)
            return self._data[key]
        self.misses += 1
        return None

    def put(self, spec, value):
        key = self.key_of(spec)
        if self.capacity <= 0:
            return
        if key in self._data:
            self._data[key] = value
            self._data.move_to_end(key)
            return
        while len(self._data) >= self.capacity:
            self._data.popitem(last=False)
        self._data[key] = value

    def stats(self):
        return {"hits": self.hits, "misses": self.misses, "size": len(self._data)}

    def keys(self):
        return sorted(self._data, key=repr)
