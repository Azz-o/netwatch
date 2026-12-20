from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.analytics.service import (
    AnalyticsService,
    DeviceAvailabilityReport,
    LatencyPoint,
    NetworkOverview,
)
from app.api.dependencies import NetWatchRuntime, get_db_session, get_runtime
from app.api.schemas import (
    CheckResultResponse,
    DeviceListResponse,
    DeviceResponse,
    DeviceUpdateRequest,
    EventListResponse,
    EventResponse,
    HealthResponse,
    SettingsResponse,
    SettingsUpdateRequest,
    TriggerMonitorResponse,
    TriggerScanRequest,
    TriggerScanResponse,
)
from app.database.repository import NetWatchRepository
from app.discovery.arp import ArpScanPermissionError
from app.discovery.models import normalize_mac
from app.discovery.subnet import InvalidSubnetError, validate_subnet
from app.events.manager import EventManager
from app.monitoring.icmp import IcmpProbePermissionError

router = APIRouter(prefix="/api", tags=["netwatch"])

DbSession = Annotated[Session, Depends(get_db_session)]
RuntimeDep = Annotated[NetWatchRuntime, Depends(get_runtime)]


def _parse_mac_or_400(mac_address: str) -> str:
    try:
        return normalize_mac(mac_address)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/health", response_model=HealthResponse)
def get_health(runtime: RuntimeDep) -> HealthResponse:
    monitoring_error = runtime.scheduler.last_error
    discovery_error = runtime.discovery_scheduler.last_error
    schedulers_stopped = runtime.config.enable_scheduler and (
        not runtime.scheduler.is_running
        or not runtime.discovery_scheduler.is_running
    )
    is_degraded = bool(monitoring_error or discovery_error or schedulers_stopped)
    return HealthResponse(
        status="degraded" if is_degraded else "ok",
        discovery_mode=runtime.config.discovery_mode,
        monitoring_mode=runtime.config.monitoring_mode,
        scheduler_running=runtime.scheduler.is_running,
        cycles_completed=runtime.scheduler.cycles_completed,
        discovery_scheduler_running=runtime.discovery_scheduler.is_running,
        discovery_scans_completed=runtime.discovery_scheduler.scans_completed,
        monitoring_interval_seconds=runtime.scheduler.interval_seconds,
        discovery_interval_seconds=runtime.discovery_scheduler.interval_seconds,
        monitoring_last_error=monitoring_error,
        discovery_last_error=discovery_error,
    )


@router.get("/overview", response_model=NetworkOverview)
def get_overview(
    session: DbSession,
    window_hours: int = Query(default=24, ge=1, le=720),
) -> NetworkOverview:
    return AnalyticsService(session).get_overview(window_hours=window_hours)


@router.get("/devices", response_model=DeviceListResponse)
def list_devices(
    session: DbSession,
    device_status: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=120),
) -> DeviceListResponse:
    repo = NetWatchRepository(session)
    devices = repo.list_devices(status=device_status, search=search)
    return DeviceListResponse(
        total=len(devices),
        devices=[DeviceResponse.model_validate(d) for d in devices],
    )


@router.get("/devices/{mac_address}", response_model=DeviceResponse)
def get_device(mac_address: str, session: DbSession) -> DeviceResponse:
    normalized = _parse_mac_or_400(mac_address)
    device = NetWatchRepository(session).get_device(normalized)
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{normalized}' not found.",
        )
    return DeviceResponse.model_validate(device)


@router.patch("/devices/{mac_address}", response_model=DeviceResponse)
def update_device(
    mac_address: str,
    payload: DeviceUpdateRequest,
    session: DbSession,
) -> DeviceResponse:
    normalized = _parse_mac_or_400(mac_address)
    device = NetWatchRepository(session).update_device_name(normalized, payload.custom_name)
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{normalized}' not found.",
        )
    return DeviceResponse.model_validate(device)


@router.delete("/devices/{mac_address}", status_code=status.HTTP_204_NO_CONTENT)
def delete_device(mac_address: str, session: DbSession) -> Response:
    normalized = _parse_mac_or_400(mac_address)
    deleted = NetWatchRepository(session).delete_device(normalized)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{normalized}' not found.",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/devices/{mac_address}/checks", response_model=list[CheckResultResponse])
def get_device_checks(
    mac_address: str,
    session: DbSession,
    limit: int = Query(default=100, ge=1, le=1000),
) -> list[CheckResultResponse]:
    normalized = _parse_mac_or_400(mac_address)
    repo = NetWatchRepository(session)
    if repo.get_device(normalized) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{normalized}' not found.",
        )
    checks = repo.get_device_checks(normalized, limit=limit)
    return [CheckResultResponse.model_validate(check) for check in checks]


