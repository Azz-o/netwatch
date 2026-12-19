import ipaddress

_RFC1918_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

_RESERVED_NON_SCANNABLE = (
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("224.0.0.0/4"),
    ipaddress.IPv4Network("240.0.0.0/4"),
)


class InvalidSubnetError(ValueError):
    """Raised when a target CIDR string is malformed or violates scan safety bounds."""


def validate_subnet(
    cidr: str,
    *,
    min_prefix_length: int = 20,
    allow_public: bool = False,
) -> ipaddress.IPv4Network:
    """Parse and validate an IPv4 CIDR subnet for Layer-2 discovery."""
    cleaned = cidr.strip()
    if "/" not in cleaned:
        raise InvalidSubnetError(
            f"Subnet '{cidr}' must include an explicit CIDR prefix (e.g., '192.168.1.0/24')."
        )

    try:
        parsed = ipaddress.ip_network(cleaned, strict=False)
    except ValueError as exc:
        raise InvalidSubnetError(f"Invalid CIDR notation '{cidr}': {exc}") from exc

    if not isinstance(parsed, ipaddress.IPv4Network):
        raise InvalidSubnetError(
            f"Only IPv4 subnets are supported for ARP discovery (got '{cidr}')."
        )

    if parsed.prefixlen < min_prefix_length:
        raise InvalidSubnetError(
            f"Subnet '{parsed}' is too large (prefix /{parsed.prefixlen} < /{min_prefix_length})."
        )

    if any(parsed.overlaps(block) for block in _RESERVED_NON_SCANNABLE):
        raise InvalidSubnetError(
            f"Subnet '{parsed}' falls within a reserved non-scannable IPv4 range."
        )

    if not allow_public and not any(parsed.subnet_of(net) for net in _RFC1918_NETWORKS):
        raise InvalidSubnetError(
            f"Subnet '{parsed}' is not a private RFC 1918 IPv4 range. "
            "Enable allow_public_subnets only if intentionally scanning outside RFC 1918."
        )

    return parsed


def usable_host_count(network: ipaddress.IPv4Network) -> int:
    """Return the number of usable host addresses in an IPv4 subnet."""
    if network.prefixlen == 32:
        return 1
    if network.prefixlen == 31:
        return 2
    return network.num_addresses - 2

