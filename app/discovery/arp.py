import asyncio
import errno
import ipaddress
from collections.abc import Callable
from typing import Any

from app.discovery.base import DiscoveryProvider
from app.discovery.models import RawDiscoveredHost

ArpSender = Callable[[str, float, int, str | None], list[tuple[Any, Any]]]
LocalHostResolver = Callable[
    [ipaddress.IPv4Network, str | None],
    RawDiscoveredHost | None,
]


class ArpScanPermissionError(PermissionError):
    """Raised when the process lacks CAP_NET_RAW or root privileges for Layer-2 ARP."""


def _scapy_arp_send(
    cidr: str,
    timeout_seconds: float,
    retries: int,
    interface: str | None,
) -> list[tuple[Any, Any]]:
    from scapy.layers.l2 import ARP, Ether
    from scapy.sendrecv import srp

    packet = Ether(dst="ff:ff:ff:ff:ff:ff") / ARP(pdst=cidr)
    kwargs: dict[str, Any] = {
        "timeout": timeout_seconds,
        "retry": retries,
        "verbose": False,
    }
    if interface:
        kwargs["iface"] = interface

    answered, _unanswered = srp(packet, **kwargs)
    return list(answered)


def _default_local_host_resolver(
    network: ipaddress.IPv4Network,
    interface: str | None,
) -> RawDiscoveredHost | None:
    """Resolve the scanning host's own IPv4/MAC if an interface belongs to the target subnet."""
    from scapy.arch import get_if_addr, get_if_hwaddr, get_if_list

    candidates = [interface] if interface else list(get_if_list())
    for iface in candidates:
        if not iface or iface == "lo":
            continue
        try:
            ip_str = get_if_addr(iface)
            mac_str = get_if_hwaddr(iface)
            ip_obj = ipaddress.IPv4Address(ip_str)
        except (OSError, RuntimeError, ValueError):
            continue

        if ip_obj.is_unspecified or ip_obj.is_loopback or ip_obj not in network:
            continue
        if not mac_str or mac_str.lower() == "00:00:00:00:00:00":
            continue

        return RawDiscoveredHost(
            ip_address=str(ip_obj),
            mac_address=mac_str,
            interface=iface,
            response_time_ms=0.0,
        )

    return None


class ArpDiscoveryProvider(DiscoveryProvider):
    """Real Layer-2 ARP discovery provider backed by Scapy."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 2.0,
        retries: int = 1,
        interface: str | None = None,
        include_self: bool | None = None,
        arp_sender: ArpSender | None = None,
        local_host_resolver: LocalHostResolver | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._retries = retries
        self._interface = interface
        self._arp_sender = arp_sender or _scapy_arp_send
        self._local_host_resolver = local_host_resolver or _default_local_host_resolver
        # Enable local-host inclusion by default for real scans; stay isolated for pure mock tests
        self._include_self = (
            (arp_sender is None or local_host_resolver is not None)
            if include_self is None
            else include_self
        )

    @property
    def name(self) -> str:
        return "arp"

    def _scan_sync(self, network: ipaddress.IPv4Network) -> list[RawDiscoveredHost]:
        try:
            answered = self._arp_sender(
                str(network),
                self._timeout_seconds,
                self._retries,
                self._interface,
            )
        except PermissionError as exc:
            raise ArpScanPermissionError(
                "ARP discovery requires CAP_NET_RAW or root privileges on Linux."
            ) from exc
        except OSError as exc:
            if exc.errno in (errno.EPERM, errno.EACCES):
                raise ArpScanPermissionError(
                    "ARP discovery requires CAP_NET_RAW or root privileges on Linux."
                ) from exc
            raise

        hosts: list[RawDiscoveredHost] = []
        for sent, received in answered:
            sent_time = getattr(sent, "sent_time", None)
            recv_time = getattr(received, "time", None)
            response_ms: float | None = None
            if isinstance(sent_time, (int, float)) and isinstance(recv_time, (int, float)):
                response_ms = round(max((recv_time - sent_time) * 1000.0, 0.0), 2)

            hosts.append(
                RawDiscoveredHost(
                    ip_address=str(received.psrc),
                    mac_address=str(received.hwsrc),
                    interface=self._interface,
                    response_time_ms=response_ms,
                )
            )

        if self._include_self:
            local_host = self._local_host_resolver(network, self._interface)
            if local_host is not None:
                seen_macs = {host.mac_address for host in hosts}
                if local_host.mac_address not in seen_macs:
                    hosts.append(local_host)

        return hosts

    async def scan(self, network: ipaddress.IPv4Network) -> list[RawDiscoveredHost]:
        return await asyncio.to_thread(self._scan_sync, network)

