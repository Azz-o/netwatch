# NetWatch Architecture

NetWatch is the first standalone service under the **Pi-NOC** platform. Its design enforces strict separation between discovery, availability monitoring, persistence, and presentation.

## Milestone 1 - Discovery Engine

### Pipeline Flow
1. **Subnet Validation (`app/discovery/subnet.py`)**: Enforces explicit IPv4 CIDR notation, rejects oversized prefixes (default minimum `/20`), blocks IANA non-scannable ranges (`0.0.0.0/8`, `127.0.0.0/8`, `224.0.0.0/4`, `240.0.0.0/4`), and restricts scans to RFC 1918 private blocks by default.
2. **Provider Abstraction (`app/discovery/base.py`)**: `DiscoveryService` depends only on `DiscoveryProvider.scan(network)`.
   - `SimulatedDiscoveryProvider`: Deterministic JSON fixture backend used for offline development (WSL 2, Windows, CI) and automated unit tests.
   - `ArpDiscoveryProvider`: Real Layer-2 Scapy ARP scanner (`Ether/ARP` broadcast via `srp`) offloaded to a worker thread via `asyncio.to_thread()` so synchronous socket I/O never blocks the async event loop.
3. **MAC-First Deduplication (`app/discovery/models.py`, `service.py`)**: All MAC addresses are normalized to lowercase colon format (`aa:bb:cc:dd:ee:ff`) and treated as the primary device identity across DHCP lease changes. Locally administered / randomized MACs (IEEE U/L bit `first_octet & 0x02`) are explicitly flagged.
4. **Concurrent Enrichment (`app/discovery/enrichment.py`)**:
   - **Vendor lookup**: Offline IEEE OUI lookup from `app/discovery/data/oui.json` (skipped for randomized MACs).
   - **Hostname resolution**: Async timeout-bounded reverse DNS (`socket.gethostbyaddr` wrapped in `asyncio.wait_for` + `asyncio.to_thread`) so unresponsive DNS servers cannot stall scans.

## Milestone 2 - Monitoring Engine

Discovery and monitoring are strictly decoupled: availability probing operates on an existing list of `MonitorTarget(mac_address, ip_address)` records without re-running Layer-2 ARP discovery.

### Components
1. **Probe Abstraction (`app/monitoring/base.py`)**: `MonitoringService` depends only on `ProbeProvider.probe(target)`.
   - `SimulatedProbeProvider` (`app/monitoring/simulated.py`): Supports scripted per-MAC latency, loss, outage, and recovery sequences for deterministic testing.
   - `IcmpProbeProvider` (`app/monitoring/icmp.py`): Native asynchronous ICMP Echo probing via `icmplib.async_ping`, avoiding per-ping subprocess or Scapy overhead.
2. **Hysteresis State Machine (`app/monitoring/state.py`)**: Keyed by normalized MAC address (`UNKNOWN`, `ONLINE`, `DEGRADED`, `OFFLINE`). Requires `offline_threshold` (default: 3) consecutive failed checks before transitioning a device to `OFFLINE` so transient Wi-Fi or ESP32 packet drops do not trigger false alerts. Flags reachable devices as `DEGRADED` when packet loss or average RTT crosses configurable thresholds.
3. **Bounded Concurrency & Scheduler (`app/monitoring/service.py`, `scheduler.py`)**:
   - `MonitoringService` bounds concurrent probes using `asyncio.Semaphore(max_concurrency)`.
   - `MonitoringScheduler` runs periodic cycles inside a managed `asyncio.Task` driven by an `asyncio.Event` stop signal for clean, orphan-free shutdown and transient error isolation.

## Milestone 3 - Persistence, Analytics, Events & REST API

### Database Layer (`app/database/`)
- **SQLite WAL Mode**: `create_db_engine()` configures `PRAGMA journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`, and `busy_timeout=5000` on every connection so background monitoring writes do not block concurrent API reads.
- **Schema**: `devices` (PK: `mac_address`), `check_results` (time-series probes with `CASCADE` delete), `events` (structured audit log with `SET NULL` on device deletion), and `settings` (key-value runtime configuration).

### Events & Analytics (`app/events/`, `app/analytics/`)
- `EventManager` records typed events (`device_discovered`, `device_ip_changed`, `device_online`, `device_degraded`, `device_offline`, `monitoring_error`) with severities (`info`, `warning`, `critical`).
- `AnalyticsService` computes network overview KPIs, worst-first device availability rankings, and chronological latency time-series for charting.

### FastAPI REST Layer (`app/api/`, `app/main.py`)
- `create_app()` manages `NetWatchRuntime` and `MonitoringScheduler` via FastAPI `lifespan`, offloading scheduler SQLite I/O through `asyncio.to_thread()`.
- Full OpenAPI documentation is served automatically at `/docs`.

### Deployment Networking Constraint
Layer-2 ARP discovery and raw ICMP probing cannot reach the physical LAN through standard Docker bridge NAT. On bare-metal Linux or Raspberry Pi, run the container with:
- `network_mode: host`
- Linux capability `CAP_NET_RAW` (avoiding full `privileged: true`)