@router.get("/devices/{mac_address}/latency", response_model=list[LatencyPoint])
def get_device_latency(
    mac_address: str,
    session: DbSession,
    limit: int = Query(default=100, ge=1, le=1000),
) -> list[LatencyPoint]:
    normalized = _parse_mac_or_400(mac_address)
    if NetWatchRepository(session).get_device(normalized) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device '{normalized}' not found.",
        )
    return AnalyticsService(session).get_latency_trend(normalized, limit=limit)


@router.get("/analytics/availability", response_model=list[DeviceAvailabilityReport])
def get_availability_reports(
    session: DbSession,
    window_hours: int = Query(default=24, ge=1, le=720),
    sort_worst_first: bool = Query(default=True),
) -> list[DeviceAvailabilityReport]:
    return AnalyticsService(session).get_availability_reports(
        window_hours=window_hours,
        sort_worst_first=sort_worst_first,
    )


@router.get("/events", response_model=EventListResponse)
def list_events(
    session: DbSession,
    limit: int = Query(default=100, ge=1, le=500),
    severity: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    device_mac: str | None = Query(default=None),
) -> EventListResponse:
    normalized_mac = _parse_mac_or_400(device_mac) if device_mac else None
    events = EventManager.list_events(
        session,
        limit=limit,
        severity=severity,
        event_type=event_type,
        device_mac=normalized_mac,
    )
    return EventListResponse(
        total=len(events),
        events=[EventResponse.from_orm_event(event) for event in events],
    )


@router.get("/settings", response_model=SettingsResponse)
def get_settings(session: DbSession, runtime: RuntimeDep) -> SettingsResponse:
    raw = NetWatchRepository(session).get_settings(defaults=runtime.env_defaults)
    return SettingsResponse.from_raw_dict(raw)


@router.put("/settings", response_model=SettingsResponse)
def update_settings(
    payload: SettingsUpdateRequest,
    session: DbSession,
    runtime: RuntimeDep,
) -> SettingsResponse:
    updates: dict[str, str] = {}
    if payload.subnet is not None:
        try:
            normalized_net = validate_subnet(
                payload.subnet,
                min_prefix_length=runtime.config.discovery.min_prefix_length,
                allow_public=runtime.config.discovery.allow_public_subnets,
            )
        except InvalidSubnetError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        updates["subnet"] = str(normalized_net)

    for field_name in (
        "discovery_interval_seconds",
        "monitoring_interval_seconds",
        "offline_threshold",
        "degraded_latency_ms",
        "degraded_packet_loss_pct",
    ):
        value = getattr(payload, field_name)
        if value is not None:
            updates[field_name] = str(value)

    updated = NetWatchRepository(session).update_settings(
        updates,
        defaults=runtime.env_defaults,
    )
    runtime.apply_settings(updates)
    return SettingsResponse.from_raw_dict(updated)


@router.post("/discovery/scan", response_model=TriggerScanResponse)
async def trigger_discovery_scan(
    session: DbSession,
    runtime: RuntimeDep,
    payload: TriggerScanRequest | None = None,
) -> TriggerScanResponse:
    req = payload or TriggerScanRequest()
    repo = NetWatchRepository(session)
    target_subnet = (
        req.subnet or repo.get_settings(defaults=runtime.env_defaults)["subnet"]
    )

    try:
        scan = await runtime.discovery_service.discover(
            subnet=target_subnet,
            resolve_hostnames=req.resolve_hostnames,
        )
    except InvalidSubnetError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ArpScanPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    new_count, updated_count = repo.upsert_scan_result(scan)
    return TriggerScanResponse(
        subnet=scan.subnet,
        provider=scan.provider,
        devices_found=scan.device_count,
        new_devices=new_count,
        updated_devices=updated_count,
        duration_ms=scan.duration_ms,
        errors=scan.errors,
    )


@router.post("/monitoring/check", response_model=TriggerMonitorResponse)
async def trigger_monitoring_check(
    session: DbSession,
    runtime: RuntimeDep,
) -> TriggerMonitorResponse:
    repo = NetWatchRepository(session)
    targets = repo.list_monitor_targets()
    try:
        cycle = await runtime.monitoring_service.check_targets(targets)
    except IcmpProbePermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    repo.record_monitoring_cycle(cycle)
    return TriggerMonitorResponse(
        provider=cycle.provider,
        checked_count=cycle.checked_count,
        online_count=cycle.online_count,
        degraded_count=cycle.degraded_count,
        offline_count=cycle.offline_count,
        transitions_count=len(cycle.transitions),
        duration_ms=cycle.duration_ms,
    )

