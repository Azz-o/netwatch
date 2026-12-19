import asyncio
from pathlib import Path

import pytest

from app.discovery.enrichment import DeviceEnricher, OuiLookup, reverse_dns_lookup
from app.discovery.simulated import SimulatedDiscoveryProvider
from app.discovery.subnet import validate_subnet

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "simulated_lan.json"


class TestOuiLookup:
    def test_resolves_known_vendors(self) -> None:
        oui = OuiLookup.from_file()
        assert oui.lookup("DC:A6:32:11:22:33") == "Raspberry Pi Trading Ltd"
        assert oui.lookup("24-0A-C4-AA-BB-CC") == "Espressif Inc."
        assert oui.lookup("001b.d500.0001") == "Cisco Systems, Inc"

    def test_returns_none_for_unknown_vendor(self) -> None:
        oui = OuiLookup.from_file()
        assert oui.lookup("00:00:5e:00:01:01") is None

    def test_skips_locally_administered_mac(self) -> None:
        oui = OuiLookup({"da:a1:19": "Should Not Match"})
        assert oui.lookup("da:a1:19:88:77:66") is None


class TestDeviceEnricher:
    async def test_custom_hostname_resolver(self) -> None:
        fake_dns = {"192.168.1.20": "pi-noc.local"}

        async def resolver(ip: str) -> str | None:
            return fake_dns.get(ip)

        enricher = DeviceEnricher(hostname_resolver=resolver)
        assert await enricher.resolve_hostname("192.168.1.20") == "pi-noc.local"
        assert await enricher.resolve_hostname("192.168.1.99") is None

    async def test_reverse_dns_timeout_returns_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def slow_lookup(_ip: str) -> tuple[str, list[str], list[str]]:
            import time

            time.sleep(0.3)
            return ("slow.local", [], [])

        monkeypatch.setattr("socket.gethostbyaddr", slow_lookup)
        result = await reverse_dns_lookup("192.168.1.50", timeout_seconds=0.05)
        assert result is None
        await asyncio.sleep(0)


class TestSimulatedDiscoveryProvider:
    async def test_filters_hosts_to_requested_subnet(self) -> None:
        provider = SimulatedDiscoveryProvider.from_json_file(FIXTURE_PATH)
        assert provider.name == "simulated"

        lan_hits = await provider.scan(validate_subnet("192.168.1.0/24"))
        assert len(lan_hits) == 7
        assert all(h.ip_address.startswith("192.168.1.") for h in lan_hits)

        other_vlan_hits = await provider.scan(validate_subnet("10.0.50.0/24"))
        assert len(other_vlan_hits) == 1
        assert other_vlan_hits[0].ip_address == "10.0.50.10"

    async def test_returns_empty_list_when_no_hosts_match(self) -> None:
        provider = SimulatedDiscoveryProvider.from_json_file(FIXTURE_PATH)
        hits = await provider.scan(validate_subnet("172.16.10.0/24"))
        assert hits == []

