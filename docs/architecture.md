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

### Deployment Networking Constraint
Layer-2 ARP frames cannot traverse Docker bridge NAT. When running `ArpDiscoveryProvider` inside Docker on bare-metal Linux or Raspberry Pi, the container requires:
- `network_mode: host`
- Linux capability `CAP_NET_RAW` (avoiding full `privileged: true`)

