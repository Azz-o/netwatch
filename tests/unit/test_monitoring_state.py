from app.core.config import MonitoringConfig
from app.monitoring.models import DeviceStatus, ProbeResult
from app.monitoring.state import StateTracker

PI_MAC = "dc:a6:32:40:00:20"
PI_IP = "192.168.1.20"


def _make_probe(
    *,
    reachable: bool = True,
    avg_rtt_ms: float | None = 2.5,
    packet_loss_pct: float = 0.0,
    ip: str = PI_IP,
) -> ProbeResult:
    packets_sent = 3
    packets_received = 0 if not reachable else round(packets_sent * (1 - packet_loss_pct / 100))
    return ProbeResult(
        target_mac=PI_MAC,
        target_ip=ip,
        is_reachable=reachable,
        packets_sent=packets_sent,
        packets_received=packets_received,
        packet_loss_pct=100.0 if not reachable else packet_loss_pct,
        min_rtt_ms=avg_rtt_ms,
        avg_rtt_ms=avg_rtt_ms if reachable else None,
        max_rtt_ms=avg_rtt_ms,
    )


class TestStateTracker:
    def test_first_success_transitions_unknown_to_online(self) -> None:
        tracker = StateTracker(MonitoringConfig(offline_threshold=3))
        transition = tracker.record(_make_probe(reachable=True, avg_rtt_ms=1.8))

        assert transition is not None
        assert transition.previous_status == DeviceStatus.UNKNOWN
        assert transition.new_status == DeviceStatus.ONLINE

        state = tracker.get_state(PI_MAC)
        assert state is not None
        assert state.status == DeviceStatus.ONLINE
        assert state.availability_pct == 100.0
        assert state.last_rtt_ms == 1.8

    def test_single_dropped_check_does_not_trigger_offline(self) -> None:
        tracker = StateTracker(MonitoringConfig(offline_threshold=3))
        tracker.record(_make_probe(reachable=True))

        # Two consecutive misses stay ONLINE (hysteresis prevents flapping)
        assert tracker.record(_make_probe(reachable=False)) is None
        assert tracker.record(_make_probe(reachable=False)) is None

        state = tracker.get_state(PI_MAC)
        assert state is not None
        assert state.status == DeviceStatus.ONLINE
        assert state.consecutive_failures == 2

        # Next success resets failure counter with no transition
        assert tracker.record(_make_probe(reachable=True)) is None
        state = tracker.get_state(PI_MAC)
        assert state is not None
        assert state.consecutive_failures == 0
        assert state.availability_pct == 50.0

    def test_reaches_offline_at_threshold_and_recovers(self) -> None:
        tracker = StateTracker(MonitoringConfig(offline_threshold=3))
        tracker.record(_make_probe(reachable=True))

        assert tracker.record(_make_probe(reachable=False)) is None
        assert tracker.record(_make_probe(reachable=False)) is None

        offline_event = tracker.record(_make_probe(reachable=False))
        assert offline_event is not None
        assert offline_event.previous_status == DeviceStatus.ONLINE
        assert offline_event.new_status == DeviceStatus.OFFLINE
        assert "3 consecutive checks" in offline_event.reason

        # Additional failures while already offline do not emit duplicate events
        assert tracker.record(_make_probe(reachable=False)) is None

        recovery_event = tracker.record(_make_probe(reachable=True, avg_rtt_ms=3.1))
        assert recovery_event is not None
        assert recovery_event.previous_status == DeviceStatus.OFFLINE
        assert recovery_event.new_status == DeviceStatus.ONLINE
        assert "back online" in recovery_event.reason

    def test_detects_degraded_on_packet_loss_and_high_latency(self) -> None:
        config = MonitoringConfig(degraded_packet_loss_pct=20.0, degraded_latency_ms=150.0)
        tracker = StateTracker(config)
        tracker.record(_make_probe(reachable=True, avg_rtt_ms=5.0, packet_loss_pct=0.0))

        loss_event = tracker.record(
            _make_probe(reachable=True, avg_rtt_ms=5.0, packet_loss_pct=33.3)
        )
        assert loss_event is not None
        assert loss_event.new_status == DeviceStatus.DEGRADED
        assert "packet loss" in loss_event.reason.lower()

        # Recovers to online
        recover = tracker.record(_make_probe(reachable=True, avg_rtt_ms=4.0, packet_loss_pct=0.0))
        assert recover is not None
        assert recover.new_status == DeviceStatus.ONLINE

        # Degrades on high latency
        latency_event = tracker.record(
            _make_probe(reachable=True, avg_rtt_ms=220.0, packet_loss_pct=0.0)
        )
        assert latency_event is not None
        assert latency_event.new_status == DeviceStatus.DEGRADED
        assert "latency" in latency_event.reason.lower()

    def test_tracks_ip_update_for_same_mac(self) -> None:
        tracker = StateTracker()
        tracker.record(_make_probe(reachable=True, ip="192.168.1.20"))
        tracker.record(_make_probe(reachable=True, ip="192.168.1.99"))

        state = tracker.get_state(PI_MAC)
        assert state is not None
        assert state.ip_address == "192.168.1.99"
        assert len(tracker.all_states()) == 1

