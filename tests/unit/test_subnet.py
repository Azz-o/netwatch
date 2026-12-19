from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.discovery.models import (
    DiscoveredDevice,
    RawDiscoveredHost,
    ScanResult,
    is_locally_administered_mac,
    normalize_mac,
)
from app.discovery.subnet import InvalidSubnetError, usable_host_count, validate_subnet


class TestSubnetValidation:
    def test_valid_private_subnet(self) -> None:
        net = validate_subnet("192.168.1.0/24")
        assert str(net) == "192.168.1.0/24"
        assert usable_host_count(net) == 254

    def test_normalizes_host_bits(self) -> None:
        net = validate_subnet("192.168.1.42/24")
        assert str(net) == "192.168.1.0/24"

    def test_single_host_and_point_to_point_counts(self) -> None:
        assert usable_host_count(validate_subnet("10.0.0.5/32")) == 1
        assert usable_host_count(validate_subnet("10.0.0.0/31")) == 2

    def test_rejects_missing_prefix(self) -> None:
        with pytest.raises(InvalidSubnetError, match="explicit CIDR prefix"):
            validate_subnet("192.168.1.1")

    def test_rejects_ipv6(self) -> None:
        with pytest.raises(InvalidSubnetError, match="Only IPv4"):
            validate_subnet("fe80::/64")

    def test_rejects_oversized_subnet(self) -> None:
        with pytest.raises(InvalidSubnetError, match="too large"):
            validate_subnet("10.0.0.0/16", min_prefix_length=20)

    @pytest.mark.parametrize("cidr", ["127.0.0.0/24", "224.0.0.0/24", "0.0.0.0/24"])
    def test_rejects_reserved_ranges(self, cidr: str) -> None:
        with pytest.raises(InvalidSubnetError, match="reserved"):
            validate_subnet(cidr)

    def test_rejects_public_subnet_by_default(self) -> None:
        with pytest.raises(InvalidSubnetError, match="not a private"):
            validate_subnet("8.8.8.0/24")

    def test_allows_public_subnet_when_explicitly_enabled(self) -> None:
        net = validate_subnet("8.8.8.0/24", allow_public=True)
        assert str(net) == "8.8.8.0/24"


class TestModelsAndMacNormalization:
    @pytest.mark.parametrize(
        "raw",
        [
            "B8:27:EB:12:34:56",
            "b8-27-eb-12-34-56",
            "b827.eb12.3456",
            "  b8:27:eb:12:34:56  ",
        ],
    )
    def test_normalize_mac_formats(self, raw: str) -> None:
        assert normalize_mac(raw) == "b8:27:eb:12:34:56"

    def test_rejects_invalid_mac(self) -> None:
        with pytest.raises(ValueError, match="Invalid MAC"):
            normalize_mac("zz:27:eb:12:34:56")

    def test_detects_locally_administered_mac(self) -> None:
        # Second hex char 2, 6, a, e -> locally administered (randomized)
        assert is_locally_administered_mac("da:a1:19:00:11:22") is True
        assert is_locally_administered_mac("02:42:ac:11:00:02") is True
        # Globally unique OUI (Raspberry Pi Foundation)
        assert is_locally_administered_mac("b8:27:eb:12:34:56") is False

    def test_raw_host_validates_ip_and_mac(self) -> None:
        host = RawDiscoveredHost(ip_address="192.168.1.50", mac_address="DC-A6-32-AA-BB-CC")
        assert host.ip_address == "192.168.1.50"
        assert host.mac_address == "dc:a6:32:aa:bb:cc"

    def test_raw_host_rejects_bad_ip(self) -> None:
        with pytest.raises(ValidationError):
            RawDiscoveredHost(ip_address="192.168.1.999", mac_address="dc:a6:32:aa:bb:cc")

    def test_discovered_device_derives_randomized_flag(self) -> None:
        phone = DiscoveredDevice(ip_address="192.168.1.88", mac_address="f2:11:22:33:44:55")
        pi = DiscoveredDevice(ip_address="192.168.1.20", mac_address="b8:27:eb:aa:bb:cc")
        assert phone.is_randomized_mac is True
        assert pi.is_randomized_mac is False

    def test_scan_result_properties(self) -> None:
        start = datetime.now(UTC)
        end = start + timedelta(milliseconds=150)
        result = ScanResult(
            subnet="192.168.1.0/24",
            provider="simulated",
            started_at=start,
            completed_at=end,
            devices=[DiscoveredDevice(ip_address="192.168.1.1", mac_address="00:11:22:33:44:55")],
        )
        assert result.device_count == 1
        assert result.duration_ms == 150.0

