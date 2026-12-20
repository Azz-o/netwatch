import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.discovery.models import normalize_mac
from app.monitoring.base import ProbeProvider
from app.monitoring.models import MonitorTarget, ProbeMethod, ProbeResult


@dataclass(frozen=True)
class SimulatedOutcome:
    """Scripted probe response for a simulated device."""

    is_reachable: bool = True
    avg_rtt_ms: float | None = 2.0
    packet_loss_pct: float = 0.0
    packets_sent: int = 3
    probe_method: ProbeMethod = ProbeMethod.SIMULATED
    error: str | None = None


class SimulatedProbeProvider(ProbeProvider):
    """Deterministic probe provider supporting scripted failure/recovery sequences."""

    def __init__(
        self,
        *,
        scripts: Mapping[str, Sequence[SimulatedOutcome]] | None = None,
        default_outcome: SimulatedOutcome | None = None,
        probe_delay_seconds: float = 0.0,
    ) -> None:
        self._scripts: dict[str, list[SimulatedOutcome]] = {
            normalize_mac(mac): list(outcomes)
            for mac, outcomes in (scripts or {}).items()
            if outcomes
        }
        self._cursors: dict[str, int] = {}
        self._default = default_outcome or SimulatedOutcome()
        self._probe_delay_seconds = probe_delay_seconds

    @property
    def name(self) -> str:
        return "simulated"

    def _next_outcome(self, mac_address: str) -> SimulatedOutcome:
        sequence = self._scripts.get(mac_address)
        if not sequence:
            return self._default
        index = self._cursors.get(mac_address, 0)
        outcome = sequence[min(index, len(sequence) - 1)]
        self._cursors[mac_address] = index + 1
        return outcome

    async def probe(self, target: MonitorTarget) -> ProbeResult:
        if self._probe_delay_seconds > 0:
            await asyncio.sleep(self._probe_delay_seconds)

        outcome = self._next_outcome(target.mac_address)
        packets_sent = outcome.packets_sent

        if not outcome.is_reachable:
            return ProbeResult(
                target_mac=target.mac_address,
                target_ip=target.ip_address,
                is_reachable=False,
                probe_method=outcome.probe_method,
                packets_sent=packets_sent,
                packets_received=0,
                packet_loss_pct=100.0,
                min_rtt_ms=None,
                avg_rtt_ms=None,
                max_rtt_ms=None,
                error=outcome.error,
            )

        packets_received = max(
            1,
            round(packets_sent * (1.0 - outcome.packet_loss_pct / 100.0)),
        )
        rtt = outcome.avg_rtt_ms if outcome.avg_rtt_ms is not None else 1.0
        return ProbeResult(
            target_mac=target.mac_address,
            target_ip=target.ip_address,
            is_reachable=True,
            probe_method=outcome.probe_method,
            packets_sent=packets_sent,
            packets_received=min(packets_received, packets_sent),
            packet_loss_pct=outcome.packet_loss_pct,
            min_rtt_ms=round(max(rtt * 0.85, 0.01), 2),
            avg_rtt_ms=round(rtt, 2),
            max_rtt_ms=round(rtt * 1.15, 2),
            error=outcome.error,
        )

