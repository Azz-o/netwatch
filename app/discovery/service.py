import asyncio
import ipaddress
from datetime import UTC, datetime

from app.core.config import DiscoveryConfig
from app.discovery.base import DiscoveryProvider
from app.discovery.enrichment import DeviceEnricher
from app.discovery.models import DiscoveredDevice, RawDiscoveredHost, ScanResult
from app.discovery.subnet import validate_subnet


class DiscoveryService:
    """High-level network discovery pipeline independent of any single backend provider."""

    def __init__(
        self,
        provider: DiscoveryProvider,
        enricher: DeviceEnricher | None = None,
        config: DiscoveryConfig | None = None,
    ) -> None:
        self._provider = provider
        self._config = config or DiscoveryConfig()
        self._enricher = enricher or DeviceEnricher(
            rdns_timeout_seconds=self._config.rdns_timeout_seconds
        )

    async def _enrich_host(
        self,
        host: RawDiscoveredHost,
        *,
        resolve_hostnames: bool,
        errors: list[str],
    ) -> DiscoveredDevice:
        vendor = self._enricher.resolve_vendor(host.mac_address)
        hostname: str | None = None
        if resolve_hostnames:
            try:
                hostname = await self._enricher.resolve_hostname(host.ip_address)
            except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                errors.append(f"Hostname lookup failed for {host.ip_address}: {exc}")

        return DiscoveredDevice(
            mac_address=host.mac_address,
            ip_address=host.ip_address,
            hostname=hostname,
            vendor=vendor,
            discovered_at=datetime.now(UTC),
            source=self._provider.name,
        )

    async def discover(
        self,
        subnet: str | None = None,
        *,
        resolve_hostnames: bool = True,
    ) -> ScanResult:
        target_cidr = subnet or self._config.default_subnet
        network = validate_subnet(
            target_cidr,
            min_prefix_length=self._config.min_prefix_length,
            allow_public=self._config.allow_public_subnets,
        )

        started_at = datetime.now(UTC)
        raw_hosts = await self._provider.scan(network)

        # MAC-first deduplication: if a device replies twice in one scan, keep the latest hit.
        deduped_by_mac: dict[str, RawDiscoveredHost] = {}
        for host in raw_hosts:
            deduped_by_mac[host.mac_address] = host

        errors: list[str] = []
        enriched_devices = await asyncio.gather(
            *(
                self._enrich_host(
                    host,
                    resolve_hostnames=resolve_hostnames,
                    errors=errors,
                )
                for host in deduped_by_mac.values()
            )
        )

        sorted_devices = sorted(
            enriched_devices,
            key=lambda device: ipaddress.IPv4Address(device.ip_address),
        )
        completed_at = datetime.now(UTC)

        return ScanResult(
            subnet=str(network),
            provider=self._provider.name,
            started_at=started_at,
            completed_at=completed_at,
            devices=sorted_devices,
            errors=errors,
        )

