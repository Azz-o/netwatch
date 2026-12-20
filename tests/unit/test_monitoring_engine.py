import asyncio
import time
from types import SimpleNamespace

import pytest
from icmplib import ICMPLibError, SocketPermissionError

from app.core.config import MonitoringConfig
from app.monitoring.icmp import IcmpProbePermissionError, IcmpProbeProvider
from app.monitoring.models import DeviceStatus, MonitorTarget
from app.monitoring.scheduler import MonitoringScheduler
from app.monitoring.service import MonitoringCycleResult, MonitoringService
from app.monitoring.simulated import SimulatedOutcome, SimulatedProbeProvider


def _make_targets(count: int) -> list[MonitorTarget]:
    return [
        MonitorTarget(
            mac_address=f"dc:a6:32:00:00:{i:02x}",
            ip_address=f"192.168.1.{i + 1}",
        )
        for i in range(count)
    ]


class TestIcmpProbeProvider:
    async def test_parses_reachable_host_response(self) -> None:
        async def fake_ping(
            ip: str, count: int, timeout: float, privileged: bool
        ) -> SimpleNamespace:
            assert ip == "192.168.1.20"
            assert count == 3
            assert timeout == 1.0
            assert privileged is True
            return SimpleNamespace(
                is_alive=True,
                packets_sent=3,
                packets_received=2,
                packet_loss=1 / 3,
                min_rtt=1.4,
                avg_rtt=2.55,
                max_rtt=3.9,
            )

        provider = IcmpProbeProvider(ping_count=3, timeout_seconds=1.0, ping_runner=fake_ping)
        assert provider.name == "icmp"

        target = MonitorTarget(mac_address="dc:a6:32:40:00:20", ip_address="192.168.1.20")
        result = await provider.probe(target)

        assert result.is_reachable is True
        assert result.packets_sent == 3
        assert result.packets_received == 2
        assert result.packet_loss_pct == 33.33
        assert result.min_rtt_ms == 1.4
        assert result.avg_rtt_ms == 2.55
        assert result.max_rtt_ms == 3.9

    async def test_parses_unreachable_host_with_null_rtts(self) -> None:
        async def fake_ping(*_args: object) -> SimpleNamespace:
            return SimpleNamespace(
                is_alive=False,
                packets_sent=3,
                packets_received=0,
                packet_loss=1.0,
                min_rtt=0.0,
                avg_rtt=0.0,
                max_rtt=0.0,
            )

        provider = IcmpProbeProvider(ping_runner=fake_ping)
        target = MonitorTarget(mac_address="dc:a6:32:40:00:20", ip_address="192.168.1.20")
        result = await provider.probe(target)

        assert result.is_reachable is False
        assert result.packet_loss_pct == 100.0
        assert result.avg_rtt_ms is None

    async def test_arp_fallback_recovers_firewalled_lan_host(self) -> None:
        arp_called_with: list[tuple[str, float, str | None]] = []

        async def blocked_ping(*_args: object) -> SimpleNamespace:
            return SimpleNamespace(
                is_alive=False,
                packets_sent=3,
                packets_received=0,
                packet_loss=1.0,
                min_rtt=0.0,
                avg_rtt=0.0,
                max_rtt=0.0,
            )

        async def fake_arp_probe(
            ip: str, timeout: float, iface: str | None
        ) -> float | None:
            arp_called_with.append((ip, timeout, iface))
            return 3.45

        provider = IcmpProbeProvider(
            timeout_seconds=1.0,
            arp_fallback=True,
            interface="eth0",
            ping_runner=blocked_ping,
            arp_probe_runner=fake_arp_probe,
        )
        assert provider.name == "icmp+arp"

        target = MonitorTarget(mac_address="f4:4e:b4:2c:47:69", ip_address="192.168.1.176")
        result = await provider.probe(target)

        assert arp_called_with == [("192.168.1.176", 1.0, "eth0")]
        assert result.is_reachable is True
        assert result.packet_loss_pct == 0.0
        assert result.avg_rtt_ms == 3.45

    async def test_arp_fallback_skipped_when_icmp_succeeds_and_fails_when_offline(self) -> None:
        arp_calls = 0

        async def alive_ping(*_args: object) -> SimpleNamespace:
            return SimpleNamespace(
                is_alive=True,
                packets_sent=3,
                packets_received=3,
                packet_loss=0.0,
                min_rtt=1.2,
                avg_rtt=1.5,
                max_rtt=1.9,
            )

        async def dead_ping(*_args: object) -> SimpleNamespace:
            return SimpleNamespace(
                is_alive=False,
                packets_sent=3,
                packets_received=0,
                packet_loss=1.0,
                min_rtt=0.0,
                avg_rtt=0.0,
                max_rtt=0.0,
            )

        async def no_reply_arp(*_args: object) -> float | None:
            nonlocal arp_calls
            arp_calls += 1
            return None

        target = MonitorTarget(mac_address="f4:4e:b4:2c:47:69", ip_address="192.168.1.176")

        alive_provider = IcmpProbeProvider(
            arp_fallback=True,
            ping_runner=alive_ping,
            arp_probe_runner=no_reply_arp,
        )
        ok_result = await alive_provider.probe(target)
        assert ok_result.is_reachable is True
        assert arp_calls == 0

        offline_provider = IcmpProbeProvider(
            arp_fallback=True,
            ping_runner=dead_ping,
            arp_probe_runner=no_reply_arp,
        )
        offline_result = await offline_provider.probe(target)
        assert offline_result.is_reachable is False
        assert offline_result.avg_rtt_ms is None
        assert arp_calls == 1

    async def test_raises_permission_error_on_socket_denial(self) -> None:
        async def denied_ping(*_args: object) -> SimpleNamespace:
            raise SocketPermissionError(privileged=True)

        provider = IcmpProbeProvider(ping_runner=denied_ping)
        target = MonitorTarget(mac_address="dc:a6:32:40:00:20", ip_address="192.168.1.20")

        with pytest.raises(IcmpProbePermissionError, match="CAP_NET_RAW"):
            await provider.probe(target)

    async def test_returns_unreachable_result_on_icmplib_error(self) -> None:
        async def failing_ping(*_args: object) -> SimpleNamespace:
            raise ICMPLibError("Network is unreachable")

        provider = IcmpProbeProvider(ping_runner=failing_ping)
        target = MonitorTarget(mac_address="dc:a6:32:40:00:20", ip_address="192.168.1.20")
        result = await provider.probe(target)

        assert result.is_reachable is False
        assert result.error == "Network is unreachable"


