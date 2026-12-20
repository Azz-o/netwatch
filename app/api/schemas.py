import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.database.models import EventORM


class HealthResponse(BaseModel):
    status: str
    discovery_mode: str
    monitoring_mode: str
    scheduler_running: bool
    cycles_completed: int
    discovery_scheduler_running: bool = False
    discovery_scans_completed: int = 0
    monitoring_interval_seconds: float = 30.0
    discovery_interval_seconds: float = 300.0
    monitoring_last_error: str | None = None
    discovery_last_error: str | None = None


class DeviceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    mac_address: str
    ip_address: str
    hostname: str | None = None
    custom_name: str | None = None
    vendor: str | None = None
    is_randomized_mac: bool
    status: str
    consecutive_failures: int
    last_rtt_ms: float | None = None
    last_probe_method: str | None = None
    source: str
    first_seen_at: datetime
    last_seen_at: datetime | None = None
    last_checked_at: datetime | None = None


class DeviceUpdateRequest(BaseModel):
    custom_name: str | None = Field(default=None, max_length=120)


class DeviceListResponse(BaseModel):
    total: int
    devices: list[DeviceResponse]


class CheckResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_mac: str
    ip_address: str
    is_reachable: bool
    probe_method: str = "icmp"
    packets_sent: int
    packets_received: int
    packet_loss_pct: float
    min_rtt_ms: float | None = None
    avg_rtt_ms: float | None = None
    max_rtt_ms: float | None = None
    error: str | None = None
    checked_at: datetime


class EventResponse(BaseModel):
    id: int
    device_mac: str | None = None
    ip_address: str | None = None
    event_type: str
    severity: str
    message: str
    details: dict[str, Any] | None = None
    created_at: datetime

    @classmethod
    def from_orm_event(cls, event: EventORM) -> "EventResponse":
        parsed_details: dict[str, Any] | None = None
        if event.details_json:
            parsed_details = json.loads(event.details_json)
        return cls(
            id=event.id,
            device_mac=event.device_mac,
            ip_address=event.ip_address,
            event_type=event.event_type,
            severity=event.severity,
            message=event.message,
            details=parsed_details,
            created_at=event.created_at,
        )


class EventListResponse(BaseModel):
    total: int
    events: list[EventResponse]


class SettingsResponse(BaseModel):
    subnet: str
    discovery_interval_seconds: int
    monitoring_interval_seconds: int
    offline_threshold: int
    degraded_latency_ms: float
    degraded_packet_loss_pct: float

    @classmethod
    def from_raw_dict(cls, raw: dict[str, str]) -> "SettingsResponse":
        return cls(
            subnet=raw["subnet"],
            discovery_interval_seconds=int(raw["discovery_interval_seconds"]),
            monitoring_interval_seconds=int(raw["monitoring_interval_seconds"]),
            offline_threshold=int(raw["offline_threshold"]),
            degraded_latency_ms=float(raw["degraded_latency_ms"]),
            degraded_packet_loss_pct=float(raw["degraded_packet_loss_pct"]),
        )


class SettingsUpdateRequest(BaseModel):
    subnet: str | None = None
    discovery_interval_seconds: int | None = Field(default=None, ge=30, le=86400)
    monitoring_interval_seconds: int | None = Field(default=None, ge=5, le=3600)
    offline_threshold: int | None = Field(default=None, ge=1, le=20)
    degraded_latency_ms: float | None = Field(default=None, gt=0.0, le=10000.0)
    degraded_packet_loss_pct: float | None = Field(default=None, gt=0.0, le=100.0)


class TriggerScanRequest(BaseModel):
    subnet: str | None = None
    resolve_hostnames: bool = True


class TriggerScanResponse(BaseModel):
    subnet: str
    provider: str
    devices_found: int
    new_devices: int
    updated_devices: int
    duration_ms: float
    errors: list[str]


class TriggerMonitorResponse(BaseModel):
    provider: str
    checked_count: int
    online_count: int
    degraded_count: int
    offline_count: int
    transitions_count: int
    duration_ms: float

