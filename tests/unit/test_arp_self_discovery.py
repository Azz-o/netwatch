import ipaddress
from types import SimpleNamespace

from app.discovery.arp import ArpDiscoveryProvider
from app.discovery.models import RawDiscoveredHost


def _fake_arp_reply(ip: str, mac: str) -> tuple[SimpleNamespace, SimpleNamespace]:
    return (
        SimpleNamespace(sent_time=100.0),
        SimpleNamespace(time=100.002, psrc=ip, hwsrc=mac),
    )


class TestArpSelfDiscovery:
    async def test_includes_local_host_when_in_scanned_subnet(self) -> None:
        network = ipaddress.IPv4Network("192.168.1.0/24")

        def fake_sender(*_args: object) -> list[tuple[SimpleNamespace, SimpleNamespace]]:
            return [_fake_arp_reply("192.168.1.1", "50:c7:bf:10:00:01")]

        def fake_local_host(
            net: ipaddress.IPv4Network,
            iface: str | None,
        ) -> RawDiscoveredHost | None:
            assert net == network
            assert iface == "eth0"
            return RawDiscoveredHost(
                ip_address="192.168.1.135",
                mac_address="d8:3a:dd:00:00:01",
                interface=iface,
                response_time_ms=0.0,
            )

        provider = ArpDiscoveryProvider(
            interface="eth0",
            arp_sender=fake_sender,
            local_host_resolver=fake_local_host,
        )
        hosts = await provider.scan(network)

        assert len(hosts) == 2
        macs = {host.mac_address for host in hosts}
        assert macs == {"50:c7:bf:10:00:01", "d8:3a:dd:00:00:01"}

    async def test_deduplicates_local_host_if_already_in_arp_replies(self) -> None:
        network = ipaddress.IPv4Network("192.168.1.0/24")

        def fake_sender(*_args: object) -> list[tuple[SimpleNamespace, SimpleNamespace]]:
            return [_fake_arp_reply("192.168.1.135", "D8:3A:DD:00:00:01")]

        def fake_local_host(
            _net: ipaddress.IPv4Network,
            _iface: str | None,
        ) -> RawDiscoveredHost | None:
            return RawDiscoveredHost(
                ip_address="192.168.1.135",
                mac_address="d8:3a:dd:00:00:01",
                response_time_ms=0.0,
            )

        provider = ArpDiscoveryProvider(
            arp_sender=fake_sender,
            local_host_resolver=fake_local_host,
        )
        hosts = await provider.scan(network)

        assert len(hosts) == 1
        assert hosts[0].mac_address == "d8:3a:dd:00:00:01"

    async def test_respects_include_self_false(self) -> None:
        network = ipaddress.IPv4Network("192.168.1.0/24")

        def fake_sender(*_args: object) -> list[tuple[SimpleNamespace, SimpleNamespace]]:
            return [_fake_arp_reply("192.168.1.1", "50:c7:bf:10:00:01")]

        def should_not_be_called(*_args: object) -> RawDiscoveredHost | None:
            raise AssertionError("local_host_resolver should not run when include_self=False")

        provider = ArpDiscoveryProvider(
            include_self=False,
            arp_sender=fake_sender,
            local_host_resolver=should_not_be_called,
        )
        hosts = await provider.scan(network)

        assert len(hosts) == 1
        assert hosts[0].ip_address == "192.168.1.1"

