import argparse
import asyncio
import sys
from pathlib import Path

from app.core.config import DiscoveryConfig
from app.discovery.arp import ArpDiscoveryProvider, ArpScanPermissionError
from app.discovery.base import DiscoveryProvider
from app.discovery.service import DiscoveryService
from app.discovery.simulated import SimulatedDiscoveryProvider
from app.discovery.subnet import InvalidSubnetError

DEFAULT_FIXTURE = Path("tests/fixtures/simulated_lan.json")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="NetWatch Milestone 1 - Discovery Engine CLI runner"
    )
    parser.add_argument(
        "--subnet",
        default="192.168.1.0/24",
        help="Target IPv4 subnet in CIDR notation (default: 192.168.1.0/24)",
    )
    parser.add_argument(
        "--mode",
        choices=("simulated", "arp"),
        default="simulated",
        help="Discovery provider backend (default: simulated)",
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=DEFAULT_FIXTURE,
        help="Path to JSON fixture file when --mode=simulated",
    )
    parser.add_argument(
        "--interface",
        default=None,
        help="Network interface name for --mode=arp (e.g., eth0, wlan0)",
    )
    parser.add_argument(
        "--no-rdns",
        action="store_true",
        help="Skip reverse DNS hostname lookups",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured ScanResult JSON instead of a formatted table",
    )
    return parser


async def _run(args: argparse.Namespace) -> int:
    config = DiscoveryConfig()
    provider: DiscoveryProvider

    if args.mode == "simulated":
        provider = SimulatedDiscoveryProvider.from_json_file(args.fixture)
    else:
        provider = ArpDiscoveryProvider(
            timeout_seconds=config.arp_timeout_seconds,
            retries=config.arp_retries,
            interface=args.interface,
        )

    service = DiscoveryService(provider=provider, config=config)

    try:
        result = await service.discover(
            subnet=args.subnet,
            resolve_hostnames=not args.no_rdns,
        )
    except (InvalidSubnetError, ArpScanPermissionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(result.model_dump_json(indent=2))
        return 0

    print(
        f"NetWatch Discovery [{result.provider}] | Subnet: {result.subnet} "
        f"| Found: {result.device_count} | Duration: {result.duration_ms} ms"
    )
    print("-" * 92)
    print(f"{'IP Address':<16} {'MAC Address':<19} {'Vendor':<30} {'Hostname':<18} {'Flags'}")
    print("-" * 92)
    for device in result.devices:
        vendor = device.vendor or ("Randomized MAC" if device.is_randomized_mac else "Unknown")
        hostname = device.hostname or "-"
        flags = "LAA/Rand" if device.is_randomized_mac else "-"
        print(
            f"{device.ip_address:<16} {device.mac_address:<19} "
            f"{vendor[:29]:<30} {hostname[:17]:<18} {flags}"
        )

    if result.errors:
        print("\nWarnings:")
        for err in result.errors:
            print(f"  - {err}")

    return 0


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()

