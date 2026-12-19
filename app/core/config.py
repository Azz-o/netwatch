from pydantic import BaseModel, Field


class DiscoveryConfig(BaseModel):
    """Configuration defaults and safety bounds for network discovery."""

    default_subnet: str = Field(default="192.168.1.0/24")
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

