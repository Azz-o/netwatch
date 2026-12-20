import asyncio
from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppConfig
from app.database.repository import NetWatchRepository
from app.database.session import create_db_engine, create_session_factory, init_db
from app.discovery.arp import ArpDiscoveryProvider
from app.discovery.base import DiscoveryProvider
from app.discovery.models import ScanResult
from app.discovery.scheduler import DiscoveryScheduler
from app.discovery.service import DiscoveryService
from app.discovery.simulated import SimulatedDiscoveryProvider
from app.monitoring.base import ProbeProvider
from app.monitoring.icmp import IcmpProbeProvider
from app.monitoring.models import MonitorTarget
from app.monitoring.scheduler import MonitoringScheduler
from app.monitoring.service import MonitoringCycleResult, MonitoringService
from app.monitoring.simulated import SimulatedProbeProvider


@dataclass
class NetWatchRuntime:
    """Application-scoped service container attached to FastAPI app.state."""

    config: AppConfig
    env_defaults: dict[str, str]
    engine: Engine
    session_factory: sessionmaker[Session]
    discovery_service: DiscoveryService
    monitoring_service: MonitoringService
    scheduler: MonitoringScheduler
    discovery_scheduler: DiscoveryScheduler

    def apply_settings(self, updates: dict[str, str]) -> None:
        """Hot-reload persisted settings into live monitoring and discovery services."""
        if not updates:
            return

        mon_patch: dict[str, float | int] = {}
        if "monitoring_interval_seconds" in updates:
            mon_interval = float(updates["monitoring_interval_seconds"])
            mon_patch["interval_seconds"] = mon_interval
            self.scheduler.update_interval(mon_interval)

        if "offline_threshold" in updates:
            mon_patch["offline_threshold"] = int(updates["offline_threshold"])

        if "degraded_latency_ms" in updates:
            mon_patch["degraded_latency_ms"] = float(updates["degraded_latency_ms"])

        if "degraded_packet_loss_pct" in updates:
            mon_patch["degraded_packet_loss_pct"] = float(updates["degraded_packet_loss_pct"])

        if mon_patch:
            updated_monitoring = self.monitoring_service.config.model_copy(update=mon_patch)
            self.monitoring_service.update_config(updated_monitoring)
            self.config.monitoring = updated_monitoring

        if "discovery_interval_seconds" in updates:
            disc_interval = float(updates["discovery_interval_seconds"])
            self.discovery_scheduler.update_interval(disc_interval)
            self.config.discovery = self.config.discovery.model_copy(
                update={"interval_seconds": disc_interval}
            )

        if "subnet" in updates:
            self.config.discovery = self.config.discovery.model_copy(
                update={"default_subnet": updates["subnet"]}
            )


def build_runtime(config: AppConfig) -> NetWatchRuntime:
    """Instantiate database, discovery, monitoring, and scheduler services."""
    env_defaults = config.to_settings_defaults()
    engine = create_db_engine(config.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    with session_factory() as session:
        stored_settings = NetWatchRepository(session).get_stored_settings()

    discovery_provider: DiscoveryProvider
    if config.discovery_mode == "arp":
        discovery_provider = ArpDiscoveryProvider(
            timeout_seconds=config.discovery.arp_timeout_seconds,
            retries=config.discovery.arp_retries,
            interface=config.arp_interface,
        )
    else:
        discovery_provider = SimulatedDiscoveryProvider.from_json_file(
            config.simulated_fixture_path
        )

    probe_provider: ProbeProvider
    if config.monitoring_mode == "icmp":
        probe_provider = IcmpProbeProvider(
            ping_count=config.monitoring.ping_count,
            timeout_seconds=config.monitoring.ping_timeout_seconds,
            arp_fallback=config.monitoring.arp_fallback,
            interface=config.arp_interface,
        )
    else:
        probe_provider = SimulatedProbeProvider()

    discovery_service = DiscoveryService(
        provider=discovery_provider,
        config=config.discovery,
    )
    monitoring_service = MonitoringService(
        provider=probe_provider,
        config=config.monitoring,
    )

    def _load_targets_sync() -> list[MonitorTarget]:
        with session_factory() as session:
            return NetWatchRepository(session).list_monitor_targets()

    def _persist_cycle_sync(cycle: MonitoringCycleResult) -> None:
        with session_factory() as session:
            NetWatchRepository(session).record_monitoring_cycle(cycle)

    def _load_subnet_sync() -> str:
        with session_factory() as session:
            return NetWatchRepository(session).get_settings(defaults=env_defaults)["subnet"]

    def _persist_scan_sync(scan: ScanResult) -> None:
        with session_factory() as session:
            NetWatchRepository(session).upsert_scan_result(scan)

    async def _load_targets() -> list[MonitorTarget]:
        return await asyncio.to_thread(_load_targets_sync)

    async def _persist_cycle(cycle: MonitoringCycleResult) -> None:
        await asyncio.to_thread(_persist_cycle_sync, cycle)

    async def _load_subnet() -> str:
        return await asyncio.to_thread(_load_subnet_sync)

    async def _persist_scan(scan: ScanResult) -> None:
        await asyncio.to_thread(_persist_scan_sync, scan)

    scheduler = MonitoringScheduler(
        service=monitoring_service,
        target_supplier=_load_targets,
        interval_seconds=config.monitoring.interval_seconds,
        on_cycle=_persist_cycle,
    )

    discovery_scheduler = DiscoveryScheduler(
        service=discovery_service,
        subnet_supplier=_load_subnet,
        interval_seconds=config.discovery.interval_seconds,
        resolve_hostnames=False,
        run_immediately=False,
        on_scan=_persist_scan,
    )

    runtime = NetWatchRuntime(
        config=config,
        env_defaults=env_defaults,
        engine=engine,
        session_factory=session_factory,
        discovery_service=discovery_service,
        monitoring_service=monitoring_service,
        scheduler=scheduler,
        discovery_scheduler=discovery_scheduler,
    )
    runtime.apply_settings(stored_settings)
    return runtime


def get_runtime(request: Request) -> NetWatchRuntime:
    return request.app.state.runtime


def get_db_session(request: Request) -> Iterator[Session]:
    runtime: NetWatchRuntime = request.app.state.runtime
    with runtime.session_factory() as session:
        yield session

