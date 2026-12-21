"""Full Wi-Fi RemotePairing lifecycle for iOS 17+/27+ (pure pymobiledevice3, zero admin).

1. ``prepare_wifi(udid)`` (one-time USB):
   - Enables ``EnableWifiConnections`` via lockdown;
   - Runs promptless ``RemotePairingLockdownService`` pair-setup to write
     ``~/.pymobiledevice3/remote_<udid>.plist`` (with ``peer_alt_irk``);
   - Saves basic device metadata (name / ProductType / iOS version) into
     ``data/wifi_devices.json`` so unplugged Wi-Fi discovery retains model info.
2. ``discover_wifi_devices(timeout)``:
   - Scans pure-Python mDNS ``_remotepairing._tcp.local.`` via
     ``pymobiledevice3.remote.tunnel_service.browse_remotepairing`` and matches
     ``authTag`` against paired ``peer_alt_irk`` records;
   - Also checks ``usbmux.list_devices()`` for ``Network`` entries;
   - Updates an in-memory TTL cache so ``DeviceManager.scan_devices()`` can
     surface Wi-Fi devices with zero polling overhead.
3. ``WifiUserspaceRsdTunnel(udid)``:
   - Establishes userspace TCP/IP RSD tunnel over Wi-Fi RemotePairing using
     ``get_remote_pairing_tunnel_services`` + ``UserspaceTun`` +
     ``UserspaceDialPlane`` — identical RSD interface to USB ``UserspaceRsdTunnel``.
"""

from __future__ import annotations

import asyncio
import json
import socket
import struct
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Awaitable, Callable, cast

from utils.app_errors import ErrorCode, classify_ios_error
from utils.logging_setup import get_logger

_log = get_logger(__name__)
_META_PATH = Path(__file__).resolve().parent.parent / "data" / "wifi_devices.json"
_CACHE_LOCK = threading.Lock()
_WIFI_CACHE: dict[str, dict[str, Any]] = {}
_WIFI_CACHE_TS = 0.0
_WIFI_CACHE_TTL = 45.0
_BONJOUR_PATCHED = False
_WIFI_TUNNEL_REFS = 0


def _acquire_userspace_tunnel(tunnel_service_mod: Any) -> None:
    global _WIFI_TUNNEL_REFS
    with _CACHE_LOCK:
        _WIFI_TUNNEL_REFS += 1
        tunnel_service_mod.USE_USERSPACE_TUNNEL = True


def _release_userspace_tunnel(tunnel_service_mod: Any) -> None:
    global _WIFI_TUNNEL_REFS
    with _CACHE_LOCK:
        _WIFI_TUNNEL_REFS = max(0, _WIFI_TUNNEL_REFS - 1)
        if _WIFI_TUNNEL_REFS == 0:
            tunnel_service_mod.USE_USERSPACE_TUNNEL = False


def _ipv4_iface_addrs() -> list[str]:
    """Return all active non-loopback, non-APIPA IPv4 addresses on this host."""
    addrs: list[str] = []
    try:
        import ifaddr

        for adapter in ifaddr.get_adapters():
            for ip in adapter.ips:
                if isinstance(ip.ip, str) and not ip.ip.startswith(("127.", "169.254.", "0.")):
                    if ip.ip not in addrs:
                        addrs.append(ip.ip)
    except (ImportError, OSError) as exc:
        _log.debug("ifaddr scan skipped: %s", exc)
    return addrs


