"""WDA-free CoreDevice controller (touch, keyboard, buttons, clipboard, apps, screenshot).

Implements the same control surface as :class:`ios.wda_controller.WDAController`
so :class:`services.ios_control_service.IOSControlService` works identically
without WebDriverAgent on iOS 27+.
"""

from __future__ import annotations

import asyncio
import os
import signal as signal_mod
import struct
import time
from contextlib import suppress
from typing import Any, List, Optional, Tuple
from urllib.parse import unquote

from ios.core_device_session import CoreDeviceSession
from utils.app_errors import AppError, ErrorCode
from utils.logging_setup import get_logger

_log = get_logger(__name__)

# HID Consumer Page (0x0C) usage codes + hold duration in seconds
_BUTTON_MAP: dict[str, tuple[int, int, float]] = {
    "home": (0x0C, 0x40, 0.05),
    "lock": (0x0C, 0x30, 0.08),
    "eject": (0x0C, 0xB8, 0.05),
    "brightnessdown": (0x0C, 0x70, 0.025),
    "brightnessup": (0x0C, 0x6F, 0.025),
    "volumeup": (0x0C, 0xE9, 0.05),
    "volumedown": (0x0C, 0xEA, 0.05),
}

# USB HID keyboard usages (US layout) for special control keys and Cmd+V paste
_KEY_CMD = 0xE3
_KEY_SHIFT = 0xE1
_KEY_ENTER = 0x28
_KEY_V = 0x19
_SPECIAL_KEY_USAGE: dict[str, int] = {
    "\b": 0x2A,  # Backspace
    "\n": 0x28,  # Return
    "\t": 0x2B,  # Tab
    " ": 0x2C,   # Space
}

_PLAIN_CHARS = "1234567890-=[]\\;',./`"
_SHIFT_CHARS = '!@#$%^&*()_+{}|:"<>?~'
_PLAIN_USAGES = (
    0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27,
    0x2D, 0x2E, 0x2F, 0x30, 0x31, 0x33, 0x34, 0x36, 0x37, 0x38, 0x35,
)


def char_to_hid_usages(ch: str) -> Optional[list[int]]:
    """Map a single US-ASCII character to HID keyboard usage codes."""
    if not ch or len(ch) != 1:
        return None
    if "a" <= ch <= "z":
        return [0x04 + (ord(ch) - ord("a"))]
    if "A" <= ch <= "Z":
        return [_KEY_SHIFT, 0x04 + (ord(ch) - ord("A"))]
    if ch in _SPECIAL_KEY_USAGE:
        return [_SPECIAL_KEY_USAGE[ch]]
    idx = _PLAIN_CHARS.find(ch)
    if idx >= 0:
        return [_PLAIN_USAGES[idx]]
    idx = _SHIFT_CHARS.find(ch)
    if idx >= 0:
        return [_KEY_SHIFT, _PLAIN_USAGES[idx]]
    return None


def passcode_key_reports(raw: str) -> list[list[int]]:
    """Convert a device passcode (<=32 US chars) into HID key reports.

    4- or 6-digit numeric passcodes auto-submit on iOS; alphanumeric passcodes
    append Return.
    """
    cleaned = "".join(c for c in (raw or "") if c not in "\r\n\t" and char_to_hid_usages(c))[:32]
    reports = [char_to_hid_usages(c) for c in cleaned]
    out = [r for r in reports if r]
    is_auto_digits = cleaned.isdigit() and len(cleaned) in (4, 6)
    if cleaned and not is_auto_digits:
        out.append([_KEY_ENTER])
    return out


def relock_allowed(
    now: float,
    last_unlock: Optional[float],
    recent_attempts: list[float],
    *,
    max_in_30s: int = 3,
) -> bool:
    """Rate-limit automatic unlock attempts so a wrong passcode cannot lock out the device."""
    if last_unlock is not None and (now - last_unlock) < 1.0:
        return False
    recent_attempts[:] = [t for t in recent_attempts if (now - t) < 30.0]
    if len(recent_attempts) >= max_in_30s:
        return False
    recent_attempts.append(now)
    return True


