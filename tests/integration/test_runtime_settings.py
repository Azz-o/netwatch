import asyncio
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import AppConfig, DiscoveryConfig, MonitoringConfig
from app.discovery.models import ScanResult
from app.discovery.scheduler import DiscoveryScheduler
from app.discovery.service import DiscoveryService
from app.discovery.simulated import SimulatedDiscoveryProvider
from app.main import create_app
from app.monitoring.models import DeviceStatus, MonitorTarget, ProbeResult
from app.monitoring.scheduler import MonitoringScheduler
from app.monitoring.service import MonitoringCycleResult, MonitoringService
from app.monitoring.simulated import SimulatedProbeProvider


def _make_config(
    db_path: Path,
    *,
    enable_scheduler: bool = False,
    subnet: str = "192.168.1.0/24",
    discovery_interval: float = 300.0,
    monitoring_interval: float = 30.0,
) -> AppConfig:
    return AppConfig(
        database_url=f"sqlite:///{db_path}",
        discovery_mode="simulated",
        monitoring_mode="simulated",
        simulated_fixture_path="tests/fixtures/simulated_lan.json",
        enable_scheduler=enable_scheduler,
        discovery=DiscoveryConfig(
            default_subnet=subnet,
            interval_seconds=discovery_interval,
        ),
        monitoring=MonitoringConfig(interval_seconds=monitoring_interval),
    )


class TestRuntimeSettingsWiring:
    def test_put_settings_hot_reloads_live_thresholds_and_intervals(
        self,
        tmp_path: Path,
    ) -> None:
        app = create_app(_make_config(tmp_path / "hot_reload.db", enable_scheduler=False))
        with TestClient(app) as client:
            resp = client.put(
                "/api/settings",
                json={
                    "discovery_interval_seconds": 90,
                    "monitoring_interval_seconds": 12,
                    "offline_threshold": 1,
                    "degraded_latency_ms": 50.0,
                    "degraded_packet_loss_pct": 10.0,
                },
            )
            assert resp.status_code == 200

            health = client.get("/api/health").json()
            assert health["status"] == "ok"
            assert health["discovery_interval_seconds"] == 90.0
            assert health["monitoring_interval_seconds"] == 12.0

            tracker = app.state.runtime.monitoring_service.tracker
            assert tracker.config.offline_threshold == 1
            assert tracker.config.degraded_latency_ms == 50.0
            assert tracker.config.degraded_packet_loss_pct == 10.0

            # Single 60ms probe must immediately classify DEGRADED under new 50ms threshold
            degraded = tracker.record(
                ProbeResult(
                    target_mac="dc:a6:32:40:00:20",
                    target_ip="192.168.1.20",
                    is_reachable=True,
                    packets_sent=3,
                    packets_received=3,
                    packet_loss_pct=0.0,
                    avg_rtt_ms=60.0,
                )
            )
            assert degraded is not None
            assert degraded.new_status == DeviceStatus.DEGRADED

            # Single failure must immediately classify OFFLINE under new offline_threshold=1
            offline = tracker.record(
                ProbeResult(
                    target_mac="dc:a6:32:40:00:20",
                    target_ip="192.168.1.20",
                    is_reachable=False,
                    packets_sent=3,
                    packets_received=0,
                    packet_loss_pct=100.0,
                )
            )
            assert offline is not None
            assert offline.new_status == DeviceStatus.OFFLINE

    def test_persisted_settings_hydrate_after_restart(self, tmp_path: Path) -> None:
        db_file = tmp_path / "restart.db"

        app1 = create_app(_make_config(db_file, enable_scheduler=False))
        with TestClient(app1) as client1:
            resp = client1.put(
                "/api/settings",
                json={
                    "subnet": "10.0.50.0/24",
                    "discovery_interval_seconds": 120,
                    "monitoring_interval_seconds": 15,
                    "offline_threshold": 2,
                    "degraded_latency_ms": 80.0,
                    "degraded_packet_loss_pct": 15.0,
                },
            )
            assert resp.status_code == 200

        # Simulate container restart with fresh default AppConfig pointing at same SQLite file
        app2 = create_app(_make_config(db_file, enable_scheduler=False))
        with TestClient(app2) as client2:
            health = client2.get("/api/health").json()
            assert health["discovery_interval_seconds"] == 120.0
            assert health["monitoring_interval_seconds"] == 15.0

            cfg = app2.state.runtime.monitoring_service.tracker.config
            assert cfg.offline_threshold == 2
            assert cfg.degraded_latency_ms == 80.0
            assert cfg.degraded_packet_loss_pct == 15.0

    def test_env_subnet_precedence_on_empty_db_and_sqlite_override(
        self,
        tmp_path: Path,
    ) -> None:
        db_file = tmp_path / "env_precedence.db"

        # Empty DB with non-default NETWATCH_SUBNET / intervals
        app1 = create_app(
            _make_config(
                db_file,
                enable_scheduler=False,
                subnet="10.42.0.0/24",
                discovery_interval=180.0,
                monitoring_interval=20.0,
            )
        )
        with TestClient(app1) as client1:
            settings = client1.get("/api/settings").json()
            assert settings["subnet"] == "10.42.0.0/24"
            assert settings["discovery_interval_seconds"] == 180
            assert settings["monitoring_interval_seconds"] == 20

            # Manual scan with no explicit subnet must target env subnet (not 192.168.1.0/24)
            scan = client1.post("/api/discovery/scan").json()
            assert scan["subnet"] == "10.42.0.0/24"
            assert scan["devices_found"] == 0

            # Periodic DiscoveryScheduler must also target env subnet
            scheduled_scan = asyncio.run(app1.state.runtime.discovery_scheduler.run_once())
            assert scheduled_scan.subnet == "10.42.0.0/24"

            # Updating an unrelated field must preserve the env subnet
            partial = client1.put("/api/settings", json={"offline_threshold": 4}).json()
            assert partial["subnet"] == "10.42.0.0/24"
            assert partial["offline_threshold"] == 4

            # Explicitly saving a subnet in SQLite takes highest precedence
            saved = client1.put("/api/settings", json={"subnet": "172.16.10.0/24"}).json()
            assert saved["subnet"] == "172.16.10.0/24"

        # Restart with the same env subnet: saved SQLite value must win over env var
        app2 = create_app(
            _make_config(
                db_file,
                enable_scheduler=False,
                subnet="10.42.0.0/24",
            )
        )
        with TestClient(app2) as client2:
            assert client2.get("/api/settings").json()["subnet"] == "172.16.10.0/24"
            assert client2.post("/api/discovery/scan").json()["subnet"] == "172.16.10.0/24"

    def test_health_reports_degraded_when_scheduler_records_error(
        self,
        tmp_path: Path,
    ) -> None:
        app = create_app(_make_config(tmp_path / "health_err.db", enable_scheduler=False))
        with TestClient(app) as client:
            ok_health = client.get("/api/health").json()
            assert ok_health["status"] == "ok"
            assert ok_health["monitoring_last_error"] is None
            assert ok_health["discovery_last_error"] is None

            app.state.runtime.discovery_scheduler._last_error = "ARP interface eth0 down"
            degraded = client.get("/api/health").json()
            assert degraded["status"] == "degraded"
            assert degraded["discovery_last_error"] == "ARP interface eth0 down"
            assert degraded["monitoring_last_error"] is None

    def test_lifespan_runs_periodic_discovery_scheduler(self, tmp_path: Path) -> None:
        app = create_app(
            _make_config(
                tmp_path / "periodic_disc.db",
                enable_scheduler=True,
                discovery_interval=0.05,
                monitoring_interval=0.1,
            )
        )
        with TestClient(app) as client:
            deadline = time.monotonic() + 2.0
            scans = 0
            while time.monotonic() < deadline:
                health = client.get("/api/health").json()
                assert health["discovery_scheduler_running"] is True
                scans = health["discovery_scans_completed"]
                if scans >= 1:
                    break
                time.sleep(0.05)

            assert scans >= 1
            devices = client.get("/api/devices").json()
            assert devices["total"] == 7


