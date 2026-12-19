from abc import ABC, abstractmethod

from app.monitoring.models import MonitorTarget, ProbeResult


class ProbeProvider(ABC):
    """Contract implemented by all availability probe backends (simulated, ICMP, etc.)."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Short identifier for this probe backend (e.g., 'simulated', 'icmp')."""

    @abstractmethod
    async def probe(self, target: MonitorTarget) -> ProbeResult:
        """Measure reachability and latency for a single target."""

