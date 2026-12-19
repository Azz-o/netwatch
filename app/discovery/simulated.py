import ipaddress
import json
from pathlib import Path

from app.discovery.base import DiscoveryProvider
from app.discovery.models import RawDiscoveredHost


class SimulatedDiscoveryProvider(DiscoveryProvider):
    """Fixture-backed discovery provider for offline development and deterministic tests."""

    def __init__(self, hosts: list[RawDiscoveredHost]) -> None:
        self._hosts = list(hosts)

    @classmethod
    def from_json_file(cls, path: Path | str) -> "SimulatedDiscoveryProvider":
        raw_items = json.loads(Path(path).read_text(encoding="utf-8"))
        hosts = [RawDiscoveredHost.model_validate(item) for item in raw_items]
        return cls(hosts)

    @property
    def name(self) -> str:
        return "simulated"

    async def scan(self, network: ipaddress.IPv4Network) -> list[RawDiscoveredHost]:
        return [
            host
            for host in self._hosts
            if ipaddress.IPv4Address(host.ip_address) in network
        ]

