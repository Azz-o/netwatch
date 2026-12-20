import sqlite3
from pathlib import Path
from types import SimpleNamespace

from app.analytics.service import AnalyticsService
from app.database.repository import NetWatchRepository
from app.database.session import create_db_engine, create_session_factory, init_db
from app.monitoring.icmp import IcmpProbeProvider
from app.monitoring.models import MonitorTarget, ProbeMethod
from app.monitoring.service import MonitoringService
from app.monitoring.simulated import SimulatedOutcome, SimulatedProbeProvider


class TestProbeMethodSemantics:
    async def test_icmp_and_arp_fallback_tag_distinct_probe_methods(self) -> None:
        target = MonitorTarget(mac_address="f4:4e:b4:2c:47:69", ip_address="192.168.1.176")

        async def alive_ping(*_args: object) -> SimpleNamespace:
            return SimpleNamespace(
                is_alive=True,
                packets_sent=3,
                packets_received=3,
                packet_loss=0.0,
                min_rtt=1.1,
                avg_rtt=1.5,
                max_rtt=2.0,
            )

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

        async def arp_reply(*_args: object) -> float | None:
            return 42.5

        icmp_provider = IcmpProbeProvider(arp_fallback=True, ping_runner=alive_ping)
        icmp_res = await icmp_provider.probe(target)
        assert icmp_res.probe_method == ProbeMethod.ICMP

        arp_provider = IcmpProbeProvider(
            arp_fallback=True,
            ping_runner=blocked_ping,
            arp_probe_runner=arp_reply,
        )
        arp_res = await arp_provider.probe(target)
        assert arp_res.is_reachable is True
        assert arp_res.probe_method == ProbeMethod.ARP
        assert arp_res.avg_rtt_ms == 42.5

    async def test_persists_and_returns_probe_method_in_analytics_and_checks(
        self,
        tmp_path: Path,
    ) -> None:
        engine = create_db_engine(f"sqlite:///{tmp_path / 'probe_method.db'}")
        init_db(engine)
        session_factory = create_session_factory(engine)

        target = MonitorTarget(mac_address="f4:4e:b4:2c:47:69", ip_address="192.168.1.176")
        provider = SimulatedProbeProvider(
            scripts={
                target.mac_address: [
                    SimulatedOutcome(avg_rtt_ms=1.8, probe_method=ProbeMethod.ICMP),
                    SimulatedOutcome(avg_rtt_ms=185.0, probe_method=ProbeMethod.ARP),
                ]
            }
        )
        service = MonitoringService(provider=provider)

        with session_factory() as session:
            repo = NetWatchRepository(session)
            repo.record_monitoring_cycle(await service.check_targets([target]))
            repo.record_monitoring_cycle(await service.check_targets([target]))

            device = repo.get_device(target.mac_address)
            assert device is not None
            assert device.last_probe_method == "arp"

            trend = AnalyticsService(session).get_latency_trend(target.mac_address)
            assert [p.probe_method for p in trend] == ["icmp", "arp"]

            reports = AnalyticsService(session).get_availability_reports()
            assert reports[0].last_probe_method == "arp"

        engine.dispose()

    def test_init_db_migrates_legacy_v1_sqlite_schema_without_data_loss(
        self,
        tmp_path: Path,
    ) -> None:
        db_file = tmp_path / "legacy_v1.db"
        raw = sqlite3.connect(db_file)
        raw.executescript(
            """
            CREATE TABLE devices (
                mac_address VARCHAR(17) PRIMARY KEY,
                ip_address VARCHAR(45) NOT NULL,
                hostname VARCHAR(255),
                custom_name VARCHAR(120),
                vendor VARCHAR(255),
                is_randomized_mac BOOLEAN NOT NULL DEFAULT 0,
                status VARCHAR(16) NOT NULL DEFAULT 'online',
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                last_rtt_ms FLOAT,
                source VARCHAR(32) NOT NULL DEFAULT 'arp',
                first_seen_at DATETIME,
                last_seen_at DATETIME,
                last_checked_at DATETIME
            );
            CREATE TABLE check_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_mac VARCHAR(17) NOT NULL,
                ip_address VARCHAR(45) NOT NULL,
                is_reachable BOOLEAN NOT NULL,
                packets_sent INTEGER NOT NULL,
                packets_received INTEGER NOT NULL,
                packet_loss_pct FLOAT NOT NULL,
                min_rtt_ms FLOAT,
                avg_rtt_ms FLOAT,
                max_rtt_ms FLOAT,
                error TEXT,
                checked_at DATETIME
            );
            INSERT INTO devices (mac_address, ip_address, custom_name, status, last_rtt_ms)
            VALUES ('d8:3a:dd:f2:65:8f', '192.168.1.135', 'Pi-NOC', 'online', 1.9);
            INSERT INTO check_results (
                device_mac, ip_address, is_reachable, packets_sent,
                packets_received, packet_loss_pct, avg_rtt_ms, checked_at
            )
            VALUES (
                'd8:3a:dd:f2:65:8f', '192.168.1.135', 1, 3, 3, 0.0, 1.9,
                '2026-12-20 11:00:00+00:00'
            );
            """
        )
        raw.commit()
        raw.close()

        engine = create_db_engine(f"sqlite:///{db_file}")
        init_db(engine)
        session_factory = create_session_factory(engine)

        with session_factory() as session:
            device = NetWatchRepository(session).get_device("d8:3a:dd:f2:65:8f")
            assert device is not None
            assert device.custom_name == "Pi-NOC"
            assert device.last_probe_method is None

            trend = AnalyticsService(session).get_latency_trend("d8:3a:dd:f2:65:8f")
            assert len(trend) == 1
            assert trend[0].probe_method == "icmp"
            assert trend[0].avg_rtt_ms == 1.9

        engine.dispose()

