import ipaddress
from abc import ABC, abstractmethod

from app.discovery.models import RawDiscoveredHost


class DiscoveryProvider(ABC):
    """Contract implemented by all network discovery backends (simulated, ARP, etc.)."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Short identifier for this provider (e.g., 'simulated', 'arp')."""

    @abstractmethod
    async def scan(self, network: ipaddress.IPv4Network) -> list[RawDiscoveredHost]:
        """Discover active hosts within the validated IPv4 subnet."""
