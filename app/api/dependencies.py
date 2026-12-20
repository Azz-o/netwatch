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
    engine: Engine
    session_factory: sessionmaker[Session]
    discovery_service: DiscoveryService
    monitoring_service: MonitoringService
    scheduler: MonitoringScheduler


def build_runtime(config: AppConfig) -> NetWatchRuntime:
    """Instantiate database, discovery, monitoring, and scheduler services."""
    engine = create_db_engine(config.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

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

    async def _load_targets() -> list[MonitorTarget]:
        return await asyncio.to_thread(_load_targets_sync)

    async def _persist_cycle(cycle: MonitoringCycleResult) -> None:
        await asyncio.to_thread(_persist_cycle_sync, cycle)

    scheduler = MonitoringScheduler(
        service=monitoring_service,
        target_supplier=_load_targets,
        interval_seconds=config.monitoring.interval_seconds,
        on_cycle=_persist_cycle,
    )

    return NetWatchRuntime(
        config=config,
        engine=engine,
        session_factory=session_factory,
        discovery_service=discovery_service,
        monitoring_service=monitoring_service,
        scheduler=scheduler,
    )


def get_runtime(request: Request) -> NetWatchRuntime:
    return request.app.state.runtime


def get_db_session(request: Request) -> Iterator[Session]:
    runtime: NetWatchRuntime = request.app.state.runtime
    with runtime.session_factory() as session:
        yield session