def build_two_finger_report(
    touching: bool,
    p1: Tuple[int, int],
    p2: Tuple[int, int],
    timestamp: Optional[int] = None,
) -> bytes:
    """Build a 58-byte mainTouchscreen HID report carrying two finger contacts."""
    if timestamp is None:
        timestamp = time.monotonic_ns() & ((1 << 48) - 1)
    # Report ID 0x09, contact count=2, then two 8-byte contact blocks:
    # contact 0 (identity=0) + contact 1 (identity=1), padded to 58 bytes.
    state = 0xC2 if touching else 0x02
    c0 = bytes([0x05, state]) + struct.pack("<HH", p1[0] & 0xFFFF, p1[1] & 0xFFFF)
    c1 = bytes([0x06, state]) + struct.pack("<HH", p2[0] & 0xFFFF, p2[1] & 0xFFFF)
    body = bytes([0x09, 0x02]) + c0 + c1
    pad_len = max(0, 40 - len(body))
    return (
        body
        + (b"\x00" * pad_len)
        + b"\x02\x00\x00\x00"
        + timestamp.to_bytes(6, "little")
        + b"\x00" * 8
    )


def normalize_orientation(val: Any) -> str:
    """Normalize SpringBoard InterfaceOrientation enum/string to 4 canonical directions."""
    name = getattr(val, "name", str(val or "")).upper()
    if "UPSIDE" in name:
        return "PORTRAIT_UPSIDEDOWN"
    if "LANDSCAPE_RIGHT" in name or name.endswith("RIGHT"):
        return "LANDSCAPE_RIGHT"
    if "LANDSCAPE_LEFT" in name or name.endswith("LEFT") or "LANDSCAPE" in name:
        return "LANDSCAPE_LEFT"
    return "PORTRAIT"


def to_hid_point(
    x: float,
    y: float,
    width: int,
    height: int,
    orientation: str = "PORTRAIT",
) -> Tuple[int, int]:
    """Convert device coordinates into CoreDevice portrait 0..65535 u16 space."""
    w = max(1, int(width))
    h = max(1, int(height))
    orient = (orientation or "PORTRAIT").upper()
    if orient in ("LANDSCAPE", "LANDSCAPE_LEFT", "LANDSCAPE_RIGHT"):
        nx = max(0.0, min(1.0, float(x) / float(max(w, h))))
        ny = max(0.0, min(1.0, float(y) / float(min(w, h))))
        if orient == "LANDSCAPE_RIGHT":
            px, py = 1.0 - ny, nx
        else:
            px, py = ny, 1.0 - nx
    elif orient in ("UIA_DEVICE_ORIENTATION_PORTRAIT_UPSIDEDOWN", "PORTRAIT_UPSIDEDOWN"):
        px = 1.0 - max(0.0, min(1.0, float(x) / float(w)))
        py = 1.0 - max(0.0, min(1.0, float(y) / float(h)))
    else:
        px = max(0.0, min(1.0, float(x) / float(w)))
        py = max(0.0, min(1.0, float(y) / float(h)))
    return int(round(px * 65535)), int(round(py * 65535))


def _extract_url_path(obj: Any) -> str:
    """Extract a normalized filesystem path from CoreDevice URL/path fields."""
    if isinstance(obj, dict):
        for key in ("relative", "_0", "path", "url", "executableURL", "bundleURL"):
            if key in obj:
                val = _extract_url_path(obj[key])
                if val:
                    return val
        return ""
    if not obj:
        return ""
    s = unquote(str(obj)).strip()
    if s.startswith("file://"):
        s = s[7:]
    return s.rstrip("/")


def _norm_ios_path(path: str) -> str:
    """Normalize iOS /private/var symlink prefix so app & process paths compare equal."""
    p = (path or "").strip().rstrip("/")
    if p.startswith("/private/var/"):
        return p[len("/private"):]
    return p


def _parse_pid(raw_pid: Any) -> Optional[int]:
    if not raw_pid:
        return None
    try:
        return int(raw_pid)
    except (TypeError, ValueError):
        return None


