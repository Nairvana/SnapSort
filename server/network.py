from __future__ import annotations

import ctypes
import ipaddress
import os
import socket
from ctypes import wintypes
from dataclasses import dataclass

AUTO = "auto"
ALL_INTERFACES = "0.0.0.0"
LOOPBACK = "127.0.0.1"

_HOTSPOT_NETWORKS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "192.168.43.0/24",  # Android 热点
        "172.20.10.0/28",  # iPhone 个人热点
        "192.168.42.0/24",  # Android USB 网络共享
        "192.168.137.0/24",  # Windows 移动热点
        "10.42.0.0/24",  # Linux 手机热点
    )
)

_SKIP_NAME_MARKERS = (
    "vmware",
    "virtualbox",
    "vbox",
    "hyper-v",
    "vethernet",
    "wsl",
    "loopback",
    "tailscale",
    "zerotier",
    "openvpn",
    "wintun",
    "tap-windows",
    "wi-fi direct",
    "vpn",
)

_GAA_FLAG_SKIP_ANYCAST = 0x2
_GAA_FLAG_SKIP_MULTICAST = 0x4
_GAA_FLAG_SKIP_DNS_SERVER = 0x8
_ERROR_BUFFER_OVERFLOW = 111
_IF_TYPE_ETHERNET = 6
_IF_TYPE_IEEE80211 = 71
_IF_STATUS_UP = 1


@dataclass(frozen=True)
class LanAddress:
    ip: str
    name: str = ""
    kind: str = "other"

    @property
    def hotspot(self) -> bool:
        try:
            address = ipaddress.ip_address(self.ip)
        except ValueError:
            return False
        return any(address in network for network in _HOTSPOT_NETWORKS)

    @property
    def label(self) -> str:
        notes = []
        if self.name:
            notes.append(self.name)
        if self.hotspot:
            notes.append("疑似手机热点")
        return f"{self.ip}（{'，'.join(notes)}）" if notes else self.ip


def is_lan_ip(value: str) -> bool:
    """True for addresses a phone on the same network could reach."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if getattr(address, "scope_id", None) or address.version != 4:
        return False
    return address.is_private and not (address.is_loopback or address.is_link_local)


def is_private_client(value: str) -> bool:
    """Reject everything that is not loopback/LAN; the service must never face the internet."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return address.is_loopback or address.is_private


def local_addresses() -> list[LanAddress]:
    """Every reachable IPv4 LAN address, hotspot-looking ones first."""
    default = _default_route_ip()
    found = _windows_addresses() if os.name == "nt" else []
    if not found:
        found = _fallback_addresses()
    unique: list[LanAddress] = []
    seen: set[str] = set()
    for item in found:
        if item.ip not in seen:
            seen.add(item.ip)
            unique.append(item)
    unique.sort(key=lambda item: _rank(item, default))
    return unique


def lan_addresses() -> list[str]:
    return [item.ip for item in local_addresses()]


def primary_address() -> str:
    addresses = local_addresses()
    return addresses[0].ip if addresses else LOOPBACK


