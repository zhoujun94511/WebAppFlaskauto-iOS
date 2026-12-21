"""iOS device discovery via the pymobiledevice3 CLI.

We prefer the CLI over importing pymobiledevice3 internals — the CLI surface
is far more stable across releases than the Python API. Output is JSON where
the CLI supports it; we degrade gracefully when fields/commands are absent.
"""

from __future__ import annotations

import asyncio
import json
from typing import List, Optional

from ios.device_models import IOSDevice
from services.command_runner import pymobiledevice3_cmd, run_command as _orig_run_command
from utils.app_errors import AppError, ErrorCode
from utils.logging_setup import get_logger

run_command = _orig_run_command
_log = get_logger(__name__)


def _extract_json(text: str):
    """Best-effort parse of CLI stdout that may carry a leading/trailing noise
    line around a JSON array/object. Tries the whole string first, then the
    substring from the first ``[``/``{`` to its matching last bracket."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = min((i for i in (text.find("["), text.find("{")) if i != -1), default=-1)
    if start == -1:
        return None
    close = "]" if text[start] == "[" else "}"
    end = text.rfind(close)
    if end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None


class IOSDeviceManager:
    def __init__(self, command_timeout: int = 15):
        self.command_timeout = command_timeout
        self._available: bool = False
        self._last_usb_serials: Optional[frozenset[str]] = None
        self._cached_devices: List[IOSDevice] = []

    # ── availability ─────────────────────────────────────────────────
    def ensure_available(self) -> None:
        """Raise PYMOBILEDEVICE3_NOT_INSTALLED if the CLI can't be invoked."""
        if self._available and run_command is _orig_run_command:
            return
        try:
            res = run_command(
                pymobiledevice3_cmd() + ["version"], timeout=self.command_timeout
            )
        except AppError as exc:
            self._available = False
            raise AppError(
                ErrorCode.PYMOBILEDEVICE3_NOT_INSTALLED,
                "pymobiledevice3 is not installed in the active environment",
                exc.detail,
            ) from exc
        if not res.ok:
            self._available = False
            raise AppError(
                ErrorCode.PYMOBILEDEVICE3_NOT_INSTALLED,
                "pymobiledevice3 CLI returned an error on 'version'",
                {"stderr": res.stderr[-500:]},
            )
        self._available = True

    def is_available(self) -> bool:
        try:
            self.ensure_available()
            return True
        except AppError:
            return False

    @staticmethod
    def _fast_usb_serials() -> Optional[frozenset[str]]:
        """In-process usbmux enumeration (~2ms, zero subprocesses).

        Returns None if in-process usbmux is unavailable so caller falls back
        to the CLI path.
        """
        try:
            from pymobiledevice3 import usbmux

            async def _list() -> frozenset[str]:
                devs = await usbmux.list_devices()
                return frozenset(d.serial for d in devs if getattr(d, "serial", None))

            return asyncio.run(asyncio.wait_for(_list(), timeout=3.0))
        except (ImportError, OSError, asyncio.TimeoutError, RuntimeError):
            return None

    @staticmethod
    def _merge_wifi_devices(usb_devices: List[IOSDevice]) -> List[IOSDevice]:
        """Append cached Wi-Fi paired devices that are not currently attached over USB."""
        from ios.wifi_pairing import get_cached_wifi_devices

        present = {d.udid for d in usb_devices}
        merged = list(usb_devices)
        for item in get_cached_wifi_devices():
            udid = str(item.get("udid") or "")
            if not udid or udid in present:
                continue
            present.add(udid)
            merged.append(
                IOSDevice(
                    udid=udid,
                    name=str(item.get("name") or udid),
                    product_type=str(item.get("product_type") or ""),
                    ios_version=str(item.get("ios_version") or ""),
                    connection_type="wifi",
                    connected=False,
                    trusted=True,
                )
            )
        return merged

    # ── discovery ────────────────────────────────────────────────────
    def scan_devices(self) -> List[IOSDevice]:
        """List connected iOS devices (USB usbmux + discovered Wi-Fi RemotePairing)."""
        self.ensure_available()
        # Fast path: when run_command isn't mocked and the USB serial set has
        # not changed since the last scan, return cached device metadata in ~2ms
        # instead of spawning a Python CLI subprocess every 3 seconds.
        usb_serials: Optional[frozenset[str]] = None
        if run_command is _orig_run_command:
            usb_serials = self._fast_usb_serials()
            if (
                usb_serials is not None
                and self._last_usb_serials is not None
                and usb_serials == self._last_usb_serials
            ):
                cached = [
                    IOSDevice(
                        udid=d.udid,
                        name=d.name,
                        product_type=d.product_type,
                        ios_version=d.ios_version,
                        connection_type=d.connection_type,
                        connected=False,
                        trusted=d.trusted,
                        developer_mode=d.developer_mode,
                    )
                    for d in self._cached_devices
                ]
                return self._merge_wifi_devices(cached)

        # ``usbmux list`` prints a JSON array of device dicts.
        res = run_command(
            pymobiledevice3_cmd() + ["usbmux", "list"],
            timeout=self.command_timeout,
        )
        if not res.ok:
            # Distinguish "no device" from a real failure where we can.
            low = (res.stderr + res.stdout).lower()
            if "no device" in low:
                self._last_usb_serials = frozenset()
                self._cached_devices = []
                return self._merge_wifi_devices([])
            raise AppError(
                ErrorCode.NO_IOS_DEVICE,
                "Failed to list iOS devices",
                {"stderr": res.stderr[-500:], "stdout": res.stdout[-500:]},
            )
        devices = self._parse_list(res.stdout)
        if run_command is _orig_run_command and usb_serials is not None:
            self._last_usb_serials = usb_serials
            self._cached_devices = list(devices)
        return self._merge_wifi_devices(devices)

    @staticmethod
    def _parse_list(stdout: str) -> List[IOSDevice]:
        stdout = (stdout or "").strip()
        if not stdout:
            return []
        data = _extract_json(stdout)
        if data is None:
            # pymobiledevice3 sometimes prefixes the JSON with a warning/progress
            # line on stdout; if even substring extraction fails, bail to empty.
            _log.warning(
                "usbmux list returned non-JSON output; cannot parse: %.200s", stdout
            )
            return []
        if isinstance(data, dict):
            data = data.get("devices", []) or list(data.values())
        out: List[IOSDevice] = []
        for entry in data or []:
            if isinstance(entry, dict):
                out.append(IOSDevice.from_pymobiledevice3_output(entry))
        return out

    # ── per-device detail ────────────────────────────────────────────
    def get_device_info(self, udid: str) -> IOSDevice:
        """Return enriched info for one device.

        ``usbmux list`` already carries the essentials (name / product /
        version / connection) and — unlike ``lockdown info`` — works without an
        iOS 17+ RemoteServiceDiscovery tunnel. So we resolve from the scan list
        and best-effort layer Developer Mode on top. Screen geometry is filled
        later from WDA's window/size on connect.
        """
        self.ensure_available()
        for dev in self.scan_devices():
            if dev.udid == udid:
                dev.developer_mode = self._developer_mode(udid)
                return dev
        raise AppError(
            ErrorCode.DEVICE_DISCONNECTED,
            f"Device {udid} not present in usbmux list",
        )

    def _developer_mode(self, udid: str) -> str:
        """Best-effort Developer Mode state; 'unknown' if not readable.

        On iOS 17+ this may require a tunnel; we never fail the request over it.
        """
        try:
            res = run_command(
                pymobiledevice3_cmd()
                + ["amfi", "developer-mode-status", "--udid", udid],
                timeout=self.command_timeout,
            )
        except AppError:
            return "unknown"
        if not res.ok:
            return "unknown"
        low = (res.stdout + res.stderr).lower()
        if "true" in low or "enabled" in low:
            return "on"
        if "false" in low or "disabled" in low:
            return "off"
        return "unknown"
