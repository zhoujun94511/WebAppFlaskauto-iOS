"""Rich per-device info for the QuickInfo card (iOS).

Pulls lockdown public values over usbmux (no iOS-17 tunnel needed — verified:
`pymobiledevice3 lockdown info` returns ~80 keys without a tunnel) and layers on
runtime state we already track (connection, screen geometry, dev-mode, trusted).
Battery / storage are best-effort (often unreadable over plain lockdown on
iOS 17+); when missing the frontend simply hides those rings.

Mirrors the field shape of the Android project's `services/device_info.py` so the
frontend QuickInfo card is shared-shaped across platforms.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from typing import Optional

from ios.wifi_pairing import is_wifi_paired
from services.command_runner import pymobiledevice3_cmd, run_command
from utils.app_errors import AppError, ErrorCode
from utils.logging_setup import get_logger

_log = get_logger(__name__)

from ios.device_marketing import marketing_name


def _lockdown_values(udid: str, domain: Optional[str] = None) -> dict:
    cmd = pymobiledevice3_cmd() + ["lockdown", "info", "--udid", udid]
    if domain:
        cmd += ["--domain", domain]
    try:
        res = run_command(cmd, timeout=15)
        if res.ok and res.stdout.strip():
            return json.loads(res.stdout)
    except (AppError, ValueError, json.JSONDecodeError) as exc:
        _log.debug("lockdown info%s failed for %s: %s",
                   f" [{domain}]" if domain else "", udid, exc)
    return {}


def _gather_inproc(udid: str) -> tuple[dict, dict, dict]:
    """Fetch (all_values, battery, disk) over a SINGLE in-process lockdown
    connection. ~20× faster than spawning three CLI subprocesses (each of which
    re-pays Python startup + import + a fresh lockdown handshake): all_values
    arrives with they connect, and the two domain reads are ~8ms on the same wire.
    Raises on any failure so the caller can fall back to the subprocess path.
    """
    from pymobiledevice3.exceptions import PyMobileDevice3Exception
    from pymobiledevice3.lockdown import create_using_usbmux  # already resident

    # Errors that a best-effort lockdown read/close may raise — pymobiledevice3's
    # own hierarchy plus the transport/parse errors that surface through it.
    _read_errs = (PyMobileDevice3Exception, OSError, ValueError, KeyError)

    async def _run() -> tuple[dict, dict, dict]:
        # autopair=False: a failed StartSession must not mint a new host
        # certificate. pair() rewrites the pair record and drops the lockdown
        # session the go-ios tunnel is opening at the same time.
        ld = await create_using_usbmux(serial=udid, autopair=False)
        try:
            allv = dict(ld.all_values or {})

            async def _domain(dom: str) -> dict:
                try:
                    r = ld.get_value(domain=dom)
                    r = await r if inspect.isawaitable(r) else r
                    return dict(r or {})
                except _read_errs:  # best-effort: battery/disk often unreadable
                    return {}

            return allv, await _domain("com.apple.mobile.battery"), await _domain("com.apple.disk_usage")
        finally:
            try:
                res = ld.close()
                if inspect.isawaitable(res):
                    await res
            except (PyMobileDevice3Exception, OSError):
                pass

    return asyncio.run(asyncio.wait_for(_run(), timeout=12.0))


def _gather_from_rsd(udid: str) -> Optional[tuple[dict, dict, dict]]:
    """Best-effort device info over an active CoreDevice RSD session (works over Wi-Fi)."""
    try:
        from services import get_adapter

        sess = get_adapter().active_rsd_session(udid)
    except (ImportError, RuntimeError, AttributeError):
        return None
    if sess is None or sess.rsd is None:
        return None
    allv = dict(getattr(sess.rsd, "all_values", None) or {})
    return allv, {}, {}


def _gather(udid: str) -> tuple[dict, dict, dict]:
    """Return (values, battery, disk). Prefers one in-process lockdown
    connection (or active Wi-Fi RSD session); on any error falls back to the
    slower-but-proven per-domain subprocess CLI."""
    from services.runtime_state import state

    dev = state.get_device(udid)
    if dev is not None and dev.connection_type == "wifi":
        rsd_res = _gather_from_rsd(udid)
        if rsd_res is not None:
            return rsd_res
    try:
        return _gather_inproc(udid)
    except Exception as exc:
        rsd_res = _gather_from_rsd(udid)
        if rsd_res is not None:
            return rsd_res
        _log.debug("in-process lockdown failed for %s (%s); using subprocess CLI", udid, exc)
        return (
            _lockdown_values(udid),
            _lockdown_values(udid, "com.apple.mobile.battery"),
            _lockdown_values(udid, "com.apple.disk_usage"),
        )


def _int(v) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def collect(udid: str) -> dict:
    """Return a structured info dict for the device. Raises if not present."""
    from services.runtime_state import state  # lazy: avoid import cycle

    vals, batt, disk = _gather(udid)
    dev = state.get_device(udid)
    if not vals and not dev:
        raise AppError(ErrorCode.DEVICE_DISCONNECTED, f"No info for {udid}")

    product_type = vals.get("ProductType") or (dev.product_type if dev else "")
    info: dict = {
        "udid": udid,
        "name": vals.get("DeviceName") or (dev.name if dev else ""),
        "product_type": product_type,
        "marketing": marketing_name(product_type),
        "ios_version": vals.get("ProductVersion") or (dev.ios_version if dev else ""),
        "build": vals.get("BuildVersion", ""),
        "model_number": vals.get("ModelNumber", ""),
        "hardware_model": vals.get("HardwareModel", ""),
        "cpu_arch": vals.get("CPUArchitecture", ""),
        "serial": vals.get("SerialNumber", ""),
        "activation_state": vals.get("ActivationState", ""),
        "imei": vals.get("InternationalMobileEquipmentIdentity", ""),
        "imei2": vals.get("InternationalMobileEquipmentIdentity2", ""),
        "wifi_mac": vals.get("WiFiAddress", ""),
        "bt_mac": vals.get("BluetoothAddress", ""),
        "ethernet_mac": vals.get("EthernetAddress", ""),
        "region": vals.get("RegionInfo", ""),
        "timezone": vals.get("TimeZone", ""),
        "phone_number": vals.get("PhoneNumber", ""),
        "device_class": vals.get("DeviceClass", ""),
        "connection": dev.connection_type if dev else "usb",
        "wifi_paired": is_wifi_paired(udid),
        "developer_mode": dev.developer_mode if dev else "unknown",
        "trusted": bool(dev.trusted) if dev else False,
        "wda_running": bool(dev.wda_running) if dev else False,
        "streaming": bool(dev.streaming) if dev else False,
    }
    if dev and dev.screen_width and dev.screen_height:
        info["resolution"] = {"w": dev.screen_width, "h": dev.screen_height}

    # ── best-effort metrics (hidden by the UI when absent) ──────────────
    level = _int(batt.get("BatteryCurrentCapacity"))
    if level is not None:
        info["battery"] = {"level": level, "charging": bool(batt.get("BatteryIsCharging"))}

    total = _int(disk.get("TotalDiskCapacity") or disk.get("TotalDataCapacity"))
    avail = _int(disk.get("TotalDataAvailable"))
    if total and avail is not None:
        info["storage"] = {"used": total - avail, "total": total}

    return info
