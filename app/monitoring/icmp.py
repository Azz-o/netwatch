import asyncio
import errno
import time
from collections.abc import Awaitable, Callable
from typing import Any

from icmplib import ICMPLibError, SocketPermissionError, async_ping
from scapy.layers.l2 import ARP, Ether
from scapy.sendrecv import srp

from app.monitoring.base import ProbeProvider
from app.monitoring.models import MonitorTarget, ProbeMethod, ProbeResult

PingRunner = Callable[[str, int, float, bool], Awaitable[Any]]
ArpProbeRunner = Callable[[str, float, str | None], Awaitable[float | None]]


class IcmpProbePermissionError(PermissionError):
    """Raised when ICMP raw sockets are denied due to missing CAP_NET_RAW privileges."""


async def _default_ping_runner(
    ip_address: str,
    count: int,
    timeout_seconds: float,
    privileged: bool,
) -> Any:
    return await async_ping(
        ip_address,
        count=count,
        interval=0.2,
        timeout=timeout_seconds,
        privileged=privileged,
    )


def _send_arp_probe_sync(
    ip_address: str,
    timeout_seconds: float,
    interface: str | None,
) -> float | None:
    packet = Ether(dst="ff:ff:ff:ff:ff:ff") / ARP(pdst=ip_address)
    kwargs: dict[str, Any] = {
        "timeout": timeout_seconds,
        "retry": 0,
        "verbose": False,
    }
    if interface:
        kwargs["iface"] = interface

    started = time.perf_counter()
    answered, _ = srp(packet, **kwargs)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if answered:
        return round(max(elapsed_ms, 0.05), 2)
    return None


async def _default_arp_probe_runner(
    ip_address: str,
    timeout_seconds: float,
    interface: str | None,
) -> float | None:
    return await asyncio.to_thread(
        _send_arp_probe_sync,
        ip_address,
        timeout_seconds,
        interface,
    )


class IcmpProbeProvider(ProbeProvider):
    """Native asynchronous ICMP Echo probe provider with optional Layer-2 ARP fallback."""

    def __init__(
        self,
        *,
        ping_count: int = 3,
        timeout_seconds: float = 1.0,
        privileged: bool = True,
        arp_fallback: bool = False,
        interface: str | None = None,
        ping_runner: PingRunner | None = None,
        arp_probe_runner: ArpProbeRunner | None = None,
    ) -> None:
        self._ping_count = ping_count
        self._timeout_seconds = timeout_seconds
        self._privileged = privileged
        self._arp_fallback = arp_fallback
        self._interface = interface
        self._ping_runner = ping_runner or _default_ping_runner
        self._arp_probe_runner = arp_probe_runner or _default_arp_probe_runner
        self._arp_semaphore = asyncio.Semaphore(4)

    @property
    def name(self) -> str:
        return "icmp+arp" if self._arp_fallback else "icmp"

    async def _probe_arp_fallback(self, ip_address: str) -> float | None:
        async with self._arp_semaphore:
            try:
                return await self._arp_probe_runner(
                    ip_address,
                    self._timeout_seconds,
                    self._interface,
                )
            except (OSError, RuntimeError, ValueError):
                return None

    async def probe(self, target: MonitorTarget) -> ProbeResult:
        try:
            host = await self._ping_runner(
                target.ip_address,
                self._ping_count,
                self._timeout_seconds,
                self._privileged,
            )
        except SocketPermissionError as exc:
            raise IcmpProbePermissionError(
                "ICMP probing requires CAP_NET_RAW or root privileges "
                "(or unprivileged ping_group_range)."
            ) from exc
        except PermissionError as exc:
            raise IcmpProbePermissionError(
                "ICMP probing requires CAP_NET_RAW or root privileges."
            ) from exc
        except OSError as exc:
            if exc.errno in (errno.EPERM, errno.EACCES):
                raise IcmpProbePermissionError(
                    "ICMP probing requires CAP_NET_RAW or root privileges."
                ) from exc
            return ProbeResult(
                target_mac=target.mac_address,
                target_ip=target.ip_address,
                is_reachable=False,
                probe_method=ProbeMethod.ICMP,
                packets_sent=self._ping_count,
                packets_received=0,
                packet_loss_pct=100.0,
                error=str(exc),
            )
        except ICMPLibError as exc:
            return ProbeResult(
                target_mac=target.mac_address,
                target_ip=target.ip_address,
                is_reachable=False,
                probe_method=ProbeMethod.ICMP,
                packets_sent=self._ping_count,
                packets_received=0,
                packet_loss_pct=100.0,
                error=str(exc),
            )

        is_reachable = bool(host.is_alive)
        if not is_reachable and self._arp_fallback:
            arp_rtt_ms = await self._probe_arp_fallback(target.ip_address)
            if arp_rtt_ms is not None:
                return ProbeResult(
                    target_mac=target.mac_address,
                    target_ip=target.ip_address,
                    is_reachable=True,
                    probe_method=ProbeMethod.ARP,
                    packets_sent=1,
                    packets_received=1,
                    packet_loss_pct=0.0,
                    min_rtt_ms=arp_rtt_ms,
                    avg_rtt_ms=arp_rtt_ms,
                    max_rtt_ms=arp_rtt_ms,
                )

        packets_sent = max(int(host.packets_sent), 1)
        packets_received = max(int(host.packets_received), 0)
        # icmplib reports packet_loss as a ratio in [0.0, 1.0]
        raw_loss = float(host.packet_loss)
        loss_pct = round(min(max(raw_loss * 100.0, 0.0), 100.0), 2)

        return ProbeResult(
            target_mac=target.mac_address,
            target_ip=target.ip_address,
            is_reachable=is_reachable,
            probe_method=ProbeMethod.ICMP,
            packets_sent=packets_sent,
            packets_received=packets_received,
            packet_loss_pct=loss_pct,
            min_rtt_ms=round(float(host.min_rtt), 2) if is_reachable else None,
            avg_rtt_ms=round(float(host.avg_rtt), 2) if is_reachable else None,
            max_rtt_ms=round(float(host.max_rtt), 2) if is_reachable else None,
        )