def match_process_pids(
    procs: list[dict[str, Any]],
    bundle_id: str,
    app_bundle_path: str = "",
) -> list[int]:
    """Return all running PIDs belonging to ``bundle_id`` from CoreDevice process tokens."""
    norm_app = _norm_ios_path(app_bundle_path)
    pids: list[int] = []
    seen: set[int] = set()
    for item in procs or []:
        if not isinstance(item, dict):
            continue
        pid = _parse_pid(item.get("processIdentifier") or item.get("pid"))
        if pid is None or pid in seen:
            continue
        exe = _norm_ios_path(
            _extract_url_path(
                item.get("executableURL")
                or item.get("executable")
                or item.get("url")
                or item.get("path")
            )
        )
        matched = (
            item.get("bundleIdentifier") == bundle_id
            or bool(norm_app and exe and (exe == norm_app or exe.startswith(norm_app + "/")))
            or bool(bundle_id and exe and bundle_id in exe)
        )
        if matched:
            seen.add(pid)
            pids.append(pid)
    return pids


class CoreDeviceController:
    """Drop-in WDA-free controller backed by a shared :class:`CoreDeviceSession`."""

    backend_name = "coredevice"

    def __init__(self, session: CoreDeviceSession):
        self.session = session
        self.udid = session.udid
        self._screen_size: Optional[Tuple[int, int]] = None
        self._orientation: str = "PORTRAIT"
        self._dimmed: bool = False
        self._last_unlock_at: Optional[float] = None
        self._recent_unlocks: list[float] = []
        self._launched_pids: dict[str, int] = {}
        self._app_path_cache: dict[str, str] = {}

    def health_check(self) -> bool:
        return self.session.alive

    def create_session(self, force: bool = False) -> str:
        if force or not self.session.alive:
            self.session.start()
        return f"coredevice:{self.udid}"

    def _portrait_size(self) -> Tuple[int, int]:
        if self._screen_size:
            return self._screen_size

        # Fast path (~75ms): read iTunes ScreenWidth/Height over standalone
        # usbmux lockdown so we never block or contend with the RSD tunnel loop.
        async def _read_lockdown_size() -> Tuple[int, int]:
            from pymobiledevice3.lockdown import create_using_usbmux

            async def _inner() -> Tuple[int, int]:
                lockdown = await create_using_usbmux(serial=self.udid, autopair=False)
                try:
                    sw = await lockdown.get_value(domain="com.apple.mobile.iTunes", key="ScreenWidth")
                    sh = await lockdown.get_value(domain="com.apple.mobile.iTunes", key="ScreenHeight")
                    if sw and sh:
                        return min(int(sw), int(sh)), max(int(sw), int(sh))
                finally:
                    with suppress(Exception):
                        await lockdown.close()
                return 0, 0

            return await asyncio.wait_for(_inner(), timeout=3.0)

        coro = _read_lockdown_size()
        try:
            w, h = asyncio.run(coro)
            if w > 0 and h > 0:
                self._screen_size = (w, h)
                return w, h
        except (OSError, RuntimeError, asyncio.TimeoutError, ImportError):
            coro.close()

        # Fallback: probe exact pixel dimensions from CoreDevice ScreenCaptureService.
        async def _read_capture_size() -> Tuple[int, int]:
            from pymobiledevice3.remote.core_device.screen_capture_service import (
                ScreenCaptureService,
            )
            from utils.image_utils import image_size

            if self.session.rsd is None:
                return 0, 0
            async with ScreenCaptureService(self.session.rsd) as cap:
                res = await cap.capture_screenshot()
                data = res.get("image") if isinstance(res, dict) else res
                if data:
                    dims = image_size(bytes(data))
                    if dims and dims[0] > 0 and dims[1] > 0:
                        return min(int(dims[0]), int(dims[1])), max(int(dims[0]), int(dims[1]))
            return 0, 0

        with suppress(Exception):
            w, h = self.session.run(_read_capture_size(), timeout=6.0)
            if w > 0 and h > 0:
                self._screen_size = (w, h)
                return w, h
        return 0, 0

    def get_window_size(self) -> Tuple[int, int]:
        pw, ph = self._portrait_size()
        if not pw or not ph:
            return 0, 0
        if self._orientation in ("LANDSCAPE", "LANDSCAPE_LEFT", "LANDSCAPE_RIGHT"):
            return max(pw, ph), min(pw, ph)
        return min(pw, ph), max(pw, ph)

    def get_orientation(self) -> str:
        async def _read_orient() -> str:
            from pymobiledevice3.services.springboard import SpringBoardServicesService

            async with SpringBoardServicesService(self.session.rsd) as sb:
                val = await sb.get_interface_orientation()
                return normalize_orientation(val)

        with suppress(Exception):
            self._orientation = self.session.run(_read_orient(), timeout=6.0)
        return self._orientation

    def _require_media_stream(self) -> None:
        """backboardd silently drops UniversalHID touch reports when no CoreDevice
        media stream is open; raise an explicit error instead of fake success."""
        if not self.session.media_stream_active:
            raise AppError(
                ErrorCode.SCREEN_PROVIDER_FAILED,
                "免 WDA 触控需要实时 HEVC 画面流处于运行状态，请等待画面出画或重新连接设备",
            )

    def _to_hid(self, x: float, y: float) -> Tuple[int, int]:
        pw, ph = self._portrait_size()
        if not pw or not ph:
            pw, ph = 1179, 2556
        return to_hid_point(x, y, pw, ph, self._orientation)

    def tap(self, x: int, y: int) -> None:
        self._require_media_stream()
        hx, hy = self._to_hid(x, y)

        async def _tap() -> None:
            from pymobiledevice3.remote.core_device.hid_service import (
                TOUCHSCREEN_STATE_CONTACT,
                TOUCHSCREEN_STATE_RELEASE,
            )

            async with self.session.hid_lock:
                try:
                    uni = await self.session.get_universal_hid()
                    await uni.send_touchscreen(TOUCHSCREEN_STATE_CONTACT, hx, hy)
                    await asyncio.sleep(0.035)
                    await uni.send_touchscreen(TOUCHSCREEN_STATE_RELEASE, hx, hy)
                except Exception:
                    await self.session.reset_hid()
                    raise

        self.session.run(_tap())

    def touch_event(self, phase: str, x: int, y: int) -> None:
        """Real-time single-finger HID event (down / move / up) for continuous dragging."""
        p = (phase or "").strip().lower()
        if p not in ("down", "move", "up"):
            raise AppError(ErrorCode.BAD_REQUEST, f"invalid touch phase: {phase}")
        if p != "up":
            self._require_media_stream()
        hx, hy = self._to_hid(x, y)

        async def _send() -> None:
            from pymobiledevice3.remote.core_device.hid_service import (
                TOUCHSCREEN_STATE_CONTACT,
                TOUCHSCREEN_STATE_RELEASE,
            )

            st = TOUCHSCREEN_STATE_RELEASE if p == "up" else TOUCHSCREEN_STATE_CONTACT
            async with self.session.hid_lock:
                try:
                    uni = await self.session.get_universal_hid()
                    await uni.send_touchscreen(st, hx, hy)
                except Exception:
                    await self.session.reset_hid()
                    raise

        self.session.run(_send(), timeout=5.0)

    def double_tap(self, x: int, y: int) -> None:
        self.tap(x, y)
        self.session.run(asyncio.sleep(0.08))
        self.tap(x, y)

    def long_press(self, x: int, y: int, duration: float = 0.8) -> None:
        self._require_media_stream()
        hx, hy = self._to_hid(x, y)
        hold = max(0.1, min(10.0, float(duration or 0.8)))

        async def _hold() -> None:
            from pymobiledevice3.remote.core_device.hid_service import (
                TOUCHSCREEN_STATE_CONTACT,
                TOUCHSCREEN_STATE_RELEASE,
            )

            async with self.session.hid_lock:
                try:
                    uni = await self.session.get_universal_hid()
                    await uni.send_touchscreen(TOUCHSCREEN_STATE_CONTACT, hx, hy)
                    await asyncio.sleep(hold)
                    await uni.send_touchscreen(TOUCHSCREEN_STATE_RELEASE, hx, hy)
                except Exception:
                    await self.session.reset_hid()
                    raise

        self.session.run(_hold(), timeout=hold + 10.0)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: float = 0.3) -> None:
        self._require_media_stream()
        hx1, hy1 = self._to_hid(x1, y1)
        hx2, hy2 = self._to_hid(x2, y2)
        dur = max(0.05, min(5.0, float(duration or 0.3)))
        steps = max(4, min(30, int(dur / 0.016)))

        async def _swipe() -> None:
            from pymobiledevice3.remote.core_device.hid_service import (
                TOUCHSCREEN_STATE_CONTACT,
                TOUCHSCREEN_STATE_RELEASE,
            )

            async with self.session.hid_lock:
                try:
                    uni = await self.session.get_universal_hid()
                    dt = dur / steps
                    for i in range(steps + 1):
                        t = i / steps
                        cx = int(round(hx1 + (hx2 - hx1) * t))
                        cy = int(round(hy1 + (hy2 - hy1) * t))
                        await uni.send_touchscreen(TOUCHSCREEN_STATE_CONTACT, cx, cy)
                        if i < steps:
                            await asyncio.sleep(dt)
                    await uni.send_touchscreen(TOUCHSCREEN_STATE_RELEASE, hx2, hy2)
                except Exception:
                    await self.session.reset_hid()
                    raise

        self.session.run(_swipe(), timeout=dur + 10.0)

    def pinch(self, cx: int, cy: int, scale: float = 1.5, duration: float = 0.35) -> None:
        """Two-finger pinch/zoom centered at (cx, cy); scale > 1 zooms in, < 1 zooms out."""
        self._require_media_stream()
        w, h = self.get_window_size()
        if not w or not h:
            w, h = 1179, 2556
        span = min(w, h) * 0.12
        sc = max(0.2, min(4.0, float(scale or 1.5)))
        if sc >= 1.0:
            r0 = span * 0.5
            r1 = min(min(w, h) * 0.42, r0 * sc)
        else:
            r0 = min(min(w, h) * 0.36, span / max(sc, 0.25))
            r1 = span * 0.35
        dur = max(0.1, min(3.0, float(duration or 0.35)))
        steps = max(6, min(28, int(dur / 0.016)))

        async def _pinch() -> None:
            from pymobiledevice3.remote.core_device.hid_service import (
                DIGITIZER_SURFACE_MAIN_TOUCHSCREEN,
            )

            async with self.session.hid_lock:
                try:
                    uni = await self.session.get_universal_hid()
                    dt = dur / steps
                    last_p1 = last_p2 = self._to_hid(cx, cy)
                    for i in range(steps + 1):
                        t = i / steps
                        r = r0 + (r1 - r0) * t
                        p1 = self._to_hid(cx - r, cy - r * 0.4)
                        p2 = self._to_hid(cx + r, cy + r * 0.4)
                        last_p1, last_p2 = p1, p2
                        rep = build_two_finger_report(True, p1, p2)
                        await uni.send_report(DIGITIZER_SURFACE_MAIN_TOUCHSCREEN, rep)
                        if i < steps:
                            await asyncio.sleep(dt)
                    rep_up = build_two_finger_report(False, last_p1, last_p2)
                    await uni.send_report(DIGITIZER_SURFACE_MAIN_TOUCHSCREEN, rep_up)
                except Exception:
                    await self.session.reset_hid()
                    raise

        self.session.run(_pinch(), timeout=dur + 10.0)

    def wake_unlock(self, passcode: str = "", *, enforce_limit: bool = True) -> bool:
        """Wake screen and optionally type passcode (rate-limited to prevent lockout)."""
        now = time.monotonic()
        if enforce_limit and not relock_allowed(now, self._last_unlock_at, self._recent_unlocks):
            _log.warning("wake_unlock skipped by rate limit for %s", self.udid[:8])
            return False
        reports = passcode_key_reports(passcode)
        w, h = self._screen_size or self.get_window_size()
        if not w or not h:
            w, h = 1179, 2556
        # Wake screen via Home button, swipe up to reveal passcode prompt, then type passcode.
        self.press_button("home")
        self.session.run(asyncio.sleep(0.35))
        if self.session.media_stream_active:
            with suppress(AppError):
                self.swipe(w // 2, int(h * 0.92), w // 2, int(h * 0.35), duration=0.25)
        if reports:
            self.session.run(asyncio.sleep(0.45))

            async def _type_code() -> None:
                async with self.session.hid_lock:
                    try:
                        uni = await self.session.get_universal_hid()
                        kb_id = await self.session.get_keyboard_service_id()
                        for rep in reports:
                            await uni.send_keyboard(kb_id, rep)
                            await asyncio.sleep(0.04)
                            await uni.send_keyboard(kb_id, [])
                            await asyncio.sleep(0.06)
                    except Exception:
                        await self.session.reset_hid()
                        raise

            self.session.run(_type_code(), timeout=15.0)
        self._last_unlock_at = time.monotonic()
        return True

    def input_text(self, text: str) -> None:
        """Type special keys via HID; full Unicode/Chinese text via Pasteboard + Cmd+V."""
        if not text:
            return
        self._require_media_stream()
        if len(text) == 1 and text in _SPECIAL_KEY_USAGE:
            usage = _SPECIAL_KEY_USAGE[text]

            async def _key() -> None:
                async with self.session.hid_lock:
                    try:
                        uni = await self.session.get_universal_hid()
                        kb_id = await self.session.get_keyboard_service_id()
                        await uni.send_keyboard(kb_id, [usage])
                        await asyncio.sleep(0.03)
                        await uni.send_keyboard(kb_id, [])
                    except Exception:
                        await self.session.reset_hid()
                        raise

            self.session.run(_key())
            return

        async def _paste_text() -> None:
            from pymobiledevice3.remote.core_device.pasteboard_service import PasteboardService

            async with self.session.hid_lock:
                async with PasteboardService(self.session.rsd) as pb:
                    await pb.set_text(text)
                try:
                    uni = await self.session.get_universal_hid()
                    kb_id = await self.session.get_keyboard_service_id()
                    await uni.send_keyboard(kb_id, [])
                    await uni.send_keyboard(kb_id, [_KEY_CMD])
                    await asyncio.sleep(0.03)
                    await uni.send_keyboard(kb_id, [_KEY_CMD, _KEY_V])
                    await asyncio.sleep(0.05)
                    await uni.send_keyboard(kb_id, [_KEY_CMD])
                    await uni.send_keyboard(kb_id, [])
                except Exception:
                    await self.session.reset_hid()
                    raise

        self.session.run(_paste_text())

    def press_button(self, name: str) -> None:
        key = (name or "").strip().lower().replace("_", "").replace("-", "")
        spec = _BUTTON_MAP.get(key)
        if spec is None:
            raise AppError(ErrorCode.BAD_REQUEST, f"Unsupported CoreDevice button: {name}")
        page, usage, hold = spec

        async def _press() -> None:
            from pymobiledevice3.remote.core_device.hid_service import (
                HID_BUTTON_STATE_DOWN,
                HID_BUTTON_STATE_UP,
            )

            async with self.session.hid_lock:
                try:
                    indigo = await self.session.get_indigo_hid()
                    await indigo.send_button(page, usage, HID_BUTTON_STATE_DOWN)
                    await asyncio.sleep(hold)
                    await indigo.send_button(page, usage, HID_BUTTON_STATE_UP)
                except Exception:
                    await self.session.reset_hid()
                    raise

        self.session.run(_press())

    def home(self) -> None:
        self.press_button("home")

    def lock(self) -> None:
        if self._dimmed:
            self.stealth_dim(enable=False)
        self.press_button("lock")

    def unlock(self) -> None:
        """Wake screen, swipe up to dismiss lock screen, and enter passcode if configured."""
        if self._dimmed:
            self.stealth_dim(enable=False)
        passcode = os.getenv("IOS_AUTO_UNLOCK_PASSCODE", "").strip()
        self.wake_unlock(passcode=passcode, enforce_limit=False)

    def stealth_dim(self, enable: Optional[bool] = None) -> bool:
        """Dim device backlight to 0% while keeping mirrored video bright (or restore)."""
        target = (not self._dimmed) if enable is None else bool(enable)
        if target == self._dimmed:
            return self._dimmed
        btn = "brightnessdown" if target else "brightnessup"
        count = 16 if target else 12
        page, usage, hold = _BUTTON_MAP[btn]

        async def _step() -> None:
            from pymobiledevice3.remote.core_device.hid_service import (
                HID_BUTTON_STATE_DOWN,
                HID_BUTTON_STATE_UP,
            )

            async with self.session.hid_lock:
                try:
                    indigo = await self.session.get_indigo_hid()
                    for _ in range(count):
                        await indigo.send_button(page, usage, HID_BUTTON_STATE_DOWN)
                        await asyncio.sleep(hold)
                        await indigo.send_button(page, usage, HID_BUTTON_STATE_UP)
                        await asyncio.sleep(0.03)
                except Exception:
                    await self.session.reset_hid()
                    raise

        self.session.run(_step(), timeout=10.0)
        self._dimmed = target
        return self._dimmed

    def set_pasteboard(self, text: str) -> None:
        async def _set() -> None:
            from pymobiledevice3.remote.core_device.pasteboard_service import PasteboardService

            async with PasteboardService(self.session.rsd) as pb:
                await pb.set_text(text)

        self.session.run(_set())

    def get_pasteboard(self) -> str:
        async def _get() -> str:
            from pymobiledevice3.remote.core_device.pasteboard_service import PasteboardService

            async with PasteboardService(self.session.rsd) as pb:
                txt = await pb.get_text()
                return txt or ""

        return self.session.run(_get())

    def screenshot(self) -> bytes:
        async def _snap() -> bytes:
            from pymobiledevice3.remote.core_device.screen_capture_service import (
                ScreenCaptureService,
            )

            async with ScreenCaptureService(self.session.rsd) as cap:
                res = await cap.capture_screenshot()
                data = res.get("image") if isinstance(res, dict) else res
                if not data:
                    raise AppError(ErrorCode.SCREENSHOT_FAILED, "CoreDevice 截图返回为空")
                return bytes(data)

        return self.session.run(_snap(), timeout=15.0)

    def launch_app(self, bundle_id: str) -> None:
        async def _launch() -> Optional[int]:
            from pymobiledevice3.remote.core_device.app_service import AppServiceService

            async with AppServiceService(self.session.rsd) as svc:
                res = await svc.launch_application(bundle_id)
                if isinstance(res, dict):
                    token = res.get("processToken") if isinstance(res.get("processToken"), dict) else res
                    raw_pid = token.get("processIdentifier") or token.get("pid")
                    if raw_pid:
                        with suppress(TypeError, ValueError):
                            return int(raw_pid)
                return None

        pid = self.session.run(_launch(), timeout=15.0)
        if pid:
            self._launched_pids[bundle_id] = pid

    def terminate_app(self, bundle_id: str) -> None:
        async def _term() -> list[int]:
            from pymobiledevice3.remote.core_device.app_service import AppServiceService

            async def _resolve_app_path(app_svc) -> str:
                found = ""
                try:
                    apps = await app_svc.list_apps(
                        include_app_clips=True,
                        include_removable_apps=True,
                        include_hidden_apps=True,
                        include_internal_apps=True,
                        include_default_apps=True,
                    )
                    for app in apps:
                        if isinstance(app, dict) and app.get("bundleIdentifier") == bundle_id:
                            found = _extract_url_path(
                                app.get("url") or app.get("bundleURL") or app.get("path")
                            )
                            if found:
                                break
                except Exception as list_exc:  # noqa: BLE001
                    _log.debug("CoreDevice list_apps failed for %s: %s", bundle_id, list_exc)

                if not found:
                    try:
                        from pymobiledevice3.lockdown import create_using_usbmux
                        from pymobiledevice3.services.installation_proxy import InstallationProxyService

                        ld = await create_using_usbmux(serial=self.udid)
                        try:
                            async with InstallationProxyService(ld) as inst:
                                info = await inst.get_apps(
                                    application_type="Any",
                                    bundle_identifiers=[bundle_id],
                                )
                                entry = (info or {}).get(bundle_id)
                                if isinstance(entry, dict):
                                    found = _extract_url_path(entry.get("Path"))
                        finally:
                            with suppress(Exception):
                                await ld.close()
                    except Exception as proxy_exc:  # noqa: BLE001
                        _log.debug("InstallationProxy path lookup failed for %s: %s", bundle_id, proxy_exc)

                if found:
                    self._app_path_cache[bundle_id] = found
                return found

            cached_path = self._app_path_cache.get(bundle_id, "")
            app_bundle_path = cached_path
            async with AppServiceService(self.session.rsd) as svc:
                # 1. Resolve bundle_id -> .app bundle path (cached) so we can match executableURL.
                if not app_bundle_path:
                    app_bundle_path = await _resolve_app_path(svc)

                # 2. List running processes and match by bundle path / bundleIdentifier.
                procs: list[dict[str, Any]] = []
                try:
                    procs = await svc.list_processes()
                except Exception as exc:  # noqa: BLE001
                    _log.debug("CoreDevice list_processes failed, trying stream_processes: %s", exc)
                    with suppress(Exception):
                        procs = [p async for p in svc.stream_processes()]

                pids = match_process_pids(procs, bundle_id, app_bundle_path)
                # If a cached container UUID went stale (e.g. after app reinstall),
                # invalidate the cache and re-resolve once before giving up.
                if not pids and cached_path:
                    self._app_path_cache.pop(bundle_id, None)
                    fresh_path = await _resolve_app_path(svc)
                    if fresh_path and fresh_path != cached_path:
                        app_bundle_path = fresh_path
                        pids = match_process_pids(procs, bundle_id, app_bundle_path)

                cached_pid = self._launched_pids.pop(bundle_id, None)
                if cached_pid and cached_pid not in pids:
                    pids.append(cached_pid)

                killed: list[int] = []
                sigkill = int(getattr(signal_mod, "SIGKILL", 9))
                for pid in pids:
                    try:
                        await svc.send_signal_to_process(pid, sigkill)
                        killed.append(pid)
                    except Exception as exc:  # noqa: BLE001
                        _log.debug("CoreDevice send_signal_to_process(%s, SIGKILL) failed: %s", pid, exc)

                if not killed:
                    sample_keys = list(procs[0].keys()) if procs and isinstance(procs[0], dict) else []
                    _log.info(
                        "CoreDevice terminate_app(%s) matched no running process (app_path=%r, procs=%d, keys=%s)",
                        bundle_id,
                        app_bundle_path,
                        len(procs),
                        sample_keys,
                    )
                else:
                    _log.info("CoreDevice terminate_app(%s) killed pids=%s", bundle_id, killed)
                return killed

        self.session.run(_term(), timeout=20.0)

    # Alert APIs require WDA/XCUITest UI hierarchy; gracefully report none in CoreDevice mode.
    @staticmethod
    def alert_text() -> Optional[str]:
        return None

    @staticmethod
    def alert_buttons() -> List[str]:
        return []

    @staticmethod
    def alert_accept() -> None:
        raise AppError(ErrorCode.FEATURE_DISABLED, "免 WDA 模式下不支持自动弹窗处理，请直接点击屏幕操作")

    @staticmethod
    def alert_dismiss() -> None:
        raise AppError(ErrorCode.FEATURE_DISABLED, "免 WDA 模式下不支持自动弹窗处理，请直接点击屏幕操作")
