# NetWatch

![CI](https://github.com/Azz-o/netwatch/actions/workflows/ci.yml/badge.svg)
![Release](https://img.shields.io/badge/release-v1.1.0-d94646)
![Python](https://img.shields.io/badge/python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688)
![Docker](https://img.shields.io/badge/docker-multi--stage%20%7C%20ARM64-2496ED)

**NetWatch** is a self-hosted network discovery, availability monitoring, analytics, and event management platform built in Python. It is **Project 01** of the **Pi-NOC** infrastructure monitoring suite.

Rather than wrapping existing monitoring tools, NetWatch implements its Layer-2 discovery, asynchronous ICMP + ARP fallback probing, anti-flapping hysteresis state machine, and SQLite WAL persistence layers directly from scratch.

---

## Key Capabilities

* **Hybrid Network Discovery (`app/discovery/`)**
  * Layer-2 ARP discovery via Scapy (`ArpDiscoveryProvider`, offloaded through `asyncio.to_thread`) with automatic **local host self-discovery** so the Raspberry Pi node registers itself on the LAN, alongside a deterministic `SimulatedDiscoveryProvider` for offline development and CI.
  * Strict IPv4 CIDR validation blocking oversized prefixes, IANA reserved blocks, and non-RFC 1918 ranges by default.
  * MAC-first device identity across DHCP lease changes, locally administered/randomized MAC detection (IEEE U/L bit), offline IEEE OUI vendor lookup with a built-in registry updater (`scripts/update_oui.py`), and timeout-bounded reverse DNS.
* **Asynchronous Availability Monitoring (`app/monitoring/`)**
  * Decoupled from discovery; concurrently probes targets via `icmplib` (`IcmpProbeProvider`) or scripted fixtures (`SimulatedProbeProvider`) with bounded `asyncio.Semaphore` concurrency.
  * **Layer-2 ARP Fallback (`NETWATCH_ARP_FALLBACK=true`)**: Automatically falls back to a semaphore-bounded ARP probe when a LAN host drops ICMP Echo requests behind a host firewall (such as Windows Firewall).
  * Hysteresis state machine (`online`, `degraded`, `offline`) prevents false alerts from single dropped packets on sleeping phones or IoT/ESP32 devices.
* **Persistence, Analytics & Events (`app/database/`, `app/analytics/`, `app/events/`)**
  * SQLite configured in **WAL mode** (`journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000ms`) for concurrent background writes and dashboard reads without lock errors.
  * Structured event audit trail covering new devices, IP changes, latency/packet-loss degradation, outages, and recoveries.
  * Worst-availability device rankings and chronological latency trends.
* **REST API & Web Dashboard (`app/api/`, `frontend/`)**
  * FastAPI backend with interactive OpenAPI documentation at `/docs`.
  * Responsive NOC dashboard (HTML, CSS, vanilla JS, Chart.js) covering Overview KPIs, searchable/sortable Inventory, Latency & Availability charts, Event timeline, and live Settings.

---

## Quick Start (Development - Simulated LAN)

```bash
git clone [https://github.com/Azz-o/netwatch.git](https://github.com/Azz-o/netwatch.git)
cd netwatch
docker compose up --build
```

Open **`http://127.0.0.1:8000`** for the dashboard, or **`http://127.0.0.1:8000/docs`** for the interactive OpenAPI documentation.

Run the test suite and linter inside Docker:

```bash
docker compose run --rm netwatch pytest -v
docker compose run --rm netwatch ruff check .
```

Refresh the offline IEEE OUI vendor database at any time:

```bash
docker compose run --rm netwatch python -m scripts.update_oui --merge
```

---

## Production Deployment (Linux / Raspberry Pi ARM64)

Real Layer-2 ARP discovery and ICMP probing require host networking and `CAP_NET_RAW`. NetWatch runs as a non-root user (`uid 1000`) inside the production container with file capabilities granted to Python-no `privileged: true` required:

```bash
cp .env.example .env
# Edit .env with your LAN subnet (e.g., 192.168.1.0/24) and interface (e.g., eth0 or wlan0)

docker compose -f docker-compose.prod.yml up -d --build
```

Verify container health:

```bash
docker compose -f docker-compose.prod.yml ps
curl -s [http://127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health)
```

See [docs/development.md](docs/development.md) for the full Raspberry Pi LAN validation checklist and [docs/architecture.md](docs/architecture.md) for system design details.

---

## API Overview

| Method & Endpoint | Purpose |
| :--- | :--- |
| `GET /api/health` | Service health, active providers, and scheduler status |
| `GET /api/overview` | Network KPIs (counts, avg RTT, 24h availability, recent events) |
| `GET /api/devices` | List, filter, and search discovered devices |
| `PATCH / DELETE /api/devices/{mac}` | Assign a custom device label or remove a device |
| `GET /api/devices/{mac}/latency` | Chronological RTT time-series for charting |
| `GET /api/analytics/availability` | Worst-first device availability report |
| `GET /api/events` | Filterable network change and alert timeline |
| `GET / PUT /api/settings` | Read or update subnet and monitoring thresholds |
| `POST /api/discovery/scan` | Trigger an on-demand subnet scan |
| `POST /api/monitoring/check` | Trigger an on-demand availability check |

---

## Release History

### `v1.1.0` - Real-World LAN Hardening
* **Layer-2 ARP Fallback Probing (`NETWATCH_ARP_FALLBACK`):** Detects reachability and RTT for LAN devices that block ICMP Echo via host firewalls (e.g., Windows Firewall) using semaphore-bounded Scapy ARP probes.
* **Local Host Self-Discovery:** `ArpDiscoveryProvider` now registers the scanning host's own LAN interface (e.g., the Raspberry Pi running NetWatch) during subnet scans with automatic MAC deduplication.
* **Expanded OUI Coverage & Updater:** Added `scripts/update_oui.py` to sync the official IEEE MA-L vendor registry into `app/discovery/data/oui.json`, plus additional LAN vendor prefixes.
* **Expanded Test Coverage:** 61 automated unit and integration tests covering ARP fallback, local host self-discovery, WAL concurrency, and FastAPI endpoints.

### `v1.0.0` - Initial Production Release (Milestones 1-5)
* **Milestone 1:** Discovery Engine (CIDR validation, hybrid ARP/Simulated providers, OUI + rDNS enrichment)
* **Milestone 2:** Asynchronous Monitoring Engine (`icmplib`, hysteresis state tracker, background scheduler)
* **Milestone 3:** SQLite WAL Database, Event Manager, Analytics Engine & FastAPI REST API
* **Milestone 4:** Responsive Web Dashboard & Chart.js Visualizations
* **Milestone 5:** Multi-Stage Non-Root Docker Packaging, ARM64 Raspberry Pi Compose, GitHub Actions CI & Documentation

