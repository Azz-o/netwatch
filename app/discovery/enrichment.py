import asyncio
import json
import socket
from collections.abc import Awaitable, Callable
from pathlib import Path

from app.discovery.models import is_locally_administered_mac, normalize_mac

DEFAULT_OUI_PATH = Path(__file__).resolve().parent / "data" / "oui.json"

HostnameResolver = Callable[[str], Awaitable[str | None]]


class OuiLookup:
    """Offline IEEE OUI prefix resolver backed by a local JSON table."""

    def __init__(self, mapping: dict[str, str]) -> None:
        self._mapping = {k.strip().lower(): v for k, v in mapping.items()}

    @classmethod
    def from_file(cls, path: Path = DEFAULT_OUI_PATH) -> "OuiLookup":
        raw: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))
        return cls(raw)

    def lookup(self, mac_address: str) -> str | None:
        normalized = normalize_mac(mac_address)
        if is_locally_administered_mac(normalized):
            return None
        prefix = normalized[:8]
        return self._mapping.get(prefix)


async def reverse_dns_lookup(ip_address: str, timeout_seconds: float = 0.5) -> str | None:
    """Perform a timeout-bounded reverse DNS lookup without blocking the event loop."""

    def _blocking_lookup() -> str | None:
        try:
            hostname, _, _ = socket.gethostbyaddr(ip_address)
            return hostname
        except (socket.herror, socket.gaierror, OSError):
            return None

    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_blocking_lookup),
            timeout=timeout_seconds,
        )
    except TimeoutError:
        return None


class DeviceEnricher:
    """Enriches raw Layer-2 hosts with OUI manufacturer and reverse-DNS hostname."""

    def __init__(
        self,
        oui_lookup: OuiLookup | None = None,
        rdns_timeout_seconds: float = 0.5,
        hostname_resolver: HostnameResolver | None = None,
    ) -> None:
        self._oui = oui_lookup or OuiLookup.from_file()
        self._rdns_timeout = rdns_timeout_seconds
        self._hostname_resolver = hostname_resolver

    def resolve_vendor(self, mac_address: str) -> str | None:
        return self._oui.lookup(mac_address)

    async def resolve_hostname(self, ip_address: str) -> str | None:
        if self._hostname_resolver is not None:
            return await self._hostname_resolver(ip_address)
        return await reverse_dns_lookup(ip_address, timeout_seconds=self._rdns_timeout)

