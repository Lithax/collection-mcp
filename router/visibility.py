"""Per-connection tool visibility when auth is on: what a connection sees listed, and the leases an agent holds.

callable   = what the grants allow (rauth). Never widened here.
advertised = (the connection's base list + its live leases) within the grants.
A lease is one (server, tool) for one connection. It lapses after `ttl` idle seconds; any call to the tool renews it.
"""

from __future__ import annotations

import time


class Visibility:
    def __init__(self) -> None:
        self._leases: dict[str, dict[tuple[str, str], tuple[float, float]]] = {}  # key -> tool -> (expiry, ttl)
        self._calls: dict[tuple[str, str, str], int] = {}  # proxied calls, for the once-only hint
        self._hinted: set[tuple[str, str, str]] = set()

    def clear(self) -> None:
        self._leases.clear()
        self._calls.clear()
        self._hinted.clear()

    def lease(self, key: str, server: str, tool: str, ttl: float) -> None:
        self._leases.setdefault(key, {})[(server, tool)] = (time.monotonic() + ttl, ttl)

    def is_leased(self, key: str, server: str, tool: str) -> bool:
        item = self._leases.get(key, {}).get((server, tool))
        return item is not None and item[0] > time.monotonic()

    def renew(self, key: str, server: str, tool: str) -> None:
        if self.is_leased(key, server, tool):
            self.lease(key, server, tool, self._leases[key][(server, tool)][1])

    def release(self, key: str, server: str, tool: str) -> bool:
        return self._leases.get(key, {}).pop((server, tool), None) is not None

    def leased(self, key: str) -> list[tuple[str, str]]:
        now = time.monotonic()
        return sorted(t for t, (expiry, _) in self._leases.get(key, {}).items() if expiry > now)

    def leased_tools(self, server: str) -> set[str]:
        """Tool names of `server` that anybody holds a lease on (they need to be registered)."""
        now = time.monotonic()
        return {t for items in self._leases.values() for (s, t), (exp, _) in items.items() if s == server and exp > now}

    def nearest_expiry_ms(self, key: str) -> int | None:
        """Milliseconds until the soonest active lease for `key` expires, or None if none."""
        now = time.monotonic()
        rem = [exp - now for exp, _ in self._leases.get(key, {}).values() if exp > now]
        if not rem:
            return None
        return max(1, int(min(rem) * 1000))

    def purge(self) -> set[str]:
        """Drop lapsed leases; returns the connections whose list changed."""
        now, changed = time.monotonic(), set()
        for key, items in list(self._leases.items()):
            for tool in [t for t, (expiry, _) in items.items() if expiry <= now]:
                del items[tool]
                changed.add(key)
            if not items:
                del self._leases[key]
        return changed

    def count(self, key: str, server: str, tool: str) -> int:
        n = self._calls.get((key, server, tool), 0) + 1
        self._calls[(key, server, tool)] = n
        return n

    def mark_hinted(self, key: str, server: str, tool: str) -> bool:
        """Record that the once-only expose hint was shown. Returns True only the first time."""
        k = (key, server, tool)
        if k in self._hinted:
            return False
        self._hinted.add(k)
        return True
