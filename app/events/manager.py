import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import EventORM
from app.monitoring.models import DeviceStatus, StatusTransition


class EventType(StrEnum):
    DEVICE_DISCOVERED = "device_discovered"
    DEVICE_IP_CHANGED = "device_ip_changed"
    DEVICE_ONLINE = "device_online"
    DEVICE_DEGRADED = "device_degraded"
    DEVICE_OFFLINE = "device_offline"
    MONITORING_ERROR = "monitoring_error"


class EventSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class EventManager:
    """Creates and queries structured network events inside an active DB session."""

    @staticmethod
    def record(
        session: Session,
        *,
        event_type: EventType,
        severity: EventSeverity,
        message: str,
        device_mac: str | None = None,
        ip_address: str | None = None,
        details: dict[str, Any] | None = None,
        created_at: datetime | None = None,
    ) -> EventORM:
        event = EventORM(
            device_mac=device_mac,
            ip_address=ip_address,
            event_type=event_type.value,
            severity=severity.value,
            message=message,
            details_json=json.dumps(details) if details else None,
            created_at=created_at or datetime.now(UTC),
        )
        session.add(event)
        return event

    @classmethod
    def record_transition(cls, session: Session, transition: StatusTransition) -> EventORM:
        mapping = {
            DeviceStatus.ONLINE: (EventType.DEVICE_ONLINE, EventSeverity.INFO),
            DeviceStatus.DEGRADED: (EventType.DEVICE_DEGRADED, EventSeverity.WARNING),
            DeviceStatus.OFFLINE: (EventType.DEVICE_OFFLINE, EventSeverity.CRITICAL),
        }
        event_type, severity = mapping.get(
            transition.new_status,
            (EventType.MONITORING_ERROR, EventSeverity.WARNING),
        )
        message = (
            f"Device {transition.ip_address} ({transition.mac_address}) "
            f"changed from {transition.previous_status.value} to {transition.new_status.value}: "
            f"{transition.reason}"
        )
        return cls.record(
            session,
            event_type=event_type,
            severity=severity,
            message=message,
            device_mac=transition.mac_address,
            ip_address=transition.ip_address,
            details={
                "previous_status": transition.previous_status.value,
                "new_status": transition.new_status.value,
                "reason": transition.reason,
            },
            created_at=transition.occurred_at,
        )

    @staticmethod
    def list_events(
        session: Session,
        *,
        limit: int = 100,
        severity: str | None = None,
        event_type: str | None = None,
        device_mac: str | None = None,
    ) -> list[EventORM]:
        stmt = select(EventORM).order_by(EventORM.created_at.desc(), EventORM.id.desc())
        if severity:
            stmt = stmt.where(EventORM.severity == severity)
        if event_type:
            stmt = stmt.where(EventORM.event_type == event_type)
        if device_mac:
            stmt = stmt.where(EventORM.device_mac == device_mac)
        stmt = stmt.limit(limit)
        return list(session.scalars(stmt).all())

