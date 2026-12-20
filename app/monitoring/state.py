from app.core.config import MonitoringConfig
from app.discovery.models import normalize_mac
from app.monitoring.models import (
    DeviceMonitorState,
    DeviceStatus,
    ProbeMethod,
    ProbeResult,
    StatusTransition,
)


class StateTracker:
    """Tracks per-device availability states with hysteresis to prevent flapping."""

    def __init__(self, config: MonitoringConfig | None = None) -> None:
        self._config = config or MonitoringConfig()
        self._states: dict[str, DeviceMonitorState] = {}

    @property
    def config(self) -> MonitoringConfig:
        return self._config

    def update_config(self, config: MonitoringConfig) -> None:
        """Hot-reload monitoring thresholds without resetting tracked device history."""
        self._config = config

    def get_state(self, mac_address: str) -> DeviceMonitorState | None:
        state = self._states.get(normalize_mac(mac_address))
        return state.model_copy() if state is not None else None

    def all_states(self) -> list[DeviceMonitorState]:
        return [state.model_copy() for state in self._states.values()]

    def _classify_reachable(self, probe: ProbeResult) -> tuple[DeviceStatus, str]:
        if probe.packet_loss_pct >= self._config.degraded_packet_loss_pct:
            return (
                DeviceStatus.DEGRADED,
                f"High packet loss ({probe.packet_loss_pct:.1f}%)",
            )
        if (
            probe.avg_rtt_ms is not None
            and probe.avg_rtt_ms >= self._config.degraded_latency_ms
        ):
            metric = (
                "ARP response time"
                if probe.probe_method == ProbeMethod.ARP
                else "latency"
            )
            return (
                DeviceStatus.DEGRADED,
                f"High {metric} ({probe.avg_rtt_ms:.1f} ms)",
            )
        if probe.probe_method == ProbeMethod.ARP:
            return (DeviceStatus.ONLINE, "Device responded via Layer-2 ARP fallback")
        return (DeviceStatus.ONLINE, "Device responded normally")

    def record(self, probe: ProbeResult) -> StatusTransition | None:
        """Ingest a ProbeResult and return a StatusTransition if the device changed state."""
        state = self._states.get(probe.target_mac)
        if state is None:
            state = DeviceMonitorState(
                mac_address=probe.target_mac,
                ip_address=probe.target_ip,
            )
            self._states[probe.target_mac] = state

        previous_status = state.status
        state.ip_address = probe.target_ip
        state.last_checked_at = probe.checked_at
        state.last_probe_method = probe.probe_method
        state.total_checks += 1

        if probe.is_reachable:
            state.successful_checks += 1
            state.consecutive_failures = 0
            state.consecutive_successes += 1
            state.last_seen_at = probe.checked_at
            state.last_rtt_ms = probe.avg_rtt_ms
            new_status, reason = self._classify_reachable(probe)
            if previous_status == DeviceStatus.OFFLINE and new_status == DeviceStatus.ONLINE:
                reason = (
                    "Device came back online (Layer-2 ARP fallback)"
                    if probe.probe_method == ProbeMethod.ARP
                    else "Device came back online"
                )
        else:
            state.consecutive_failures += 1
            state.consecutive_successes = 0
            state.last_rtt_ms = None
            if state.consecutive_failures >= self._config.offline_threshold:
                new_status = DeviceStatus.OFFLINE
                reason = f"Unreachable for {state.consecutive_failures} consecutive checks"
            else:
                new_status = previous_status
                reason = ""

        if new_status != previous_status:
            state.status = new_status
            return StatusTransition(
                mac_address=state.mac_address,
                ip_address=state.ip_address,
                previous_status=previous_status,
                new_status=new_status,
                occurred_at=probe.checked_at,
                reason=reason,
            )

        return None

