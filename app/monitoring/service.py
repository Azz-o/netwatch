import asyncio
import ipaddress
from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.core.config import MonitoringConfig
from app.monitoring.base import ProbeProvider
from app.monitoring.models import (
    DeviceMonitorState,
    DeviceStatus,
    MonitorTarget,
    ProbeResult,
    StatusTransition,
)
from app.monitoring.state import StateTracker


class MonitoringCycleResult(BaseModel):
    """Structured output of a single concurrent monitoring pass."""

    provider: str
    started_at: datetime
    completed_at: datetime
    results: list[ProbeResult] = Field(default_factory=list)
    transitions: list[StatusTransition] = Field(default_factory=list)
    states: list[DeviceMonitorState] = Field(default_factory=list)

    @property
    def checked_count(self) -> int:
        return len(self.results)

    @property
    def duration_ms(self) -> float:
        delta = (self.completed_at - self.started_at).total_seconds() * 1000.0
        return round(max(delta, 0.0), 2)

    @property
    def online_count(self) -> int:
        return sum(1 for state in self.states if state.status == DeviceStatus.ONLINE)

    @property
    def degraded_count(self) -> int:
        return sum(1 for state in self.states if state.status == DeviceStatus.DEGRADED)

    @property
    def offline_count(self) -> int:
        return sum(1 for state in self.states if state.status == DeviceStatus.OFFLINE)


class MonitoringService:
    """Executes bounded-concurrency availability probes and tracks state transitions."""

    def __init__(
        self,
        provider: ProbeProvider,
        config: MonitoringConfig | None = None,
        tracker: StateTracker | None = None,
    ) -> None:
        self._provider = provider
        self._config = config or MonitoringConfig()
        self._tracker = tracker or StateTracker(self._config)
        self._semaphore = asyncio.Semaphore(self._config.max_concurrency)

    @property
    def config(self) -> MonitoringConfig:
        return self._config

    @property
    def tracker(self) -> StateTracker:
        return self._tracker

    def update_config(self, config: MonitoringConfig) -> None:
        """Hot-reload monitoring thresholds on both the service and its StateTracker."""
        self._config = config
        self._tracker.update_config(config)

    async def _probe_with_limit(self, target: MonitorTarget) -> ProbeResult:
        async with self._semaphore:
            try:
                return await self._provider.probe(target)
            except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                return ProbeResult(
                    target_mac=target.mac_address,
                    target_ip=target.ip_address,
                    is_reachable=False,
                    packets_sent=self._config.ping_count,
                    packets_received=0,
                    packet_loss_pct=100.0,
                    error=str(exc),
                )

    async def check_targets(
        self,
        targets: Sequence[MonitorTarget],
    ) -> MonitoringCycleResult:
        started_at = datetime.now(UTC)

        # Deduplicate targets by MAC within a single cycle
        unique_targets = list({target.mac_address: target for target in targets}.values())

        probe_results = await asyncio.gather(
            *(self._probe_with_limit(target) for target in unique_targets)
        )

        transitions: list[StatusTransition] = []
        for probe_result in probe_results:
            transition = self._tracker.record(probe_result)
            if transition is not None:
                transitions.append(transition)

        sorted_results = sorted(
            probe_results,
            key=lambda item: ipaddress.IPv4Address(item.target_ip),
        )
        sorted_states = sorted(
            self._tracker.all_states(),
            key=lambda state: ipaddress.IPv4Address(state.ip_address),
        )
        completed_at = datetime.now(UTC)

        return MonitoringCycleResult(
            provider=self._provider.name,
            started_at=started_at,
            completed_at=completed_at,
            results=sorted_results,
            transitions=transitions,
            states=sorted_states,
        )

