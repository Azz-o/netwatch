import ipaddress
import re
from datetime import UTC, datetime

from pydantic import BaseModel, Field, field_validator, model_validator

_HEX_ONLY_RE = re.compile(r"^[0-9a-f]{12}$")


def normalize_mac(mac: str) -> str:
    """Normalize a MAC address (colon, hyphen, or Cisco dot format) to aa:bb:cc:dd:ee:ff."""
    cleaned = mac.strip().lower().replace(":", "").replace("-", "").replace(".", "")
    if not _HEX_ONLY_RE.match(cleaned):
        raise ValueError(f"Invalid MAC address format: '{mac}'")
    return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2))


def is_locally_administered_mac(mac: str) -> bool:
    """Return True if the MAC has the IEEE U/L bit set (common on randomized Wi-Fi MACs)."""
    normalized = normalize_mac(mac)
    first_octet = int(normalized.split(":")[0], 16)
    return bool(first_octet & 0x02)


class RawDiscoveredHost(BaseModel):
    """Unenriched Layer-2/Layer-3 hit returned directly by a DiscoveryProvider."""

    ip_address: str
    mac_address: str
    interface: str | None = None
    response_time_ms: float | None = Field(default=None, ge=0.0)

    @field_validator("ip_address")
    @classmethod
    def _validate_ip(cls, value: str) -> str:
        try:
            return str(ipaddress.IPv4Address(value.strip()))
        except ValueError as exc:
            raise ValueError(f"Invalid IPv4 address: '{value}'") from exc

    @field_validator("mac_address")
    @classmethod
    def _validate_mac(cls, value: str) -> str:
        return normalize_mac(value)


class DiscoveredDevice(BaseModel):
    """Enriched device record produced by the Discovery Service."""

    mac_address: str
    ip_address: str
    hostname: str | None = None
    vendor: str | None = None
    is_randomized_mac: bool = False
    discovered_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: str = "unknown"

    @field_validator("ip_address")
    @classmethod
    def _validate_ip(cls, value: str) -> str:
        try:
            return str(ipaddress.IPv4Address(value.strip()))
        except ValueError as exc:
            raise ValueError(f"Invalid IPv4 address: '{value}'") from exc

    @field_validator("mac_address")
    @classmethod
    def _validate_mac(cls, value: str) -> str:
        return normalize_mac(value)

    @model_validator(mode="after")
    def _derive_mac_flags(self) -> "DiscoveredDevice":
        self.is_randomized_mac = is_locally_administered_mac(self.mac_address)
        return self


class ScanResult(BaseModel):
    """Structured output of a single discovery run."""

    subnet: str
    provider: str
    started_at: datetime
    completed_at: datetime
    devices: list[DiscoveredDevice] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)

    @property
    def device_count(self) -> int:
        return len(self.devices)

    @property
    def duration_ms(self) -> float:
        delta = (self.completed_at - self.started_at).total_seconds() * 1000.0
        return round(max(delta, 0.0), 2)