class TestMonitoringServiceConcurrency:
    async def test_probes_sixty_targets_concurrently_without_blocking(self) -> None:
        targets = _make_targets(60)
        provider = SimulatedProbeProvider(probe_delay_seconds=0.04)
        config = MonitoringConfig(max_concurrency=60)
        service = MonitoringService(provider=provider, config=config)

        started = time.perf_counter()
        cycle = await service.check_targets(targets)
        elapsed = time.perf_counter() - started

        assert cycle.checked_count == 60
        assert cycle.online_count == 60
        assert cycle.offline_count == 0
        assert len(cycle.transitions) == 60
        assert elapsed < 0.5

    async def test_full_lifecycle_transitions_and_hysteresis(self) -> None:
        pi = MonitorTarget(mac_address="dc:a6:32:40:00:20", ip_address="192.168.1.20")
        esp = MonitorTarget(mac_address="24:0a:c4:50:00:31", ip_address="192.168.1.31")

        provider = SimulatedProbeProvider(
            scripts={
                pi.mac_address: [
                    SimulatedOutcome(is_reachable=True, avg_rtt_ms=2.0),
                    SimulatedOutcome(is_reachable=True, avg_rtt_ms=210.0),
                    SimulatedOutcome(is_reachable=False),
                    SimulatedOutcome(is_reachable=False),
                    SimulatedOutcome(is_reachable=False),
                    SimulatedOutcome(is_reachable=True, avg_rtt_ms=2.2),
                ],
                esp.mac_address: [
                    SimulatedOutcome(is_reachable=True, avg_rtt_ms=7.0),
                    SimulatedOutcome(is_reachable=False),
                    SimulatedOutcome(is_reachable=True, avg_rtt_ms=7.5),
                ],
            }
        )
        service = MonitoringService(
            provider=provider,
            config=MonitoringConfig(offline_threshold=3, degraded_latency_ms=150.0),
        )

        pi_transitions: list[DeviceStatus] = []
        esp_transitions: list[DeviceStatus] = []

        for _ in range(6):
            cycle = await service.check_targets([pi, esp])
            for event in cycle.transitions:
                if event.mac_address == pi.mac_address:
                    pi_transitions.append(event.new_status)
                if event.mac_address == esp.mac_address:
                    esp_transitions.append(event.new_status)

        assert pi_transitions == [
            DeviceStatus.ONLINE,
            DeviceStatus.DEGRADED,
            DeviceStatus.OFFLINE,
            DeviceStatus.ONLINE,
        ]
        assert esp_transitions == [DeviceStatus.ONLINE]


class TestMonitoringScheduler:
    async def test_runs_intervals_and_shuts_down_without_orphaned_tasks(self) -> None:
        targets = _make_targets(5)
        provider = SimulatedProbeProvider()
        service = MonitoringService(provider=provider)

        captured_cycles: list[MonitoringCycleResult] = []
        three_cycles_done = asyncio.Event()

        def on_cycle(result: MonitoringCycleResult) -> None:
            captured_cycles.append(result)
            if len(captured_cycles) >= 3:
                three_cycles_done.set()

        baseline_tasks = {task for task in asyncio.all_tasks() if not task.done()}
        scheduler = MonitoringScheduler(
            service=service,
            target_supplier=lambda: targets,
            interval_seconds=0.03,
            on_cycle=on_cycle,
        )

        await scheduler.start()
        assert scheduler.is_running is True

        await asyncio.wait_for(three_cycles_done.wait(), timeout=2.0)
        await scheduler.stop()

        assert scheduler.is_running is False
        assert scheduler.cycles_completed >= 3
        assert scheduler.last_result is not None
        assert scheduler.last_error is None

        remaining_tasks = {task for task in asyncio.all_tasks() if not task.done()}
        assert remaining_tasks == baseline_tasks

    async def test_context_manager_and_error_isolation(self) -> None:
        calls = 0

        def flaky_supplier() -> list[MonitorTarget]:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("Transient inventory error")
            return _make_targets(2)

        recovered = asyncio.Event()

        def on_cycle(_result: MonitoringCycleResult) -> None:
            recovered.set()

        service = MonitoringService(provider=SimulatedProbeProvider())
        scheduler = MonitoringScheduler(
            service=service,
            target_supplier=flaky_supplier,
            interval_seconds=0.02,
            on_cycle=on_cycle,
        )

        async with scheduler:
            await asyncio.wait_for(recovered.wait(), timeout=2.0)

        assert scheduler.is_running is False
        assert scheduler.cycles_completed >= 1
        assert scheduler.last_error is None

