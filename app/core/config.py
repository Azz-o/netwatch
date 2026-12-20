import os
from typing import Literal, Self

from pydantic import BaseModel, Field


class DiscoveryConfig(BaseModel):
    """Configuration defaults and safety bounds for network discovery."""

    default_subnet: str = Field(default="192.168.1.0/24")
    interval_seconds: float = Field(default=300.0, ge=0.05, le=86400.0)
    min_prefix_length: int = Field(
        default=20,
        ge=8,
        le=32,
        description="Smallest allowed CIDR prefix (e.g., /20 caps scans at 4,094 hosts).",
    )
    arp_timeout_seconds: float = Field(default=2.0, gt=0.0, le=30.0)
    arp_retries: int = Field(default=1, ge=0, le=5)
    rdns_timeout_seconds: float = Field(default=0.5, gt=0.0, le=10.0)
    allow_public_subnets: bool = Field(
        default=False,
        description="ARP is Layer-2 local; restrict to private IPv4 ranges by default.",
    )


class MonitoringConfig(BaseModel):
    """Configuration defaults for asynchronous ICMP availability monitoring."""

    interval_seconds: float = Field(default=30.0, ge=0.05, le=3600.0)
    ping_count: int = Field(default=3, ge=1, le=10)
    ping_timeout_seconds: float = Field(default=1.0, gt=0.0, le=10.0)
    arp_fallback: bool = Field(
        default=True,
        description=(
            "Fall back to a Layer-2 ARP probe when ICMP receives no reply "
            "(handles hosts with ICMP blocked by firewall)."
        ),
    )
    offline_threshold: int = Field(
        default=3,
        ge=1,
        le=20,
        description="Consecutive failed checks required before marking a device offline.",
    )
    degraded_packet_loss_pct: float = Field(
        default=20.0,
        gt=0.0,
        le=100.0,
        description="Packet loss percentage at or above which a reachable device is degraded.",
    )
    degraded_latency_ms: float = Field(
        default=150.0,
        gt=0.0,
        description="Average RTT (ms) at or above which a reachable device is degraded.",
    )
    max_concurrency: int = Field(
        default=50,
        ge=1,
        le=500,
        description="Maximum simultaneous probe coroutines.",
    )


class AppConfig(BaseModel):
    """Top-level runtime configuration for the NetWatch FastAPI service."""

    database_url: str = Field(default="sqlite:///data/netwatch.db")
    discovery_mode: Literal["simulated", "arp"] = Field(default="simulated")
    monitoring_mode: Literal["simulated", "icmp"] = Field(default="simulated")
    simulated_fixture_path: str = Field(default="tests/fixtures/simulated_lan.json")
    arp_interface: str | None = Field(default=None)
    enable_scheduler: bool = Field(default=True)
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)
    monitoring: MonitoringConfig = Field(default_factory=MonitoringConfig)

    def to_settings_defaults(self) -> dict[str, str]:
        """Convert startup/environment config into fallback defaults for persisted settings."""
        return {
            "subnet": self.discovery.default_subnet,
            "discovery_interval_seconds": str(
                max(1, int(round(self.discovery.interval_seconds)))
            ),
            "monitoring_interval_seconds": str(
                max(1, int(round(self.monitoring.interval_seconds)))
            ),
            "offline_threshold": str(self.monitoring.offline_threshold),
            "degraded_latency_ms": str(self.monitoring.degraded_latency_ms),
            "degraded_packet_loss_pct": str(self.monitoring.degraded_packet_loss_pct),
        }

    @classmethod
    def from_env(cls) -> Self:
        """Build runtime configuration from NETWATCH_* environment variables."""
        discovery_mode = os.getenv("NETWATCH_DISCOVERY_MODE", "simulated").lower()
        monitoring_mode = os.getenv("NETWATCH_MONITORING_MODE", "simulated").lower()
        enable_scheduler = os.getenv("NETWATCH_ENABLE_SCHEDULER", "true").lower() in {
            "1",
            "true",
            "yes",
        }
        arp_fallback = os.getenv("NETWATCH_ARP_FALLBACK", "true").lower() in {
            "1",
            "true",
            "yes",
        }
        return cls(
            database_url=os.getenv("NETWATCH_DB_URL", "sqlite:///data/netwatch.db"),
            discovery_mode="arp" if discovery_mode == "arp" else "simulated",
            monitoring_mode="icmp" if monitoring_mode == "icmp" else "simulated",
            simulated_fixture_path=os.getenv(
                "NETWATCH_FIXTURE_PATH",
                "tests/fixtures/simulated_lan.json",
            ),
            arp_interface=os.getenv("NETWATCH_ARP_INTERFACE") or None,
            enable_scheduler=enable_scheduler,
            discovery=DiscoveryConfig(
                default_subnet=os.getenv("NETWATCH_SUBNET", "192.168.1.0/24"),
                interval_seconds=float(os.getenv("NETWATCH_DISCOVERY_INTERVAL", "300.0")),
            ),
            monitoring=MonitoringConfig(
                interval_seconds=float(os.getenv("NETWATCH_MONITOR_INTERVAL", "30.0")),
                arp_fallback=arp_fallback,
                offline_threshold=int(os.getenv("NETWATCH_OFFLINE_THRESHOLD", "3")),
                degraded_latency_ms=float(os.getenv("NETWATCH_DEGRADED_LATENCY_MS", "150.0")),
                degraded_packet_loss_pct=float(
                    os.getenv("NETWATCH_DEGRADED_PACKET_LOSS_PCT", "20.0")
                ),
            ),
        )

