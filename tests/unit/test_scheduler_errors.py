import asyncio
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import AppConfig, DiscoveryConfig, MonitoringConfig
from app.discovery.models import ScanResult
from app.discovery.scheduler import DiscoveryScheduler
from app.discovery.service import DiscoveryService
from app.discovery.simulated import SimulatedDiscoveryProvider
from app.main import create_app
from app.monitoring.models import MonitorTarget
from app.monitoring.scheduler import MonitoringScheduler
from app.monitoring.service import MonitoringCycleResult, MonitoringService
from app.monitoring.simulated import SimulatedProbeProvider


class FakeDatabaseError(Exception):
    """Simulates a non-stdlib persistence exception such as SQLAlchemyError."""


class TestUnexpectedSchedulerErrors:
    async def test_monitoring_scheduler_logs_and_recovers_from_unexpected_error(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        targets = [
            MonitorTarget(
                mac_address="dc:a6:32:40:00:20",
                ip_address="192.168.1.20",
            )
        ]
        service = MonitoringService(provider=SimulatedProbeProvider())
        calls = 0
        seen_error: str | None = None
        cycles_before_recovery = -1
        recovered = asyncio.Event()

        def flaky_persist(_result: MonitoringCycleResult) -> None:
            nonlocal calls, seen_error, cycles_before_recovery
            calls += 1
            if calls == 1:
                raise FakeDatabaseError("database is locked")
            seen_error = scheduler.last_error
            cycles_before_recovery = scheduler.cycles_completed
            recovered.set()

        scheduler = MonitoringScheduler(
            service=service,
            target_supplier=lambda: targets,
            interval_seconds=0.02,
            on_cycle=flaky_persist,
        )

        with caplog.at_level(logging.ERROR):
            async with scheduler:
                await asyncio.wait_for(recovered.wait(), timeout=2.0)

        assert seen_error == "FakeDatabaseError: database is locked"
        assert cycles_before_recovery == 0
        assert scheduler.cycles_completed >= 1
        assert scheduler.last_error is None
        assert any(
            rec.exc_info is not None and rec.exc_info[0] is FakeDatabaseError
            for rec in caplog.records
        )

    async def test_discovery_scheduler_logs_and_recovers_from_unexpected_error(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        provider = SimulatedDiscoveryProvider.from_json_file(
            "tests/fixtures/simulated_lan.json"
        )
        service = DiscoveryService(provider=provider)
        calls = 0
        seen_error: str | None = None
        scans_before_recovery = -1
        recovered = asyncio.Event()

        def flaky_persist(_scan: ScanResult) -> None:
            nonlocal calls, seen_error, scans_before_recovery
            calls += 1
            if calls == 1:
                raise FakeDatabaseError("disk I/O error")
            seen_error = scheduler.last_error
            scans_before_recovery = scheduler.scans_completed
            recovered.set()

        scheduler = DiscoveryScheduler(
            service=service,
            subnet_supplier=lambda: "192.168.1.0/24",
            interval_seconds=0.02,
            run_immediately=True,
            on_scan=flaky_persist,
        )

        with caplog.at_level(logging.ERROR):
            async with scheduler:
                await asyncio.wait_for(recovered.wait(), timeout=2.0)

        assert seen_error == "FakeDatabaseError: disk I/O error"
        assert scans_before_recovery == 0
        assert scheduler.scans_completed >= 1
        assert scheduler.last_error is None
        assert any(
            rec.exc_info is not None and rec.exc_info[0] is FakeDatabaseError
            for rec in caplog.records
        )

    def test_health_reports_degraded_when_scheduler_stops_unexpectedly(
        self,
        tmp_path: Path,
    ) -> None:
        app = create_app(
            AppConfig(
                database_url=f"sqlite:///{tmp_path / 'stopped_sched.db'}",
                discovery_mode="simulated",
                monitoring_mode="simulated",
                simulated_fixture_path="tests/fixtures/simulated_lan.json",
                enable_scheduler=True,
                discovery=DiscoveryConfig(interval_seconds=60.0),
                monitoring=MonitoringConfig(interval_seconds=60.0),
            )
        )
        with TestClient(app) as client:
            assert client.get("/api/health").json()["status"] == "ok"
            assert client.portal is not None
            client.portal.call(app.state.runtime.scheduler.stop)

            health = client.get("/api/health").json()
            assert health["scheduler_running"] is False
            assert health["monitoring_last_error"] is None
            assert health["status"] == "degraded"

