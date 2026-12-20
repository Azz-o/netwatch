import ipaddress
from collections.abc import Mapping
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import CheckResultORM, DeviceORM, SettingORM
from app.discovery.models import ScanResult, is_locally_administered_mac, normalize_mac
from app.events.manager import EventManager, EventSeverity, EventType
from app.monitoring.models import DeviceStatus, MonitorTarget
from app.monitoring.service import MonitoringCycleResult

DEFAULT_SETTINGS: dict[str, str] = {
    "subnet": "192.168.1.0/24",
    "discovery_interval_seconds": "300",
    "monitoring_interval_seconds": "30",
    "offline_threshold": "3",
    "degraded_latency_ms": "150",
    "degraded_packet_loss_pct": "20",
}


class NetWatchRepository:
    """Encapsulates all database reads and writes for NetWatch."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert_scan_result(self, scan: ScanResult) -> tuple[int, int]:
        """Persist discovered devices; returns (new_devices_count, updated_devices_count)."""
        new_count = 0
        updated_count = 0

        for discovered in scan.devices:
            existing = self._session.get(DeviceORM, discovered.mac_address)
            if existing is None:
                device = DeviceORM(
                    mac_address=discovered.mac_address,
                    ip_address=discovered.ip_address,
                    hostname=discovered.hostname,
                    vendor=discovered.vendor,
                    is_randomized_mac=discovered.is_randomized_mac,
                    status=DeviceStatus.UNKNOWN.value,
                    source=discovered.source,
                    first_seen_at=discovered.discovered_at,
                    last_seen_at=discovered.discovered_at,
                )
                self._session.add(device)
                EventManager.record(
                    self._session,
                    event_type=EventType.DEVICE_DISCOVERED,
                    severity=EventSeverity.INFO,
                    message=(
                        f"New device detected at {discovered.ip_address} "
                        f"({discovered.mac_address})"
                    ),
                    device_mac=discovered.mac_address,
                    ip_address=discovered.ip_address,
                    details={
                        "vendor": discovered.vendor,
                        "hostname": discovered.hostname,
                        "is_randomized_mac": discovered.is_randomized_mac,
                    },
                    created_at=discovered.discovered_at,
                )
                new_count += 1
            else:
                if existing.ip_address != discovered.ip_address:
                    old_ip = existing.ip_address
                    existing.ip_address = discovered.ip_address
                    EventManager.record(
                        self._session,
                        event_type=EventType.DEVICE_IP_CHANGED,
                        severity=EventSeverity.WARNING,
                        message=(
                            f"Device {discovered.mac_address} changed IP "
                            f"from {old_ip} to {discovered.ip_address}"
                        ),
                        device_mac=discovered.mac_address,
                        ip_address=discovered.ip_address,
                        details={"old_ip": old_ip, "new_ip": discovered.ip_address},
                        created_at=discovered.discovered_at,
                    )
                if discovered.hostname:
                    existing.hostname = discovered.hostname
                if discovered.vendor:
                    existing.vendor = discovered.vendor
                existing.source = discovered.source
                existing.last_seen_at = discovered.discovered_at
                updated_count += 1

        self._session.commit()
        return new_count, updated_count

    def record_monitoring_cycle(self, cycle: MonitoringCycleResult) -> int:
        """Persist probe checks, update device availability fields, and emit transition events."""
        states_by_mac = {state.mac_address: state for state in cycle.states}

        for probe in cycle.results:
            device = self._session.get(DeviceORM, probe.target_mac)
            if device is None:
                device = DeviceORM(
                    mac_address=probe.target_mac,
                    ip_address=probe.target_ip,
                    is_randomized_mac=is_locally_administered_mac(probe.target_mac),
                    status=DeviceStatus.UNKNOWN.value,
                    source=cycle.provider,
                    first_seen_at=probe.checked_at,
                )
                self._session.add(device)
                self._session.flush()

            state = states_by_mac.get(probe.target_mac)
            if state is not None:
                device.ip_address = state.ip_address
                device.status = state.status.value
                device.consecutive_failures = state.consecutive_failures
                device.last_rtt_ms = state.last_rtt_ms
                device.last_probe_method = (
                    state.last_probe_method.value
                    if state.last_probe_method is not None
                    else probe.probe_method.value
                )
                device.last_checked_at = state.last_checked_at
                if state.last_seen_at is not None:
                    device.last_seen_at = state.last_seen_at

            check_row = CheckResultORM(
                device_mac=probe.target_mac,
                ip_address=probe.target_ip,
                is_reachable=probe.is_reachable,
                probe_method=probe.probe_method.value,
                packets_sent=probe.packets_sent,
                packets_received=probe.packets_received,
                packet_loss_pct=probe.packet_loss_pct,
                min_rtt_ms=probe.min_rtt_ms,
                avg_rtt_ms=probe.avg_rtt_ms,
                max_rtt_ms=probe.max_rtt_ms,
                error=probe.error,
                checked_at=probe.checked_at,
            )
            self._session.add(check_row)

        for transition in cycle.transitions:
            EventManager.record_transition(self._session, transition)

        self._session.commit()
        return len(cycle.results)

    def list_devices(
        self,
        *,
        status: str | None = None,
        search: str | None = None,
    ) -> list[DeviceORM]:
        stmt = select(DeviceORM)
        if status:
            stmt = stmt.where(DeviceORM.status == status)
        devices = list(self._session.scalars(stmt).all())

        if search:
            needle = search.strip().lower()
            devices = [
                d
                for d in devices
                if needle in d.ip_address.lower()
                or needle in d.mac_address.lower()
                or (d.hostname and needle in d.hostname.lower())
                or (d.custom_name and needle in d.custom_name.lower())
                or (d.vendor and needle in d.vendor.lower())
            ]

        return sorted(devices, key=lambda d: ipaddress.IPv4Address(d.ip_address))

    def get_device(self, mac_address: str) -> DeviceORM | None:
        return self._session.get(DeviceORM, normalize_mac(mac_address))

    def update_device_name(self, mac_address: str, custom_name: str | None) -> DeviceORM | None:
        device = self.get_device(mac_address)
        if device is None:
            return None
        device.custom_name = custom_name.strip() if custom_name else None
        self._session.commit()
        return device

    def delete_device(self, mac_address: str) -> bool:
        device = self.get_device(mac_address)
        if device is None:
            return False
        self._session.delete(device)
        self._session.commit()
        return True

    def list_monitor_targets(self) -> list[MonitorTarget]:
        devices = self.list_devices()
        return [
            MonitorTarget(mac_address=d.mac_address, ip_address=d.ip_address)
            for d in devices
        ]

    def get_device_checks(
        self,
        mac_address: str,
        *,
        limit: int = 100,
    ) -> list[CheckResultORM]:
        normalized = normalize_mac(mac_address)
        stmt = (
            select(CheckResultORM)
            .where(CheckResultORM.device_mac == normalized)
            .order_by(CheckResultORM.checked_at.desc(), CheckResultORM.id.desc())
            .limit(limit)
        )
        return list(self._session.scalars(stmt).all())

    def get_stored_settings(self) -> dict[str, str]:
        """Return only settings explicitly persisted in SQLite."""
        rows = self._session.scalars(select(SettingORM)).all()
        return {row.key: row.value for row in rows}

    def get_settings(self, *, defaults: Mapping[str, str] | None = None) -> dict[str, str]:
        """Resolve effective settings: SQLite > environment defaults > app defaults."""
        merged = dict(DEFAULT_SETTINGS)
        if defaults:
            merged.update(defaults)
        merged.update(self.get_stored_settings())
        return merged

    def update_settings(
        self,
        updates: dict[str, str],
        *,
        defaults: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        now = datetime.now(UTC)
        for key, value in updates.items():
            existing = self._session.get(SettingORM, key)
            if existing is None:
                self._session.add(SettingORM(key=key, value=str(value), updated_at=now))
            else:
                existing.value = str(value)
                existing.updated_at = now
        self._session.commit()
        return self.get_settings(defaults=defaults)

