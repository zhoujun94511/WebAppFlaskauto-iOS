"""Shared per-device CoreDevice Userspace RSD session.

One ``UserspaceRsdTunnel`` per device is kept alive on a dedicated asyncio
thread so DisplayService (video + audio), UniversalHID, IndigoHID, Pasteboard,
Orientation, ScreenCapture, and AppService all share a single tunnel without
fighting over lockdown/RSD sessions.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import os
import threading
from contextlib import suppress
from typing import Any, Callable, Coroutine, Optional, TypeVar

from utils.app_errors import AppError, ErrorCode, classify_ios_error
from utils.logging_setup import get_logger

_log = get_logger(__name__)
_T = TypeVar("_T")

LOCK_NOTIFICATION = "com.apple.springboard.lockcomplete"


class CoreDeviceSession:
    """Thread-safe owner of a single device's UserspaceRsdTunnel + RSD."""

    def __init__(
        self,
        udid: str,
        connect_timeout: float = 20.0,
        prefer_wifi: bool = False,
        on_orientation: Optional[Callable[[str], None]] = None,
        on_lock: Optional[Callable[[], None]] = None,
    ):
        self.udid = udid
        self.connect_timeout = float(connect_timeout)
        self.prefer_wifi = bool(prefer_wifi)
        self._on_orientation = on_orientation
        self._on_lock = on_lock
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ready = threading.Event()
        self._stop_event: Optional[asyncio.Event] = None
        self._error: Optional[BaseException] = None
        self._tunnel = None
        self._rsd = None
        self._alive = False
        self._starting = False
        self._media_stream_active = False
        # Cached long-lived HID service handles (live on self._loop)
        self._uni_hid = None
        self._indigo_hid = None
        self._keyboard_id: Optional[int] = None
        self._hid_lock: Optional[asyncio.Lock] = None

    @property
    def hid_lock(self) -> asyncio.Lock:
        if self._hid_lock is None:
            self._hid_lock = asyncio.Lock()
        return self._hid_lock

    @property
    def alive(self) -> bool:
        return bool(
            self._alive
            and self._thread is not None
            and self._thread.is_alive()
            and self._loop is not None
            and self._loop.is_running()
            and self._rsd is not None
        )

    @property
    def rsd(self):
        return self._rsd

    @property
    def loop(self) -> Optional[asyncio.AbstractEventLoop]:
        return self._loop

    @property
    def media_stream_active(self) -> bool:
        return bool(self._media_stream_active and self.alive)

    def set_media_stream_active(self, active: bool) -> None:
        self._media_stream_active = bool(active)

    def start(self) -> None:
        is_initiator = False
        with self._lock:
            if self.alive:
                return
            if not self._starting:
                self._starting = True
                is_initiator = True
                self._ready.clear()
                self._error = None
                self._alive = False
                self._thread = threading.Thread(
                    target=self._thread_main,
                    name=f"coredevice-{self.udid[:8]}",
                    daemon=True,
                )
                self._thread.start()
        if not self._ready.wait(self.connect_timeout + 5.0):
            if is_initiator:
                self.close()
            raise AppError(
                ErrorCode.IOS17_TUNNEL_FAILED,
                "CoreDevice 隧道建立超时，请解锁设备并确认已信任此电脑后重试",
            )
        with self._lock:
            err = self._error
            alive = self.alive
        if isinstance(err, BaseException):
            if is_initiator:
                self.close()
            raise classify_ios_error(
                err,
                default_code=ErrorCode.IOS17_TUNNEL_FAILED,
                context="CoreDevice 隧道连接失败",
            ) from err
        if not alive:
            raise AppError(
                ErrorCode.IOS17_TUNNEL_FAILED,
                "CoreDevice 隧道未能保持就绪，请重试",
            )

    def close(self) -> None:
        with self._lock:
            loop = self._loop
            stop_ev = self._stop_event
            thread = self._thread
            self._alive = False
            self._starting = False
            self._media_stream_active = False
        if loop is not None and loop.is_running() and stop_ev is not None:
            with suppress(Exception):
                loop.call_soon_threadsafe(stop_ev.set)  # type: ignore[call-arg]
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=6.0)
        with self._lock:
            self._thread = None
            self._loop = None
            self._stop_event = None
            self._rsd = None
            self._tunnel = None
            self._uni_hid = None
            self._indigo_hid = None
            self._keyboard_id = None

    def run(self, coro: Coroutine[Any, Any, _T], timeout: float = 15.0) -> _T:
        """Execute an async coroutine on this session's event loop."""
        try:
            if not self.alive:
                self.start()
            loop = self._loop
            if loop is None or not loop.is_running():
                raise AppError(ErrorCode.DEVICE_DISCONNECTED, "CoreDevice 会话未连接")
            fut = asyncio.run_coroutine_threadsafe(coro, loop)
        except BaseException:
            coro.close()
            raise
        try:
            return fut.result(timeout=timeout)
        except concurrent.futures.TimeoutError as exc:
            fut.cancel()
            raise AppError(
                ErrorCode.COREDEVICE_ERROR,
                "CoreDevice 操作超时，请检查设备连接状态",
            ) from exc
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise classify_ios_error(exc, default_code=ErrorCode.COREDEVICE_ERROR) from exc

    async def get_universal_hid(self):
        """Return a cached UniversalHIDServiceService on this loop."""
        from pymobiledevice3.remote.core_device.hid_service import UniversalHIDServiceService

        if self._uni_hid is None:
            svc = UniversalHIDServiceService(self._rsd)
            await svc.connect()
            self._uni_hid = svc
        return self._uni_hid

    async def get_keyboard_service_id(self) -> int:
        if self._keyboard_id is None:
            uni = await self.get_universal_hid()
            self._keyboard_id = await uni.create_keyboard_service()
        return self._keyboard_id

    async def get_indigo_hid(self):
        """Return a cached IndigoHIDService on this loop."""
        from pymobiledevice3.remote.core_device.hid_service import IndigoHIDService

        if self._indigo_hid is None:
            svc = IndigoHIDService(self._rsd)
            await svc.connect()
            self._indigo_hid = svc
        return self._indigo_hid

    async def reset_hid(self) -> None:
        """Close cached HID handles after a transport error so the next call reopens cleanly."""
        for attr in ("_uni_hid", "_indigo_hid"):
            svc = getattr(self, attr, None)
            setattr(self, attr, None)
            if svc is not None:
                with suppress(Exception):
                    await svc.close()
        self._keyboard_id = None

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._lifecycle())
        except Exception as exc:  # noqa: BLE001
            _log.warning("coredevice session %s ended: %s", self.udid[:8], exc)
            self._error = exc
        finally:
            with self._lock:
                self._alive = False
                self._starting = False
            self._ready.set()

    async def _lifecycle(self) -> None:
        from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel
        from ios.wifi_pairing import WifiUserspaceRsdTunnel

        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        self._hid_lock = asyncio.Lock()
        tunnel: Any = (
            WifiUserspaceRsdTunnel(serial=self.udid)
            if self.prefer_wifi
            else UserspaceRsdTunnel(serial=self.udid, remotepairing_fallback=False)
        )
        self._tunnel = tunnel
        try:
            rsd = await asyncio.wait_for(tunnel.aopen(), timeout=self.connect_timeout)
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._error = exc
                self._starting = False
            self._ready.set()
            with suppress(Exception):
                await tunnel.aclose()
            return

        with self._lock:
            self._rsd = rsd
            self._alive = True
            self._starting = False
        self._ready.set()
        _log.info("coredevice session ready for %s", self.udid[:8])
        watch_tasks: list[asyncio.Task] = []
        if self._on_orientation is not None:
            watch_tasks.append(asyncio.create_task(self._watch_orientation(rsd)))
        if self._on_lock is not None:
            watch_tasks.append(asyncio.create_task(self._watch_lock(rsd)))
        try:
            await self._stop_event.wait()
        finally:
            for task in watch_tasks:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            await self.reset_hid()
            with suppress(Exception):
                from pymobiledevice3.remote.core_device.display_service import DisplayService

                await asyncio.wait_for(DisplayService.stop_all_streams(rsd), timeout=3.0)
            with suppress(Exception):
                await tunnel.aclose()
            self._rsd = None
            self._tunnel = None
            self._alive = False
            _log.info("coredevice session closed for %s", self.udid[:8])

    async def _watch_orientation(self, rsd) -> None:
        from pymobiledevice3.services.springboard import SpringBoardServicesService

        try:
            poll_s = max(0.5, float(os.getenv("IOS_ORIENTATION_POLL_SECONDS", "2.5") or 2.5))
        except ValueError:
            poll_s = 2.5
        last: Optional[str] = None
        while self._stop_event is not None and not self._stop_event.is_set():
            try:
                from ios.core_device_controller import normalize_orientation

                async with SpringBoardServicesService(rsd) as sb:
                    while not self._stop_event.is_set():
                        val = await sb.get_interface_orientation()
                        orient = normalize_orientation(val)
                        if orient != last:
                            last = orient
                            with suppress(Exception):
                                if self._on_orientation is not None:
                                    self._on_orientation(orient)
                        await asyncio.sleep(poll_s)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                _log.debug("orientation watch %s: %s", self.udid[:8], exc)
                await asyncio.sleep(2.0)

    async def _watch_lock(self, rsd) -> None:
        from pymobiledevice3.services.notification_proxy import NotificationProxyService

        while self._stop_event is not None and not self._stop_event.is_set():
            try:
                async with NotificationProxyService(rsd) as np:
                    await np.notify_register_dispatch(LOCK_NOTIFICATION)
                    while not self._stop_event.is_set():
                        name = await asyncio.wait_for(np.receive_notification(), timeout=2.0)
                        if name == LOCK_NOTIFICATION and self._on_lock is not None:
                            with suppress(Exception):
                                self._on_lock()
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                _log.debug("lock watch %s: %s", self.udid[:8], exc)
                await asyncio.sleep(3.0)