def _ensure_multihomed_bonjour() -> None:
    """Fix pymobiledevice3.bonjour IPv4 mDNS on multi-homed Windows hosts (Ethernet + Wi-Fi).

    Upstream ``_bind_ipv4`` joins 224.0.0.251 only on ``0.0.0.0`` (default route) and
    ``_send_query_all`` sends without ``IP_MULTICAST_IF``, so when both Ethernet and Wi-Fi
    are connected, mDNS queries never leave the Wi-Fi adapter.
    """
    global _BONJOUR_PATCHED
    with _CACHE_LOCK:
        if _BONJOUR_PATCHED:
            return
        try:
            from pymobiledevice3 import bonjour as bj
        except ImportError:
            return
        orig_bind_v4 = getattr(bj, "_bind_ipv4", None)
        orig_send_all = getattr(bj, "_send_query_all", None)
        if not callable(orig_bind_v4) or not callable(orig_send_all):
            return

        async def _bind_ipv4_all(queue):
            transport, sock = await orig_bind_v4(queue)
            for ipv4 in _ipv4_iface_addrs():
                try:
                    mreq = struct.pack(
                        "=4s4s", socket.inet_aton(bj.MDNS_MCAST_V4), socket.inet_aton(ipv4)
                    )
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                except OSError:
                    continue
            return transport, sock

        async def _send_query_all_ifaces(transports, pkt: bytes) -> int:
            sent = 0
            ipv4s = _ipv4_iface_addrs()
            for transport, sock in transports:
                if sock.family == socket.AF_INET:
                    ok = False
                    for ipv4 in ipv4s:
                        try:
                            sock.setsockopt(
                                socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ipv4)
                            )
                            transport.sendto(pkt, (bj.MDNS_MCAST_V4, bj.MDNS_PORT))
                            sent += 1
                            ok = True
                        except OSError:
                            continue
                    if not ok:
                        transport.sendto(pkt, (bj.MDNS_MCAST_V4, bj.MDNS_PORT))
                        sent += 1
                else:
                    for ifindex, _ in socket.if_nameindex():
                        with suppress(OSError):
                            transport.sendto(pkt, (bj.MDNS_MCAST_V6, bj.MDNS_PORT, 0, ifindex))
                            sent += 1
            return sent

        for attr_name, fn in (
            ("_bind_ipv4", _bind_ipv4_all),
            ("_send_query_all", _send_query_all_ifaces),
        ):
            setattr(bj, attr_name, fn)
        _BONJOUR_PATCHED = True


