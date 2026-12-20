# NetWatch

![CI](https://github.com/Azz-o/netwatch/actions/workflows/ci.yml/badge.svg)
![Release](https://img.shields.io/badge/release-v1.2.2-d94646)
![Python](https://img.shields.io/badge/python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688)
![Docker](https://img.shields.io/badge/docker-multi--stage%20%7C%20ARM64-2496ED)

**NetWatch** is a self-hosted network discovery, availability monitoring, analytics, and event management platform built in Python. It is **Project 01** of the **Pi-NOC** infrastructure monitoring suite.

Rather than wrapping existing monitoring tools, NetWatch implements its Layer-2 discovery, asynchronous ICMP + ARP fallback probing, anti-flapping hysteresis state machine, and SQLite WAL persistence layers directly from scratch.

---

## Dashboard Preview (Live Raspberry Pi ARM64 — Sanitized IPs/MACs)

![NetWatch Network Overview](docs/screenshots/overview.jpg)

| Device Inventory (`ICMP` / `ARP` & `RAND` MAC detection) | Monitoring & Analytics (Chart.js) |
| :---: | :---: |
| ![Device Inventory](docs/screenshots/inventory.jpg) | ![Monitoring Analytics](docs/screenshots/monitoring.jpg) |

---

## System Architecture

```mermaid
flowchart TB
    LAN["Physical LAN (Layer-2 ARP / ICMPv4)"]

    subgraph Container["NetWatch Production Container (Non-Root uid 1000 + CAP_NET_RAW)"]
        DS["DiscoveryScheduler & DiscoveryService<br/>(Scapy ARP + Local Self-Discovery / Simulated)"]
        MS["MonitoringScheduler & MonitoringService<br/>(Async icmplib + Bounded ARP Fallback / Simulated)"]
        ST["StateTracker<br/>(Hysteresis: online / degraded / offline)"]
        DB[("SQLite WAL Mode<br/>devices · check_results · events · settings")]
        API["FastAPI REST API<br/>(Live Settings Hot-Reload · Analytics · Events)"]
        UI["Responsive NOC Dashboard<br/>(Vanilla JS + Chart.js)"]
    end

    LAN <--> DS
    LAN <--> MS
    DS --> DB
    MS --> ST --> DB
    DB <--> API <--> UI
```

See [docs/architecture.md](docs/architecture.md) for detailed component design and data-flow notes.

---

## Key Capabilities

* **Hybrid Network Discovery (`app/discovery/`)**
  * Layer-2 ARP discovery via Scapy (`ArpDiscoveryProvider`, offloaded through `asyncio.to_thread`) with automatic **local host self-discovery** so the Raspberry Pi node registers itself on the LAN, plus a deterministic `SimulatedDiscoveryProvider` for offline development and CI.
  * Managed background `DiscoveryScheduler` running periodic subnet scans on a configurable interval.
  * Strict IPv4 CIDR validation blocking oversized prefixes, IANA reserved blocks, and non-RFC 1918 ranges by default.
  * MAC-first device identity across DHCP lease changes, locally administered/randomized MAC detection (IEEE U/L bit), offline IEEE OUI vendor lookup with `scripts/update_oui.py`, and timeout-bounded reverse DNS.
* **Asynchronous Availability Monitoring (`app/monitoring/`)**
  * Decoupled from discovery; concurrently probes targets via `icmplib` (`IcmpProbeProvider`) or scripted fixtures (`SimulatedProbeProvider`) with bounded `asyncio.Semaphore` concurrency.
  * **Layer-2 ARP Fallback (`NETWATCH_ARP_FALLBACK=true`)**: Automatically falls back to a semaphore-bounded ARP probe when a LAN host drops ICMP Echo behind a host firewall, explicitly tagging every measurement with `probe_method` (`icmp`, `arp`, or `simulated`) so ICMP RTT and ARP response time are never conflated in storage or charts.
  * Hysteresis state machine (`online`, `degraded`, `offline`) prevents false alerts from single dropped packets on sleeping phones or IoT/ESP32 devices.
* **Live Settings & SQLite WAL Persistence (`app/database/`, `app/analytics/`, `app/events/`)**
  * SQLite configured in **WAL mode** (`journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000ms`) with idempotent startup schema migrations for zero-data-loss container upgrades.
  * **Zero-Restart Settings Hot-Reload:** Updating thresholds or intervals via `PUT /api/settings` persists to SQLite, immediately updates `StateTracker` and wakes running schedulers, and hydrates automatically across restarts.
  * Structured event audit trail covering new devices, IP changes, degradation, outages, and recoveries.

---

## Real Hardware Validation (Raspberry Pi ARM64)

NetWatch was built, deployed, and verified live on a physical LAN running on Raspberry Pi hardware:

| Validation Area | Verified Configuration & Result |
| :--- | :--- |
| **Host Environment** | Raspberry Pi (`aarch64`), Debian GNU/Linux 13 (Trixie), Docker Engine + Compose plugin |
| **Network Setup** | Static LAN IP on `eth0` (`192.168.1.0/24`), `network_mode: host`, non-root `uid 1000` with `CAP_NET_RAW` (`setcap`) |
| **Discovery Verification** | Every discovered LAN IP/MAC matched the gateway router's live client table, including automatic local Pi self-discovery (`d8:3a:dd` - Raspberry Pi Trading Ltd) and IEEE U/L randomized MAC detection on mobile/bridge interfaces |
| **Firewall Edge Case** | A Windows LAN desktop initially dropped ICMP Echo via Windows Firewall and triggered offline hysteresis as designed; enabling Layer-2 ARP fallback restored reachability and labeled measurements distinctly as `ARP` vs. `ICMP` |
| **Persistence & Upgrades** | Verified container restarts and live `v1.1.0` -> `v1.2.0` SQLite volume migration with full retention of inventory, custom labels, settings, and probe history |

---

## Quick Start (Development - Simulated LAN)

```bash
git clone https://github.com/Azz-o/netwatch.git
cd netwatch
docker compose up --build
```

Open **`http://127.0.0.1:8000`** for the dashboard, or **`http://127.0.0.1:8000/docs`** for the interactive OpenAPI documentation.

Run the test suite (77 unit & integration tests) and linter inside Docker:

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
git clone https://github.com/Azz-o/netwatch.git
cd netwatch
cp .env.example .env
# Edit .env with your LAN subnet (e.g., 192.168.1.0/24) and interface (e.g., eth0 or wlan0)

docker compose -f docker-compose.prod.yml up -d --build
```

Verify container health:

```bash
docker compose -f docker-compose.prod.yml ps
curl -s http://127.0.0.1:8000/api/health
```

See [docs/development.md](docs/development.md) for the full Raspberry Pi LAN validation checklist.

---

## API Overview

| Method & Endpoint | Purpose |
| :--- | :--- |
| `GET /api/health` | Service health, active providers, live scheduler intervals, and cycle/scan counters |
| `GET /api/overview` | Network KPIs (counts, avg RTT, 24h availability, recent events) |
| `GET /api/devices` | List, filter, and search discovered devices (including `last_probe_method`) |
| `PATCH / DELETE /api/devices/{mac}` | Assign a custom device label or remove a device |
| `GET /api/devices/{mac}/latency` | Chronological response-time series tagged with `probe_method` (`icmp`, `arp`, `simulated`) |
| `GET /api/analytics/availability` | Worst-first device availability report |
| `GET /api/events` | Filterable network change and alert timeline |
| `GET / PUT /api/settings` | Read or hot-reload subnet, scheduler intervals, and hysteresis thresholds |
| `POST /api/discovery/scan` | Trigger an on-demand subnet scan |
| `POST /api/monitoring/check` | Trigger an on-demand availability check |

---

## Release History

### `v1.2.2` — CI Fixes, Scheduler Resilience & Compressed Assets
* **CI & Lint Fixes:** Resolved Ruff `RUF046` in `app/core/config.py` and restored the `MonitoringService` import in `app/monitoring/scheduler.py` (GitHub Actions run `50635537943` green).
* **Scheduler Recovery:** Both schedulers now catch and log unexpected `Exception` instances (while letting `asyncio.CancelledError` propagate), retain `last_error` across failed persistence callbacks, and increment counters only after persistence succeeds.
* **Stopped-Scheduler Health Check:** `GET /api/health` reports `status: degraded` if an enabled scheduler stops unexpectedly.
* **Assets & Env Tests:** Compressed `docs/screenshots/*.jpg` to 264,173 bytes (~258 KiB total) and added direct `AppConfig.from_env()` tests with `monkeypatch`.

### `v1.2.1` — Deployment Reliability & Config Precedence
* **Configuration Precedence (#5):** Enforced strict `SQLite > Environment (.env) > App Default` resolution so `NETWATCH_SUBNET`, `NETWATCH_MONITOR_INTERVAL`, and `NETWATCH_DISCOVERY_INTERVAL` apply consistently across `GET/PUT /api/settings`, manual scans, and `DiscoveryScheduler` on fresh databases.
* **Health Error Visibility (#5):** `/api/health` now exposes `monitoring_last_error` and `discovery_last_error` and reports `status: degraded` when a background scheduler encounters an error.
* **Repository Polish:** Verified plain shell URLs in `README.md`.

### `v1.2.0` - Runtime Configuration, Probe Semantics & Hardware Docs
* **Live Settings Wiring & Periodic Discovery (#1):** Hot-reloads `StateTracker` thresholds and `MonitoringScheduler` intervals on `PUT /api/settings`, hydrates persisted SQLite settings on startup, and introduces a managed `DiscoveryScheduler`.
* **ICMP vs. ARP Probe Semantics (#2):** Persists `probe_method` (`icmp`, `arp`, `simulated`) across `ProbeResult`, SQLite (with idempotent startup migration for existing volumes), API responses, Inventory badges, and dual-series Chart.js plots.
* **Portfolio Documentation & Hardware Validation (#3, #4):** Added Mermaid architecture diagram, real Raspberry Pi ARM64 validation notes, and plain copy-pasteable quick-start commands.
* **Test Suite:** Expanded to 69 automated unit and integration tests including hot-reload, periodic discovery, and legacy SQLite schema migration coverage.

### `v1.1.0` - Real-World LAN Hardening
* **Layer-2 ARP Fallback Probing (`NETWATCH_ARP_FALLBACK`):** Detects reachability for LAN devices blocking ICMP via host firewalls using semaphore-bounded Scapy ARP probes.
* **Local Host Self-Discovery:** `ArpDiscoveryProvider` registers the scanning host's own LAN interface with MAC deduplication.
* **IEEE OUI Registry Updater:** Added `scripts/update_oui.py` alongside expanded LAN vendor prefixes.

### `v1.0.0` - Initial Production Release (Milestones 1-5)
* **Milestone 1:** Discovery Engine (CIDR validation, hybrid ARP/Simulated providers, OUI + rDNS enrichment)
* **Milestone 2:** Asynchronous Monitoring Engine (`icmplib`, hysteresis state tracker, background scheduler)
* **Milestone 3:** SQLite WAL Database, Event Manager, Analytics Engine & FastAPI REST API
* **Milestone 4:** Responsive Web Dashboard & Chart.js Visualizations
* **Milestone 5:** Multi-Stage Non-Root Docker Packaging, ARM64 Raspberry Pi Compose, GitHub Actions CI & Documentation

