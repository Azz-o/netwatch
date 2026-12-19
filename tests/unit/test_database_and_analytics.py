from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from app.analytics.service import AnalyticsService
from app.core.config import MonitoringConfig
from app.database.repository import NetWatchRepository
from app.database.session import create_db_engine, create_session_factory, init_db
from app.discovery.models import DiscoveredDevice, ScanResult
from app.events.manager import EventManager, EventType
from app.monitoring.models import MonitorTarget
from app.monitoring.service import MonitoringService
from app.monitoring.simulated import SimulatedOutcome, SimulatedProbeProvider

PI_MAC = "dc:a6:32:40:00:20"
ROUTER_MAC = "50:c7:bf:10:00:01"


def _make_scan(devices: list[DiscoveredDevice]) -> ScanResult:
    now = datetime.now(UTC)
    return ScanResult(
        subnet="192.168.1.0/24",
        provider="simulated",
        started_at=now,
        completed_at=now,
        devices=devices,
    )


class TestRepositoryAndEvents:
    def test_upsert_detects_new_devices_and_ip_changes(self, tmp_path: Path) -> None:
        engine = create_db_engine(f"sqlite:///{tmp_path / 'netwatch.db'}")
        init_db(engine)
        session_factory = create_session_factory(engine)

        with session_factory() as session:
            repo = NetWatchRepository(session)
            scan1 = _make_scan(
                [
                    DiscoveredDevice(
                        mac_address=ROUTER_MAC,
                        ip_address="192.168.1.1",
                        vendor="TP-Link Technologies",
                        source="simulated",
                    ),
                    DiscoveredDevice(
                        mac_address=PI_MAC,
                        ip_address="192.168.1.20",
                        vendor="Raspberry Pi Trading Ltd",
                        source="simulated",
                    ),
                ]
            )
            new_count, updated_count = repo.upsert_scan_result(scan1)
            assert (new_count, updated_count) == (2, 0)

            # DHCP reassigns Pi to 192.168.1.45 under the same MAC
            scan2 = _make_scan(
                [
                    DiscoveredDevice(
                        mac_address=PI_MAC,
                        ip_address="192.168.1.45",
                        hostname="pi-noc.lan",
                        vendor="Raspberry Pi Trading Ltd",
                        source="simulated",
                    )
                ]
            )
            new_count2, updated_count2 = repo.upsert_scan_result(scan2)
            assert (new_count2, updated_count2) == (0, 1)

            pi = repo.get_device(PI_MAC)
            assert pi is not None
            assert pi.ip_address == "192.168.1.45"
            assert pi.hostname == "pi-noc.lan"

            events = EventManager.list_events(session)
            event_types = [e.event_type for e in events]
            assert EventType.DEVICE_IP_CHANGED.value in event_types
            assert event_types.count(EventType.DEVICE_DISCOVERED.value) == 2

        engine.dispose()

    async def test_monitoring_persistence_and_analytics_ranking(self, tmp_path: Path) -> None:
        engine = create_db_engine(f"sqlite:///{tmp_path / 'analytics.db'}")
        init_db(engine)
        session_factory = create_session_factory(engine)

        targets = [
            MonitorTarget(mac_address=ROUTER_MAC, ip_address="192.168.1.1"),
            MonitorTarget(mac_address=PI_MAC, ip_address="192.168.1.20"),
        ]
        provider = SimulatedProbeProvider(
            scripts={
                ROUTER_MAC: [SimulatedOutcome(is_reachable=True, avg_rtt_ms=1.5)],
                PI_MAC: [
                    SimulatedOutcome(is_reachable=True, avg_rtt_ms=2.5),
                    SimulatedOutcome(is_reachable=False),
                    SimulatedOutcome(is_reachable=False),
                    SimulatedOutcome(is_reachable=False),
                ],
            }
        )
        monitor = MonitoringService(
            provider=provider,
            config=MonitoringConfig(offline_threshold=3),
        )

        with session_factory() as session:
            repo = NetWatchRepository(session)
            for _ in range(4):
                cycle = await monitor.check_targets(targets)
                repo.record_monitoring_cycle(cycle)

            analytics = AnalyticsService(session)
            overview = analytics.get_overview()
            assert overview.total_devices == 2
            assert overview.online_devices == 1
            assert overview.offline_devices == 1
            assert overview.overall_availability_pct == 62.5

            reports = analytics.get_availability_reports(sort_worst_first=True)
            # Raspberry Pi (25% availability) must rank before Router (100%)
            assert reports[0].mac_address == PI_MAC
            assert reports[0].availability_pct == 25.0
            assert reports[1].mac_address == ROUTER_MAC
            assert reports[1].availability_pct == 100.0

            trend = analytics.get_latency_trend(PI_MAC)
            assert len(trend) == 4
            assert trend[0].is_reachable is True
            assert trend[-1].is_reachable is False

            offline_events = EventManager.list_events(
                session,
                event_type=EventType.DEVICE_OFFLINE.value,
            )
            assert len(offline_events) == 1
            assert offline_events[0].device_mac == PI_MAC

        engine.dispose()

    def test_sqlite_wal_handles_concurrent_reads_and_writes(self, tmp_path: Path) -> None:
        db_file = tmp_path / "concurrent_wal.db"
        engine = create_db_engine(f"sqlite:///{db_file}")
        init_db(engine)
        session_factory = create_session_factory(engine)

        with engine.connect() as conn:
            journal_mode = conn.execute(text("PRAGMA journal_mode;")).scalar_one()
        assert str(journal_mode).lower() == "wal"

        def writer_worker(worker_id: int) -> None:
            for idx in range(15):
                with session_factory() as session:
                    repo = NetWatchRepository(session)
                    mac = f"dc:a6:32:{worker_id:02x}:00:{idx:02x}"
                    ip = f"192.168.{worker_id + 1}.{idx + 1}"
                    repo.upsert_scan_result(
                        _make_scan(
                            [
                                DiscoveredDevice(
                                    mac_address=mac,
                                    ip_address=ip,
                                    source="simulated",
                                )
                            ]
                        )
                    )

        def reader_worker() -> int:
            total_seen = 0
            for _ in range(25):
                with session_factory() as session:
                    overview = AnalyticsService(session).get_overview()
                    total_seen += overview.total_devices
            return total_seen

        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [
                pool.submit(writer_worker, 0),
                pool.submit(writer_worker, 1),
                pool.submit(reader_worker),
                pool.submit(reader_worker),
                pool.submit(reader_worker),
            ]
            for future in futures:
                future.result()

        with session_factory() as session:
            repo = NetWatchRepository(session)
            assert len(repo.list_devices()) == 30

        engine.dispose()

