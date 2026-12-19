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
