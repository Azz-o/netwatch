from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import AppConfig
from app.main import create_app

ENV_KEYS = (
    "NETWATCH_DB_URL",
    "NETWATCH_DISCOVERY_MODE",
    "NETWATCH_MONITORING_MODE",
    "NETWATCH_FIXTURE_PATH",
    "NETWATCH_ARP_INTERFACE",
    "NETWATCH_ENABLE_SCHEDULER",
    "NETWATCH_SUBNET",
    "NETWATCH_DISCOVERY_INTERVAL",
    "NETWATCH_MONITOR_INTERVAL",
    "NETWATCH_ARP_FALLBACK",
    "NETWATCH_OFFLINE_THRESHOLD",
    "NETWATCH_DEGRADED_LATENCY_MS",
    "NETWATCH_DEGRADED_PACKET_LOSS_PCT",
)


class TestAppConfigFromEnv:
    def test_parses_all_netwatch_env_variables(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("NETWATCH_DB_URL", "sqlite:////tmp/custom.db")
        monkeypatch.setenv("NETWATCH_DISCOVERY_MODE", "ARP")
        monkeypatch.setenv("NETWATCH_MONITORING_MODE", "ICMP")
        monkeypatch.setenv("NETWATCH_FIXTURE_PATH", "custom/lan.json")
        monkeypatch.setenv("NETWATCH_ARP_INTERFACE", "eth0")
        monkeypatch.setenv("NETWATCH_ENABLE_SCHEDULER", "yes")
        monkeypatch.setenv("NETWATCH_SUBNET", "10.42.0.0/24")
        monkeypatch.setenv("NETWATCH_DISCOVERY_INTERVAL", "180")
        monkeypatch.setenv("NETWATCH_MONITOR_INTERVAL", "15.5")
        monkeypatch.setenv("NETWATCH_ARP_FALLBACK", "1")
        monkeypatch.setenv("NETWATCH_OFFLINE_THRESHOLD", "5")
        monkeypatch.setenv("NETWATCH_DEGRADED_LATENCY_MS", "95.5")
        monkeypatch.setenv("NETWATCH_DEGRADED_PACKET_LOSS_PCT", "12.5")

        cfg = AppConfig.from_env()

        assert cfg.database_url == "sqlite:////tmp/custom.db"
        assert cfg.discovery_mode == "arp"
        assert cfg.monitoring_mode == "icmp"
        assert cfg.simulated_fixture_path == "custom/lan.json"
        assert cfg.arp_interface == "eth0"
        assert cfg.enable_scheduler is True
        assert cfg.discovery.default_subnet == "10.42.0.0/24"
        assert cfg.discovery.interval_seconds == 180.0
        assert cfg.monitoring.interval_seconds == 15.5
        assert cfg.monitoring.arp_fallback is True
        assert cfg.monitoring.offline_threshold == 5
        assert cfg.monitoring.degraded_latency_ms == 95.5
        assert cfg.monitoring.degraded_packet_loss_pct == 12.5

        defaults = cfg.to_settings_defaults()
        assert defaults["subnet"] == "10.42.0.0/24"
        assert defaults["discovery_interval_seconds"] == "180"
        assert defaults["monitoring_interval_seconds"] == "16"
        assert defaults["offline_threshold"] == "5"
        assert defaults["degraded_latency_ms"] == "95.5"
        assert defaults["degraded_packet_loss_pct"] == "12.5"

    def test_defaults_and_falsy_or_unknown_values(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        for key in ENV_KEYS:
            monkeypatch.delenv(key, raising=False)

        defaults = AppConfig.from_env()
        assert defaults.discovery_mode == "simulated"
        assert defaults.monitoring_mode == "simulated"
        assert defaults.arp_interface is None
        assert defaults.enable_scheduler is True
        assert defaults.monitoring.arp_fallback is True
        assert defaults.discovery.default_subnet == "192.168.1.0/24"

        monkeypatch.setenv("NETWATCH_DISCOVERY_MODE", "invalid")
        monkeypatch.setenv("NETWATCH_MONITORING_MODE", "invalid")
        monkeypatch.setenv("NETWATCH_ARP_INTERFACE", "")
        monkeypatch.setenv("NETWATCH_ENABLE_SCHEDULER", "false")
        monkeypatch.setenv("NETWATCH_ARP_FALLBACK", "0")

        overridden = AppConfig.from_env()
        assert overridden.discovery_mode == "simulated"
        assert overridden.monitoring_mode == "simulated"
        assert overridden.arp_interface is None
        assert overridden.enable_scheduler is False
        assert overridden.monitoring.arp_fallback is False

    def test_create_app_uses_env_subnet_and_thresholds_on_empty_db(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        db_path = tmp_path / "from_env.db"
        monkeypatch.setenv("NETWATCH_DB_URL", f"sqlite:///{db_path}")
        monkeypatch.setenv("NETWATCH_DISCOVERY_MODE", "simulated")
        monkeypatch.setenv("NETWATCH_MONITORING_MODE", "simulated")
        monkeypatch.setenv("NETWATCH_ENABLE_SCHEDULER", "false")
        monkeypatch.setenv("NETWATCH_SUBNET", "10.42.0.0/24")
        monkeypatch.setenv("NETWATCH_DISCOVERY_INTERVAL", "180")
        monkeypatch.setenv("NETWATCH_MONITOR_INTERVAL", "15")
        monkeypatch.setenv("NETWATCH_OFFLINE_THRESHOLD", "5")
        monkeypatch.setenv("NETWATCH_DEGRADED_LATENCY_MS", "95")
        monkeypatch.setenv("NETWATCH_DEGRADED_PACKET_LOSS_PCT", "12.5")

        with TestClient(create_app()) as client:
            settings = client.get("/api/settings").json()
            assert settings["subnet"] == "10.42.0.0/24"
            assert settings["discovery_interval_seconds"] == 180
            assert settings["monitoring_interval_seconds"] == 15
            assert settings["offline_threshold"] == 5
            assert settings["degraded_latency_ms"] == 95.0
            assert settings["degraded_packet_loss_pct"] == 12.5

            scan = client.post("/api/discovery/scan").json()
            assert scan["subnet"] == "10.42.0.0/24"

            tracker_cfg = client.app.state.runtime.monitoring_service.tracker.config
            assert tracker_cfg.offline_threshold == 5
            assert tracker_cfg.degraded_latency_ms == 95.0
            assert tracker_cfg.degraded_packet_loss_pct == 12.5

