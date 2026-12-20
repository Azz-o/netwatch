# NetWatch

![CI](https://github.com/Azz-o/netwatch/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688)
![Docker](https://img.shields.io/badge/docker-multi--stage%20%7C%20ARM64-2496ED)

**NetWatch** is a self-hosted network discovery, availability monitoring, analytics, and event management platform built in Python. It is **Project 01** of the **Pi-NOC** infrastructure monitoring suite.

Rather than wrapping existing monitoring tools, NetWatch implements its Layer-2 discovery, asynchronous ICMP probing, anti-flapping hysteresis state machine, and SQLite WAL persistence layers directly from scratch.

---

## Key Capabilities

* **Hybrid Network Discovery (`app/discovery/`)**
  * Layer-2 ARP discovery via Scapy (`ArpDiscoveryProvider`, offloaded through `asyncio.to_thread`) alongside a deterministic `SimulatedDiscoveryProvider` for offline development and CI.
  * Strict IPv4 CIDR validation blocking oversized prefixes, IANA reserved blocks, and non-RFC 1918 ranges by default.
  * MAC-first device identity across DHCP lease changes, locally administered/randomized MAC detection (IEEE U/L bit), offline IEEE OUI vendor lookup, and timeout-bounded reverse DNS.
* **Asynchronous Availability Monitoring (`app/monitoring/`)**
  * Decoupled from discovery; concurrently probes targets via `icmplib` (`IcmpProbeProvider`) or scripted fixtures (`SimulatedProbeProvider`) with bounded `asyncio.Semaphore` concurrency.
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

## Architecture & Milestones

- [x] **Milestone 1** - Discovery Engine (CIDR validation, hybrid ARP/Simulated providers, OUI + rDNS enrichment)
- [x] **Milestone 2** - Asynchronous Monitoring Engine (`icmplib`, hysteresis state tracker, background scheduler)
- [x] **Milestone 3** - SQLite WAL Database, Event Manager, Analytics Engine & FastAPI REST API
- [x] **Milestone 4** - Responsive Web Dashboard & Chart.js Visualizations
- [x] **Milestone 5** - Multi-Stage Non-Root Docker Packaging, ARM64 Raspberry Pi Compose, GitHub Actions CI & Documentation

