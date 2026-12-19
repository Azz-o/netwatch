import argparse
import asyncio
import json
from pathlib import Path

from app.core.config import MonitoringConfig
from app.monitoring.base import ProbeProvider
from app.monitoring.icmp import IcmpProbeProvider
from app.monitoring.models import MonitorTarget
from app.monitoring.scheduler import MonitoringScheduler
from app.monitoring.service import MonitoringCycleResult, MonitoringService
from app.monitoring.simulated import SimulatedOutcome, SimulatedProbeProvider

DEFAULT_FIXTURE = Path("tests/fixtures/simulated_lan.json")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="NetWatch Milestone 2 - Monitoring Engine CLI runner"
    )
    parser.add_argument(
        "--mode",
        choices=("simulated", "icmp"),
        default="simulated",
        help="Probe backend (default: simulated)",
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=DEFAULT_FIXTURE,
        help="JSON fixture providing target IPs and MACs",
    )
    parser.add_argument(
        "--cycles",
        type=int,
        default=6,
        help="Number of monitoring cycles to execute (default: 6)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=0.25,
        help="Seconds between cycles (default: 0.25)",
    )
    parser.add_argument(
        "--demo-outage",
        action="store_true",
        help="Simulate Raspberry Pi (192.168.1.20) going offline and recovering in simulated mode",
    )
    return parser


def _load_targets(path: Path) -> list[MonitorTarget]:
    raw_items = json.loads(path.read_text(encoding="utf-8"))
    return [
        MonitorTarget(mac_address=item["mac_address"], ip_address=item["ip_address"])
        for item in raw_items
        if str(item["ip_address"]).startswith("192.168.1.")
    ]


async def _run(args: argparse.Namespace) -> int:
    targets = _load_targets(args.fixture)
    config = MonitoringConfig(interval_seconds=args.interval, offline_threshold=3)

    provider: ProbeProvider
    if args.mode == "simulated":
        scripts: dict[str, list[SimulatedOutcome]] = {}
        if args.demo_outage:
            # Raspberry Pi: online -> 3 misses (offline) -> degraded -> online
            scripts["dc:a6:32:40:00:20"] = [
                SimulatedOutcome(is_reachable=True, avg_rtt_ms=2.1),
                SimulatedOutcome(is_reachable=False),
                SimulatedOutcome(is_reachable=False),
                SimulatedOutcome(is_reachable=False),
                SimulatedOutcome(is_reachable=True, avg_rtt_ms=190.0),
                SimulatedOutcome(is_reachable=True, avg_rtt_ms=2.4),
            ]
            # ESP32: drops a single packet (should NOT flap offline!)
            scripts["24:0a:c4:50:00:31"] = [
                SimulatedOutcome(is_reachable=True, avg_rtt_ms=6.5),
                SimulatedOutcome(is_reachable=False),
                SimulatedOutcome(is_reachable=True, avg_rtt_ms=6.8),
            ]
        provider = SimulatedProbeProvider(scripts=scripts)
    else:
        provider = IcmpProbeProvider(
            ping_count=config.ping_count,
            timeout_seconds=config.ping_timeout_seconds,
        )

    service = MonitoringService(provider=provider, config=config)
    done_event = asyncio.Event()
    cycle_counter = 0

    def handle_cycle(result: MonitoringCycleResult) -> None:
        nonlocal cycle_counter
        cycle_counter += 1
        print(
            f"[Cycle {cycle_counter}/{args.cycles}] checked={result.checked_count} "
            f"online={result.online_count} degraded={result.degraded_count} "
            f"offline={result.offline_count} duration={result.duration_ms}ms"
        )
        for event in result.transitions:
            print(
                f"  -> EVENT {event.ip_address} ({event.mac_address}): "
                f"{event.previous_status.value} -> {event.new_status.value} | {event.reason}"
            )
        if cycle_counter >= args.cycles:
            done_event.set()

    scheduler = MonitoringScheduler(
        service=service,
        target_supplier=lambda: targets,
        interval_seconds=args.interval,
        on_cycle=handle_cycle,
    )

    async with scheduler:
        await done_event.wait()

    print("\nFinal Device Availability Summary:")
    print("-" * 86)
    print(f"{'IP Address':<16} {'MAC Address':<19} {'Status':<10} {'Avail %':<10} {'Last RTT'}")
    print("-" * 86)
    for state in service.tracker.all_states():
        avail = f"{state.availability_pct:.1f}%" if state.availability_pct is not None else "-"
        rtt = f"{state.last_rtt_ms:.1f} ms" if state.last_rtt_ms is not None else "-"
        print(
            f"{state.ip_address:<16} {state.mac_address:<19} "
            f"{state.status.value:<10} {avail:<10} {rtt}"
        )
    return 0


def main() -> None:
    args = build_parser().parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()