def can_connect(host: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _rank(item: LanAddress, default: str | None) -> tuple[int, int, int]:
    return (
        0 if item.hotspot else 1,
        0 if default and item.ip == default else 1,
        {_kind_wifi: 0, _kind_ethernet: 1}.get(item.kind, 2),
    )


_kind_wifi = "wifi"
_kind_ethernet = "ethernet"


def _default_route_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1; the UDP connect sends nothing
            return probe.getsockname()[0]
    except OSError:
        return None


def _fallback_addresses() -> list[LanAddress]:
    found: list[LanAddress] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = info[4][0]
            if is_lan_ip(address):
                found.append(LanAddress(address))
    except OSError:
        pass
    return found


def _kind_of(if_type: int, name: str) -> str | None:
    lowered = name.lower()
    if any(marker in lowered for marker in _SKIP_NAME_MARKERS):
        return None
    if if_type in (23, 24, 131):  # PPP, loopback, tunnel
        return None
    if if_type == _IF_TYPE_IEEE80211:
        return _kind_wifi
    if if_type == _IF_TYPE_ETHERNET:
        return _kind_ethernet
    return "other"


if os.name == "nt":

    class _SocketAddress(ctypes.Structure):
        _fields_ = [
            ("lpSockaddr", ctypes.c_void_p),
            ("iSockaddrLength", ctypes.c_int),
        ]

    class _UnicastAddress(ctypes.Structure):
        pass

    _UnicastAddress._fields_ = [
        ("Alignment", ctypes.c_ulonglong),
        ("Next", ctypes.POINTER(_UnicastAddress)),
        ("Address", _SocketAddress),
    ]

    class _AdapterAddresses(ctypes.Structure):
        pass

    _AdapterAddresses._fields_ = [
        ("Length", wintypes.ULONG),
        ("IfIndex", wintypes.ULONG),
        ("Next", ctypes.POINTER(_AdapterAddresses)),
        ("AdapterName", ctypes.c_char_p),
        ("FirstUnicastAddress", ctypes.POINTER(_UnicastAddress)),
        ("FirstAnycastAddress", ctypes.c_void_p),
        ("FirstMulticastAddress", ctypes.c_void_p),
        ("FirstDnsServerAddress", ctypes.c_void_p),
        ("DnsSuffix", ctypes.c_wchar_p),
        ("Description", ctypes.c_wchar_p),
        ("FriendlyName", ctypes.c_wchar_p),
        ("PhysicalAddress", ctypes.c_ubyte * 8),
        ("PhysicalAddressLength", wintypes.ULONG),
        ("Flags", wintypes.ULONG),
        ("Mtu", wintypes.ULONG),
        ("IfType", wintypes.ULONG),
        ("OperStatus", wintypes.ULONG),
    ]

    class _SockaddrIn(ctypes.Structure):
        _fields_ = [
            ("sin_family", wintypes.USHORT),
            ("sin_port", wintypes.USHORT),
            ("sin_addr", ctypes.c_ubyte * 4),
            ("sin_zero", ctypes.c_ubyte * 8),
        ]


def _windows_addresses() -> list[LanAddress]:
    try:
        api = ctypes.WinDLL("iphlpapi")
        api.GetAdaptersAddresses.argtypes = [
            wintypes.ULONG,
            wintypes.ULONG,
            ctypes.c_void_p,
            ctypes.POINTER(_AdapterAddresses),
            ctypes.POINTER(wintypes.ULONG),
        ]
        api.GetAdaptersAddresses.restype = wintypes.ULONG
    except (AttributeError, OSError):
        return _fallback_addresses()

    flags = (
        _GAA_FLAG_SKIP_ANYCAST
        | _GAA_FLAG_SKIP_MULTICAST
        | _GAA_FLAG_SKIP_DNS_SERVER
    )
    size = wintypes.ULONG(15 * 1024)
    buffer = None
    for _ in range(3):
        buffer = ctypes.create_string_buffer(size.value)
        code = api.GetAdaptersAddresses(
            2,  # AF_INET
            flags,
            None,
            ctypes.cast(buffer, ctypes.POINTER(_AdapterAddresses)),
            ctypes.byref(size),
        )
        if code == 0:
            break
        if code != _ERROR_BUFFER_OVERFLOW:
            return _fallback_addresses()
    else:
        return _fallback_addresses()

    found: list[LanAddress] = []
    adapter = ctypes.cast(buffer, ctypes.POINTER(_AdapterAddresses))
    while adapter:
        entry = adapter.contents
        name = entry.FriendlyName or entry.Description or ""
        kind = _kind_of(entry.IfType, name)
        if kind is not None and entry.OperStatus == _IF_STATUS_UP:
            unicast = entry.FirstUnicastAddress
            while unicast:
                ip = _sockaddr_ipv4(unicast.contents.Address)
                if ip and is_lan_ip(ip):
                    found.append(LanAddress(ip, name, kind))
                unicast = unicast.contents.Next
        adapter = entry.Next
    return found


def _sockaddr_ipv4(address) -> str | None:
    if not address.lpSockaddr:
        return None
    try:
        sockaddr = ctypes.cast(
            address.lpSockaddr, ctypes.POINTER(_SockaddrIn)
        ).contents
    except (ValueError, OSError):
        return None
    if sockaddr.sin_family != socket.AF_INET:
        return None
    return ".".join(str(part) for part in sockaddr.sin_addr)
