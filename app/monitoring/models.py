import ipaddress
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator

from app.discovery.models import normalize_mac


class DeviceStatus(StrEnum):
    """Operational availability state for a monitored device."""

    UNKNOWN = "unknown"
    ONLINE = "online"
    DEGRADED = "degraded"
    OFFLINE = "offline"


class ProbeMethod(StrEnum):
    """Protocol used to measure device reachability and response time."""

    ICMP = "icmp"
    ARP = "arp"
    SIMULATED = "simulated"


class MonitorTarget(BaseModel):
    """Lightweight target descriptor passed to the monitoring engine."""

    mac_address: str
    ip_address: str

    @field_validator("mac_address")
    @classmethod
    def _validate_mac(cls, value: str) -> str:
        return normalize_mac(value)

    @field_validator("ip_address")
    @classmethod
    def _validate_ip(cls, value: str) -> str:
        try:
            return str(ipaddress.IPv4Address(value.strip()))
        except ValueError as exc:
            raise ValueError(f"Invalid IPv4 address: '{value}'") from exc


class ProbeResult(BaseModel):
    """Outcome of a single reachability probe against one target."""

    target_mac: str
    target_ip: str
    is_reachable: bool
    probe_method: ProbeMethod = ProbeMethod.ICMP
    packets_sent: int = Field(ge=1)
    packets_received: int = Field(ge=0)
    packet_loss_pct: float = Field(ge=0.0, le=100.0)
    min_rtt_ms: float | None = Field(default=None, ge=0.0)
    avg_rtt_ms: float | None = Field(default=None, ge=0.0)
    max_rtt_ms: float | None = Field(default=None, ge=0.0)
    checked_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    error: str | None = None

    @field_validator("target_mac")
    @classmethod
    def _validate_mac(cls, value: str) -> str:
        return normalize_mac(value)

    @field_validator("target_ip")
    @classmethod
    def _validate_ip(cls, value: str) -> str:
        try:
            return str(ipaddress.IPv4Address(value.strip()))
        except ValueError as exc:
            raise ValueError(f"Invalid IPv4 address: '{value}'") from exc


class DeviceMonitorState(BaseModel):
    """In-memory availability and hysteresis tracking state for a single MAC."""

    mac_address: str
    ip_address: str
    status: DeviceStatus = DeviceStatus.UNKNOWN
    consecutive_failures: int = 0
    consecutive_successes: int = 0
    total_checks: int = 0
    successful_checks: int = 0
    last_rtt_ms: float | None = None
    last_probe_method: ProbeMethod | None = None
    last_seen_at: datetime | None = None
    last_checked_at: datetime | None = None

    @property
    def availability_pct(self) -> float | None:
        if self.total_checks == 0:
            return None
        return round((self.successful_checks / self.total_checks) * 100.0, 2)


class StatusTransition(BaseModel):
    """Immutable event emitted whenever a device changes availability state."""

    mac_address: str
    ip_address: str
    previous_status: DeviceStatus
    new_status: DeviceStatus
    occurred_at: datetime
    reason: str

