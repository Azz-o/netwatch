import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import AppConfig, MonitoringConfig
from app.main import create_app


def _make_test_config(tmp_path: Path, *, enable_scheduler: bool = False) -> AppConfig:
    return AppConfig(
        database_url=f"sqlite:///{tmp_path / 'api_test.db'}",
        discovery_mode="simulated",
        monitoring_mode="simulated",
        simulated_fixture_path="tests/fixtures/simulated_lan.json",
        enable_scheduler=enable_scheduler,
        monitoring=MonitoringConfig(interval_seconds=0.05),
    )


class TestNetWatchApi:
    def test_dashboard_static_assets_health_and_openapi(self, tmp_path: Path) -> None:
        app = create_app(_make_test_config(tmp_path))
        with TestClient(app) as client:
            root_resp = client.get("/")
            assert root_resp.status_code == 200
            assert "text/html" in root_resp.headers["content-type"]
            assert "NetWatch" in root_resp.text

            css_resp = client.get("/static/styles.css")
            assert css_resp.status_code == 200
            js_resp = client.get("/static/app.js")
            assert js_resp.status_code == 200

            health_resp = client.get("/api/health")
            assert health_resp.status_code == 200
            body = health_resp.json()
            assert body["status"] == "ok"
            assert body["discovery_mode"] == "simulated"
            assert body["monitoring_mode"] == "simulated"
            assert body["scheduler_running"] is False

            openapi_resp = client.get("/openapi.json")
            assert openapi_resp.status_code == 200
            paths = openapi_resp.json()["paths"]
            assert "/api/overview" in paths
            assert "/api/devices" in paths
            assert "/api/discovery/scan" in paths
            assert "/api/monitoring/check" in paths
            assert "/api/events" in paths
            assert "/api/settings" in paths

    def test_end_to_end_discovery_monitoring_analytics_and_crud(self, tmp_path: Path) -> None:
        app = create_app(_make_test_config(tmp_path))
        with TestClient(app) as client:
            # 1. Empty overview initially
            empty_overview = client.get("/api/overview").json()
            assert empty_overview["total_devices"] == 0
            assert empty_overview["overall_availability_pct"] is None

            # 2. Reject invalid public subnet on discovery scan
            bad_scan = client.post(
                "/api/discovery/scan",
                json={"subnet": "8.8.8.0/24", "resolve_hostnames": False},
            )
            assert bad_scan.status_code == 400

            # 3. Run simulated LAN scan
            scan_resp = client.post(
                "/api/discovery/scan",
                json={"subnet": "192.168.1.0/24", "resolve_hostnames": False},
            )
            assert scan_resp.status_code == 200
            scan_data = scan_resp.json()
            assert scan_data["devices_found"] == 7
            assert scan_data["new_devices"] == 7
            assert scan_data["updated_devices"] == 0

            # 4. List & search devices
            all_devices = client.get("/api/devices").json()
            assert all_devices["total"] == 7
            filtered = client.get("/api/devices", params={"search": "espressif"}).json()
            assert filtered["total"] == 2

            # 5. Update custom name & check 400/404 handling
            pi_mac = "dc:a6:32:40:00:20"
            patch_resp = client.patch(
                f"/api/devices/{pi_mac}",
                json={"custom_name": "Pi-NOC Core"},
            )
            assert patch_resp.status_code == 200
            assert patch_resp.json()["custom_name"] == "Pi-NOC Core"

            assert client.get("/api/devices/not-a-mac").status_code == 400
            assert client.get("/api/devices/aa:bb:cc:dd:ee:ff").status_code == 404

            # 6. Trigger monitoring check against discovered devices
            mon_resp = client.post("/api/monitoring/check")
            assert mon_resp.status_code == 200
            mon_data = mon_resp.json()
            assert mon_data["checked_count"] == 7
            assert mon_data["online_count"] == 7
            assert mon_data["transitions_count"] == 7

            # 7. Verify overview, checks, latency trend, and availability analytics
            overview = client.get("/api/overview").json()
            assert overview["total_devices"] == 7
            assert overview["online_devices"] == 7
            assert overview["overall_availability_pct"] == 100.0
            assert overview["average_rtt_ms"] is not None

            checks = client.get(f"/api/devices/{pi_mac}/checks").json()
            assert len(checks) == 1
            assert checks[0]["is_reachable"] is True

            trend = client.get(f"/api/devices/{pi_mac}/latency").json()
            assert len(trend) == 1
            assert trend[0]["avg_rtt_ms"] is not None

            reports = client.get("/api/analytics/availability").json()
            assert len(reports) == 7
            assert all(r["availability_pct"] == 100.0 for r in reports)

            # 8. Verify events were logged for discovery + status transitions
            events = client.get("/api/events").json()
            assert events["total"] == 14
            disc_events = client.get(
                "/api/events",
                params={"event_type": "device_discovered"},
            ).json()
            assert disc_events["total"] == 7

            # 9. Delete a device
            del_resp = client.delete(f"/api/devices/{pi_mac}")
            assert del_resp.status_code == 204
            assert client.get(f"/api/devices/{pi_mac}").status_code == 404

    def test_settings_persistence_and_validation(self, tmp_path: Path) -> None:
        app = create_app(_make_test_config(tmp_path))
        with TestClient(app) as client:
            initial = client.get("/api/settings").json()
            assert initial["subnet"] == "192.168.1.0/24"
            assert initial["offline_threshold"] == 3

            bad_update = client.put("/api/settings", json={"subnet": "127.0.0.0/24"})
            assert bad_update.status_code == 400

            good_update = client.put(
                "/api/settings",
                json={
                    "subnet": "10.0.50.12/24",
                    "monitoring_interval_seconds": 15,
                    "offline_threshold": 4,
                },
            )
            assert good_update.status_code == 200
            data = good_update.json()
            assert data["subnet"] == "10.0.50.0/24"
            assert data["monitoring_interval_seconds"] == 15
            assert data["offline_threshold"] == 4

            # Subsequent scan uses updated subnet setting automatically
            scan = client.post("/api/discovery/scan", json={"resolve_hostnames": False}).json()
            assert scan["subnet"] == "10.0.50.0/24"
            assert scan["devices_found"] == 1

    def test_lifespan_runs_background_scheduler_cleanly(self, tmp_path: Path) -> None:
        app = create_app(_make_test_config(tmp_path, enable_scheduler=True))
        with TestClient(app) as client:
            client.post("/api/discovery/scan", json={"resolve_hostnames": False})

            deadline = time.monotonic() + 2.0
            cycles = 0
            while time.monotonic() < deadline:
                health = client.get("/api/health").json()
                assert health["scheduler_running"] is True
                cycles = health["cycles_completed"]
                if cycles >= 2:
                    break
                time.sleep(0.05)

            assert cycles >= 2
            overview = client.get("/api/overview").json()
            assert overview["online_devices"] == 7

