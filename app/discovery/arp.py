import asyncio
import errno
import ipaddress
from collections.abc import Callable
from typing import Any

from app.discovery.base import DiscoveryProvider
from app.discovery.models import RawDiscoveredHost

ArpSender = Callable[[str, float, int, str | None], list[tuple[Any, Any]]]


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


class ArpDiscoveryProvider(DiscoveryProvider):
    """Real Layer-2 ARP discovery provider backed by Scapy."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 2.0,
        retries: int = 1,
        interface: str | None = None,
        arp_sender: ArpSender | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._retries = retries
        self._interface = interface
        self._arp_sender = arp_sender or _scapy_arp_send

    @property
    def name(self) -> str:
        return "arp"

    def _scan_sync(self, cidr: str) -> list[RawDiscoveredHost]:
        try:
            answered = self._arp_sender(
                cidr,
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

        return hosts

    async def scan(self, network: ipaddress.IPv4Network) -> list[RawDiscoveredHost]:
        return await asyncio.to_thread(self._scan_sync, str(network))