def _load_meta() -> dict[str, dict[str, Any]]:
    try:
        if _META_PATH.exists():
            raw = json.loads(_META_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
    except (OSError, ValueError):
        pass
    return {}


def _save_meta(udid: str, info: dict[str, Any]) -> None:
    try:
        _META_PATH.parent.mkdir(parents=True, exist_ok=True)
        meta = _load_meta()
        prev = meta.get(udid) if isinstance(meta.get(udid), dict) else {}
        prev.update({k: v for k, v in info.items() if v})
        meta[udid] = prev
        _META_PATH.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        _log.debug("wifi metadata save skipped: %s", exc)


def _remove_meta(udid: str) -> None:
    try:
        if not _META_PATH.exists():
            return
        meta = _load_meta()
        if udid in meta:
            meta.pop(udid, None)
            _META_PATH.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        _log.debug("wifi metadata remove skipped: %s", exc)


def _remote_pair_record_path(udid: str) -> Path:
    return Path.home() / ".pymobiledevice3" / f"remote_{udid}.plist"


def is_wifi_paired(udid: str) -> bool:
    """Return True when a local RemotePairing record exists for ``udid``."""
    return _remote_pair_record_path(udid).exists()


def disable_wifi(udid: str) -> dict:
    """Disable Wi-Fi sync on device (if reachable via USB) and revoke local RemotePairing record."""

    async def _turn_off_lockdown() -> bool:
        from pymobiledevice3.lockdown import create_using_usbmux

        lockdown = await create_using_usbmux(serial=udid, autopair=False)
        try:
            await lockdown.set_value(
                value=False,
                domain="com.apple.mobile.wireless_lockdown",
                key="EnableWifiConnections",
            )
            return True
        finally:
            with suppress(Exception):
                await lockdown.close()

    lockdown_updated = False
    try:
        lockdown_updated = asyncio.run(asyncio.wait_for(_turn_off_lockdown(), timeout=8.0))
    except Exception as exc:  # noqa: BLE001 — device may already be unplugged from USB
        _log.debug("disable_wifi lockdown skipped for %s: %s", udid[:8], exc)

    pair_removed = False
    rec_path = _remote_pair_record_path(udid)
    try:
        if rec_path.exists():
            rec_path.unlink()
            pair_removed = True
    except OSError as exc:
        _log.warning("failed to remove remote pair record %s: %s", rec_path, exc)

    _remove_meta(udid)
    with _CACHE_LOCK:
        _WIFI_CACHE.pop(udid, None)

    _log.info(
        "wifi disabled for %s (lockdown_updated=%s, pair_record_removed=%s)",
        udid[:8],
        lockdown_updated,
        pair_removed,
    )
    return {
        "udid": udid,
        "wifi_enabled": False,
        "lockdown_updated": lockdown_updated,
        "pair_record_removed": pair_removed,
    }


def prepare_wifi(udid: str) -> dict:
    """One-time USB setup: enable Wi-Fi connections + create RemotePairing record."""

    async def _enable() -> dict:
        from pymobiledevice3.exceptions import RemotePairingCompletedError
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.remote.tunnel_service import RemotePairingLockdownService

        lockdown = await create_using_usbmux(serial=udid, autopair=False)
        try:
            await lockdown.set_value(
                value=True,
                domain="com.apple.mobile.wireless_lockdown",
                key="EnableWifiConnections",
            )
            name = str(await lockdown.get_value(key="DeviceName") or "")
            product_type = str(await lockdown.get_value(key="ProductType") or "")
            ios_version = str(await lockdown.get_value(key="ProductVersion") or "")

            paired = False
            rp = None
            try:
                rp = await RemotePairingLockdownService.create(lockdown)
                await rp.connect(autopair=True)
                paired = True
            except RemotePairingCompletedError:
                paired = True
            except Exception as rp_exc:  # noqa: BLE001 — iOS < 17 may lack remotepairingdeviced
                _log.debug("RemotePairingLockdownService skipped for %s: %s", udid[:8], rp_exc)
            finally:
                if rp is not None:
                    with suppress(Exception):
                        await rp.close()

            _save_meta(
                udid,
                {
                    "udid": udid,
                    "name": name,
                    "product_type": product_type,
                    "ios_version": ios_version,
                },
            )
            return {
                "udid": udid,
                "device_name": name,
                "wifi_enabled": True,
                "remote_paired": paired,
            }
        finally:
            with suppress(Exception):
                await lockdown.close()

    try:
        res = asyncio.run(asyncio.wait_for(_enable(), timeout=15.0))
        _log.info("wifi prepared for %s (remote_paired=%s)", udid[:8], res.get("remote_paired"))
        return res
    except Exception as exc:  # noqa: BLE001
        raise classify_ios_error(
            exc, default_code=ErrorCode.COREDEVICE_ERROR, context="开启 Wi-Fi 连接失败"
        ) from exc


def discover_wifi_devices(timeout: float = 2.5) -> list[dict]:
    """Discover paired iOS devices reachable over Wi-Fi (mDNS RemotePairing + usbmux Network)."""
    _ensure_multihomed_bonjour()

    async def _scan() -> list[dict]:
        from pymobiledevice3 import usbmux
        from pymobiledevice3.remote import tunnel_service as ts

        meta = _load_meta()
        found: dict[str, dict[str, Any]] = {}

        # 1. Pure-Python mDNS RemotePairing discovery (iOS 17+/27+ zero-Bonjour)
        alt_irks: dict[str, bytes] = {}
        with suppress(Exception):
            for rec_id, _path, rec in ts.iter_remote_pair_records_by_identifier():
                alt_irk = rec.get(ts.PEER_ALT_IRK_KEY)
                if alt_irk:
                    alt_irks[rec_id] = alt_irk
        match_record = getattr(ts, "_match_remote_pair_record", None)
        if alt_irks and callable(match_record):
            with suppress(Exception):
                answers = await ts.browse_remotepairing(timeout=timeout)
                for ans in answers:
                    matched = match_record(ans, alt_irks)
                    if not isinstance(matched, str) or not matched:
                        continue
                    ips = [str(a.full_ip) for a in (ans.addresses or [])]
                    m = meta.get(matched) or {}
                    found[matched] = {
                        "udid": matched,
                        "connection_type": "wifi",
                        "ip": ips[0] if ips else "",
                        "port": int(ans.port or 0),
                        "name": m.get("name") or matched,
                        "product_type": m.get("product_type") or "",
                        "ios_version": m.get("ios_version") or "",
                    }

        # 2. usbmux Network entries (e.g. when Apple Mobile Device / Bonjour sees Wi-Fi sync)
        with suppress(Exception):
            devs = await usbmux.list_devices()
            for dev in devs:
                conn_type = str(getattr(dev, "connection_type", "") or "")
                serial = str(getattr(dev, "serial", "") or "")
                if serial and conn_type.lower() == "network" and serial not in found:
                    m = meta.get(serial) or {}
                    found[serial] = {
                        "udid": serial,
                        "connection_type": "wifi",
                        "ip": "",
                        "port": 0,
                        "name": m.get("name") or serial,
                        "product_type": m.get("product_type") or "",
                        "ios_version": m.get("ios_version") or "",
                    }

        return list(found.values())

    try:
        items = asyncio.run(asyncio.wait_for(_scan(), timeout=timeout + 3.0))
    except (ImportError, OSError, asyncio.TimeoutError, RuntimeError):
        items = []

    with _CACHE_LOCK:
        global _WIFI_CACHE_TS
        _WIFI_CACHE.clear()
        for item in items:
            _WIFI_CACHE[item["udid"]] = item
        _WIFI_CACHE_TS = time.monotonic()
    return items


def get_cached_wifi_devices() -> list[dict[str, Any]]:
    """Return recently discovered Wi-Fi devices without blocking USB polling."""
    with _CACHE_LOCK:
        if not _WIFI_CACHE or (time.monotonic() - _WIFI_CACHE_TS) > _WIFI_CACHE_TTL:
            return []
        return list(_WIFI_CACHE.values())


class WifiUserspaceRsdTunnel:
    """Userspace RSD tunnel over Wi-Fi RemotePairing (same ``aopen/aclose`` contract as USB)."""

    def __init__(self, serial: str, bonjour_timeout: float = 4.0):
        self.serial = serial
        self.bonjour_timeout = float(bonjour_timeout)
        self.rsd = None
        self._cleanups: list[Callable[[], Awaitable[Any]]] = []
        self._acquired_flag = False

    @staticmethod
    async def _run_cleanups(cleanups: list[Callable[[], Awaitable[Any]]]) -> None:
        while cleanups:
            cb = cleanups.pop()
            with suppress(Exception):
                await cb()

    async def aopen(self):
        _ensure_multihomed_bonjour()
        from pymobiledevice3.exceptions import PyMobileDevice3Exception
        from pymobiledevice3.remote import tunnel_service
        from pymobiledevice3.remote.remote_service_discovery import RemoteServiceDiscoveryService
        from pymobiledevice3.remote.userspace_tunnel import UserspaceDialPlane, UserspaceTun

        services = await tunnel_service.get_remote_pairing_tunnel_services(
            bonjour_timeout=self.bonjour_timeout,
            udid=self.serial,
        )
        if not services:
            raise PyMobileDevice3Exception(
                "未在局域网 Wi-Fi 发现该设备，请确认手机与电脑在同一 Wi-Fi 且已解锁，并先插线点击「开启 Wi-Fi」"
            )
        provider = services[0]
        _acquire_userspace_tunnel(tunnel_service)
        self._acquired_flag = True
        cleanups: list[Callable[[], Awaitable[Any]]] = []
        try:
            cleanups.append(provider.close)
            tunnel_cm = provider.start_tcp_tunnel()
            tunnel_result = await tunnel_cm.__aenter__()
            cleanups.append(lambda cm=tunnel_cm: cm.__aexit__(None, None, None))
            tun = cast(UserspaceTun, tunnel_result.client.tun)
            tun.set_peer(tunnel_result.address)
            dial_cm = UserspaceDialPlane(tun, tunnel_result.address)
            dial_plane = await dial_cm.__aenter__()
            cleanups.append(lambda cm=dial_cm: cm.__aexit__(None, None, None))
            rsd = RemoteServiceDiscoveryService(
                (tunnel_result.address, tunnel_result.port),
                open_connection=dial_plane.dial,
                auxiliary_metadata=tunnel_result.auxiliary_metadata,
            )
            cleanups.append(rsd.close)
            await rsd.connect()
        except BaseException:
            await self._run_cleanups(cleanups)
            if self._acquired_flag:
                self._acquired_flag = False
                _release_userspace_tunnel(tunnel_service)
            raise

        self._cleanups = cleanups
        self.rsd = rsd
        _log.info("wifi userspace RSD established for %s (%s)", self.serial[:8], tunnel_result.address)
        return rsd

    async def aclose(self) -> None:
        from pymobiledevice3.remote import tunnel_service

        await self._run_cleanups(self._cleanups)
        self.rsd = None
        if self._acquired_flag:
            self._acquired_flag = False
            _release_userspace_tunnel(tunnel_service)
