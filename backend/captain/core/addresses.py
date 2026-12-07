"""Alert when a Captain key is used from a network it has not been used from before.

Why: a key copied into a personal project usually shows up from a different network (a home
connection) than the one the person normally uses. Captain cannot see the project, but it can
see where the request came from.

How it decides:
- Each key remembers the networks it has been used from. A network is the first 24 bits of an
  IPv4 address (a.b.c.0/24) or the first 64 bits of an IPv6 address, so moving between
  addresses on the same office network never raises an alert.
- The first network a key is ever used from is learned silently (that is the baseline).
- Any later, different network raises one WARNING alert, once per key and network.

Privacy (ADR-005): the network is not stored in the clear. The store keeps a keyed hash (per
key, using the server pepper) with first-seen and last-seen times, and the worker deletes
networks not seen for the same period the daily client-IP keys are kept. The alert itself
carries the network so an administrator can act on it; its client_ip detail is hashed when
it is written to the evidence ledger like every other client address.

Watching never blocks or fails a request: any error is logged and the call continues.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from captain.core.alerts import Alert, Severity
from captain.core.identity.model import KeyRecord

log = logging.getLogger("captain.addresses")

ALERT_KIND = "key.new_address"
# A key/network pair already seen is not re-checked in the database for this long. It also
# sets how fresh "last seen" is, which is what pruning goes by.
RECHECK_AFTER_S = 3600.0
_CACHE_LIMIT = 10_000


def network_of(ip: str | None) -> str | None:
    """The network an address belongs to (/24 for IPv4, /64 for IPv6), or None if `ip` is
    missing or not an address (the header the address comes from is caller-controlled)."""
    if not ip:
        return None
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    bits = 24 if addr.version == 4 else 64
    return str(ipaddress.ip_network(f"{addr}/{bits}", strict=False))


class AddressStore(Protocol):
    def record(self, key_id: str, network_hash: str, now: datetime) -> tuple[bool, int]:
        """Mark the network as seen now. Returns (first time this key used it, how many
        networks this key now has). Must be atomic across server instances."""
        ...

    def prune_before(self, before: datetime) -> int:
        """Delete networks last seen before `before`; returns how many."""
        ...


class InMemoryAddressStore:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], tuple[datetime, datetime]] = {}
        self._lock = threading.Lock()

    def record(self, key_id: str, network_hash: str, now: datetime) -> tuple[bool, int]:
        with self._lock:
            k = (key_id, network_hash)
            first = k not in self._rows
            self._rows[k] = (now if first else self._rows[k][0], now)
            return first, sum(1 for kid, _ in self._rows if kid == key_id)

    def prune_before(self, before: datetime) -> int:
        with self._lock:
            old = [k for k, (_, seen) in self._rows.items() if seen < before]
            for k in old:
                del self._rows[k]
            return len(old)


class AddressWatch:
    def __init__(
        self,
        store: AddressStore,
        pepper: bytes,
        raise_alert: Callable[[Alert], object],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if len(pepper) < 32:
            raise ValueError("pepper must be at least 32 bytes")
        self._store = store
        self._pepper = pepper
        self._raise = raise_alert
        self._clock = clock
        self._seen: dict[tuple[str, str], float] = {}  # (key id, hash) -> monotonic time
        self._lock = threading.Lock()

    def _hash(self, key_id: str, network: str) -> str:
        msg = f"key-network|{key_id}|{network}".encode()
        return hmac.new(self._pepper, msg, hashlib.sha256).hexdigest()[:32]

    def observe(self, key: KeyRecord, client_ip: str | None) -> None:
        """Called after a key has authenticated. Never raises."""
        try:
            network = network_of(client_ip)
            if network is None:
                return
            h = self._hash(key.key_id, network)
            now_m = time.monotonic()
            with self._lock:
                last = self._seen.get((key.key_id, h))
                if last is not None and now_m - last < RECHECK_AFTER_S:
                    return
            is_new, known = self._store.record(key.key_id, h, self._clock())
            with self._lock:
                if len(self._seen) > _CACHE_LIMIT:
                    self._seen.clear()
                self._seen[(key.key_id, h)] = now_m
            if is_new and known > 1:  # the first network is the baseline, not news
                self._raise(
                    Alert(
                        ALERT_KIND,
                        Severity.WARNING,
                        f"Key {key.label or key.key_id} used from a new network",
                        {
                            "key_id": key.key_id,
                            "label": key.label,
                            "principal": key.principal_id,
                            "client_ip": network,
                            "networks_known": known,
                        },
                        register_id=key.register_id,
                    )
                )
        except Exception:  # watching must never change what the caller gets
            log.exception("address watch failed for key %s", key.key_id)

    def prune(self, keep_days: int) -> int:
        return self._store.prune_before(self._clock() - timedelta(days=keep_days))
