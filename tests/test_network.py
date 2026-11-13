from __future__ import annotations

import socket

from server.network import (
    LanAddress,
    _kind_of,
    can_connect,
    is_lan_ip,
    local_addresses,
)


def test_hotspot_subnets_are_recognised() -> None:
    assert LanAddress("192.168.43.7").hotspot
    assert LanAddress("172.20.10.2").hotspot
    assert LanAddress("192.168.42.129").hotspot
    assert LanAddress("192.168.137.5").hotspot
    assert not LanAddress("192.168.1.5").hotspot
    assert not LanAddress("not-an-ip").hotspot


def test_address_labels() -> None:
    assert LanAddress("192.168.43.7", "WLAN").label == "192.168.43.7（WLAN，疑似手机热点）"
    assert LanAddress("10.0.0.5", "以太网").label == "10.0.0.5（以太网）"
    assert LanAddress("10.0.0.5").label == "10.0.0.5"


def test_virtual_and_tunnel_adapters_are_skipped() -> None:
    assert _kind_of(6, "VMware Network Adapter VMnet8") is None
    assert _kind_of(6, "vEthernet (WSL (Hyper-V firewall))") is None
    assert _kind_of(131, "Some Tunnel") is None
    assert _kind_of(24, "Loopback Pseudo-Interface 1") is None
    assert _kind_of(71, "WLAN") == "wifi"
    assert _kind_of(6, "以太网") == "ethernet"


def test_local_addresses_are_unique_private_ipv4() -> None:
    addresses = local_addresses()
    ips = [item.ip for item in addresses]
    assert len(ips) == len(set(ips))
    for item in addresses:
        assert is_lan_ip(item.ip)
        assert item.kind in {"wifi", "ethernet", "other"}


def test_can_connect_reaches_listening_socket() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        assert can_connect("127.0.0.1", port, timeout=1.0)

    assert not can_connect("127.0.0.1", port, timeout=0.2)
