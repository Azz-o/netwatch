import errno
import ipaddress
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.discovery.arp import ArpDiscoveryProvider, ArpScanPermissionError
from app.discovery.base import DiscoveryProvider
from app.discovery.enrichment import DeviceEnricher
from app.discovery.models import RawDiscoveredHost
from app.discovery.service import DiscoveryService
from app.discovery.simulated import SimulatedDiscoveryProvider
from app.discovery.subnet import InvalidSubnetError, validate_subnet

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "simulated_lan.json"


class _SpyProvider(DiscoveryProvider):
    def __init__(self, hosts: list[RawDiscoveredHost]) -> None:
        self._hosts = hosts
        self.called = False

    @property
    def name(self) -> str:
        return "spy"

    async def scan(self, network: ipaddress.IPv4Network) -> list[RawDiscoveredHost]:
        self.called = True
        return list(self._hosts)


class TestDiscoveryService:
    async def test_discovers_and_enriches_simulated_lan(self) -> None:
        provider = SimulatedDiscoveryProvider.from_json_file(FIXTURE_PATH)
        fake_dns = {
            "192.168.1.1": "router.lan",
            "192.168.1.20": "pi-noc.lan",
        }

        async def resolver(ip: str) -> str | None:
            return fake_dns.get(ip)

        service = DiscoveryService(
            provider=provider,
            enricher=DeviceEnricher(hostname_resolver=resolver),
        )
        result = await service.discover("192.168.1.0/24")

        assert result.provider == "simulated"
        assert result.subnet == "192.168.1.0/24"
        assert result.device_count == 7
        assert result.errors == []

        # Verified sorted numerically by IPv4 address (not lexicographically)
        ips = [d.ip_address for d in result.devices]
        assert ips == [
            "192.168.1.1",
            "192.168.1.2",
            "192.168.1.10",
            "192.168.1.20",
            "192.168.1.31",
            "192.168.1.32",
            "192.168.1.85",
        ]

        by_ip = {d.ip_address: d for d in result.devices}
        assert by_ip["192.168.1.1"].vendor == "TP-Link Technologies"
        assert by_ip["192.168.1.1"].hostname == "router.lan"
        assert by_ip["192.168.1.20"].vendor == "Raspberry Pi Trading Ltd"
        assert by_ip["192.168.1.31"].vendor == "Espressif Inc."
        assert by_ip["192.168.1.85"].is_randomized_mac is True
        assert by_ip["192.168.1.85"].vendor is None

    async def test_deduplicates_duplicate_mac_addresses(self) -> None:
        hosts = [
            RawDiscoveredHost(ip_address="192.168.1.40", mac_address="DC:A6:32:AA:BB:CC"),
            RawDiscoveredHost(ip_address="192.168.1.41", mac_address="dc-a6-32-aa-bb-cc"),
        ]
        service = DiscoveryService(provider=_SpyProvider(hosts))
        result = await service.discover("192.168.1.0/24", resolve_hostnames=False)

        assert result.device_count == 1
        assert result.devices[0].mac_address == "dc:a6:32:aa:bb:cc"
        assert result.devices[0].ip_address == "192.168.1.41"

    async def test_skips_rdns_when_disabled(self) -> None:
        resolver_called = False

        async def resolver(_ip: str) -> str | None:
            nonlocal resolver_called
            resolver_called = True
            return "should-not-run"

        provider = SimulatedDiscoveryProvider.from_json_file(FIXTURE_PATH)
        service = DiscoveryService(
            provider=provider,
            enricher=DeviceEnricher(hostname_resolver=resolver),
        )
        result = await service.discover("192.168.1.0/24", resolve_hostnames=False)

        assert resolver_called is False
        assert all(d.hostname is None for d in result.devices)

    async def test_captures_hostname_resolver_errors_without_failing_scan(self) -> None:
        async def flaky_resolver(ip: str) -> str | None:
            if ip == "192.168.1.20":
                raise RuntimeError("DNS server refused query")
            return f"host-{ip.split('.')[-1]}.lan"

        provider = SimulatedDiscoveryProvider.from_json_file(FIXTURE_PATH)
        service = DiscoveryService(
            provider=provider,
            enricher=DeviceEnricher(hostname_resolver=flaky_resolver),
        )
        result = await service.discover("192.168.1.0/24")

        assert result.device_count == 7
        assert len(result.errors) == 1
        assert "192.168.1.20" in result.errors[0]

    async def test_rejects_invalid_subnet_before_calling_provider(self) -> None:
        spy = _SpyProvider([])
        service = DiscoveryService(provider=spy)

        with pytest.raises(InvalidSubnetError):
            await service.discover("10.0.0.0/8")

        assert spy.called is False


class TestArpDiscoveryProvider:
    async def test_parses_scapy_answered_packets(self) -> None:
        def fake_sender(
            cidr: str, timeout: float, retries: int, iface: str | None
        ) -> list[tuple[Any, Any]]:
            assert cidr == "192.168.1.0/24"
            assert timeout == 1.5
            assert retries == 2
            assert iface == "eth0"
            sent = SimpleNamespace(sent_time=100.0)
            recv = SimpleNamespace(psrc="192.168.1.20", hwsrc="DC:A6:32:40:00:20", time=100.0042)
            return [(sent, recv)]

        provider = ArpDiscoveryProvider(
            timeout_seconds=1.5,
            retries=2,
            interface="eth0",
            arp_sender=fake_sender,
        )
        assert provider.name == "arp"

        hosts = await provider.scan(validate_subnet("192.168.1.0/24"))
        assert len(hosts) == 1
        assert hosts[0].ip_address == "192.168.1.20"
        assert hosts[0].mac_address == "dc:a6:32:40:00:20"
        assert hosts[0].interface == "eth0"
        assert hosts[0].response_time_ms == 4.2

    @pytest.mark.parametrize(
        "exc",
        [PermissionError("Operation not permitted"), OSError(errno.EPERM, "Not permitted")],
    )
    async def test_raises_permission_error_when_lacking_net_raw(self, exc: Exception) -> None:
        def failing_sender(*_args: Any) -> list[tuple[Any, Any]]:
            raise exc

        provider = ArpDiscoveryProvider(arp_sender=failing_sender)
        with pytest.raises(ArpScanPermissionError, match="CAP_NET_RAW"):
            await provider.scan(validate_subnet("192.168.1.0/24"))