class TestSchedulerHotReload:
    async def test_monitoring_scheduler_wakes_immediately_on_interval_update(self) -> None:
        targets = [MonitorTarget(mac_address="dc:a6:32:40:00:20", ip_address="192.168.1.20")]
        service = MonitoringService(provider=SimulatedProbeProvider())

        first_done = asyncio.Event()
        second_done = asyncio.Event()

        def on_cycle(_result: MonitoringCycleResult) -> None:
            if not first_done.is_set():
                first_done.set()
            else:
                second_done.set()

        baseline = {t for t in asyncio.all_tasks() if not t.done()}
        scheduler = MonitoringScheduler(
            service=service,
            target_supplier=lambda: targets,
            interval_seconds=60.0,
            on_cycle=on_cycle,
        )

        async with scheduler:
            await asyncio.wait_for(first_done.wait(), timeout=1.0)
            started = time.perf_counter()
            scheduler.update_interval(0.02)
            await asyncio.wait_for(second_done.wait(), timeout=1.0)
            elapsed = time.perf_counter() - started
            assert elapsed < 0.5

        remaining = {t for t in asyncio.all_tasks() if not t.done()}
        assert remaining == baseline

    async def test_discovery_scheduler_runs_and_shuts_down_without_orphaned_tasks(self) -> None:
        provider = SimulatedDiscoveryProvider.from_json_file("tests/fixtures/simulated_lan.json")
        service = DiscoveryService(provider=provider)
        scans: list[ScanResult] = []
        two_done = asyncio.Event()

        def on_scan(result: ScanResult) -> None:
            scans.append(result)
            if len(scans) >= 2:
                two_done.set()

        baseline = {t for t in asyncio.all_tasks() if not t.done()}
        scheduler = DiscoveryScheduler(
            service=service,
            subnet_supplier=lambda: "192.168.1.0/24",
            interval_seconds=0.03,
            resolve_hostnames=False,
            run_immediately=True,
            on_scan=on_scan,
        )

        async with scheduler:
            await asyncio.wait_for(two_done.wait(), timeout=2.0)

        assert scheduler.is_running is False
        assert scheduler.scans_completed >= 2
        assert scans[0].device_count == 7
        remaining = {t for t in asyncio.all_tasks() if not t.done()}
        assert remaining == baseline

