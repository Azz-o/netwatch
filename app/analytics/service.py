from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.database.models import CheckResultORM, DeviceORM, EventORM
from app.discovery.models import normalize_mac
from app.monitoring.models import DeviceStatus


class NetworkOverview(BaseModel):
    total_devices: int
    online_devices: int
    degraded_devices: int
    offline_devices: int
    unknown_devices: int
    average_rtt_ms: float | None = None
    overall_availability_pct: float | None = None
    recent_events_24h: int = 0


class DeviceAvailabilityReport(BaseModel):
    mac_address: str
    ip_address: str
    hostname: str | None = None
    custom_name: str | None = None
    vendor: str | None = None
    status: str
    last_probe_method: str | None = None
    total_checks: int
    successful_checks: int
    availability_pct: float | None = None
    avg_rtt_ms: float | None = None
    avg_packet_loss_pct: float | None = None


class LatencyPoint(BaseModel):
    checked_at: datetime
    is_reachable: bool
    probe_method: str = "icmp"
    avg_rtt_ms: float | None = None
    packet_loss_pct: float = Field(ge=0.0, le=100.0)


class AnalyticsService:
    """Computes network health summaries, availability rankings, and latency trends."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_overview(self, *, window_hours: int = 24) -> NetworkOverview:
        cutoff = datetime.now(UTC) - timedelta(hours=window_hours)

        devices = list(self._session.scalars(select(DeviceORM)).all())
        counts = {
            DeviceStatus.ONLINE.value: 0,
            DeviceStatus.DEGRADED.value: 0,
            DeviceStatus.OFFLINE.value: 0,
            DeviceStatus.UNKNOWN.value: 0,
        }
        for device in devices:
            counts[device.status] = counts.get(device.status, 0) + 1

        check_stats = self._session.execute(
            select(
                func.count(CheckResultORM.id),
                func.sum(case((CheckResultORM.is_reachable.is_(True), 1), else_=0)),
                func.avg(CheckResultORM.avg_rtt_ms),
            ).where(CheckResultORM.checked_at >= cutoff)
        ).one()

        total_checks = int(check_stats[0] or 0)
        successful_checks = int(check_stats[1] or 0)
        avg_rtt = round(float(check_stats[2]), 2) if check_stats[2] is not None else None
        overall_availability = (
            round((successful_checks / total_checks) * 100.0, 2) if total_checks > 0 else None
        )

        recent_events = int(
            self._session.scalar(
                select(func.count(EventORM.id)).where(EventORM.created_at >= cutoff)
            )
            or 0
        )

        return NetworkOverview(
            total_devices=len(devices),
            online_devices=counts[DeviceStatus.ONLINE.value],
            degraded_devices=counts[DeviceStatus.DEGRADED.value],
            offline_devices=counts[DeviceStatus.OFFLINE.value],
            unknown_devices=counts[DeviceStatus.UNKNOWN.value],
            average_rtt_ms=avg_rtt,
            overall_availability_pct=overall_availability,
            recent_events_24h=recent_events,
        )

    def get_availability_reports(
        self,
        *,
        window_hours: int = 24,
        sort_worst_first: bool = True,
    ) -> list[DeviceAvailabilityReport]:
        cutoff = datetime.now(UTC) - timedelta(hours=window_hours)

        stmt = (
            select(
                DeviceORM,
                func.count(CheckResultORM.id).label("total_checks"),
                func.sum(case((CheckResultORM.is_reachable.is_(True), 1), else_=0)).label(
                    "successful_checks"
                ),
                func.avg(CheckResultORM.avg_rtt_ms).label("avg_rtt_ms"),
                func.avg(CheckResultORM.packet_loss_pct).label("avg_loss_pct"),
            )
            .outerjoin(
                CheckResultORM,
                (CheckResultORM.device_mac == DeviceORM.mac_address)
                & (CheckResultORM.checked_at >= cutoff),
            )
            .group_by(DeviceORM.mac_address)
        )

        reports: list[DeviceAvailabilityReport] = []
        for device, total_checks, successful_checks, avg_rtt, avg_loss in self._session.execute(
            stmt
        ).all():
            total = int(total_checks or 0)
            success = int(successful_checks or 0)
            avail = round((success / total) * 100.0, 2) if total > 0 else None
            reports.append(
                DeviceAvailabilityReport(
                    mac_address=device.mac_address,
                    ip_address=device.ip_address,
                    hostname=device.hostname,
                    custom_name=device.custom_name,
                    vendor=device.vendor,
                    status=device.status,
                    last_probe_method=device.last_probe_method,
                    total_checks=total,
                    successful_checks=success,
                    availability_pct=avail,
                    avg_rtt_ms=round(float(avg_rtt), 2) if avg_rtt is not None else None,
                    avg_packet_loss_pct=(
                        round(float(avg_loss), 2) if avg_loss is not None else None
                    ),
                )
            )

        if sort_worst_first:
            reports.sort(
                key=lambda r: (
                    r.availability_pct if r.availability_pct is not None else 101.0,
                    r.ip_address,
                )
            )
        return reports

    def get_latency_trend(
        self,
        mac_address: str,
        *,
        limit: int = 100,
    ) -> list[LatencyPoint]:
        normalized = normalize_mac(mac_address)
        rows = list(
            self._session.scalars(
                select(CheckResultORM)
                .where(CheckResultORM.device_mac == normalized)
                .order_by(CheckResultORM.checked_at.desc(), CheckResultORM.id.desc())
                .limit(limit)
            ).all()
        )
        # Return chronologically oldest -> newest for Chart.js plotting
        rows.reverse()
        return [
            LatencyPoint(
                checked_at=(
                    row.checked_at
                    if row.checked_at.tzinfo is not None
                    else row.checked_at.replace(tzinfo=UTC)
                ),
                is_reachable=row.is_reachable,
                probe_method=row.probe_method,
                avg_rtt_ms=row.avg_rtt_ms,
                packet_loss_pct=row.packet_loss_pct,
            )
            for row in rows
        ]

