"""Stream orchestration: choose provider, start/stop, fallback + self-heal.

If a provider dies mid-stream (e.g. WDA's MJPEG socket drops during heavy
input), the session thread reports it via ``on_unhealthy``. We then auto-recover
by restarting the stream on the **screenshot** provider (no long-lived socket,
so it survives input bursts), bounded by ``IOS_STREAM_MAX_RECOVERY`` so a truly
dead device can't spin forever. A user-initiated stop cancels recovery; a
user-initiated start resets the budget.
"""

from __future__ import annotations

import threading
import time
from contextlib import suppress
from typing import Optional

from ios.screen_transport.policy import resolve_screen_provider
from services import get_adapter
from services.encoded_stream import EncodedStreamSession
from services.runtime_state import state
from services.stream_bridge import StreamSession
from utils.app_errors import AppError, ErrorCode
from utils.logging_setup import get_logger

_log = get_logger(__name__)


class IOSStreamService:
    def __init__(self, config: dict):
        self.config = config
        self.max_fps = int(config.get("IOS_STREAM_MAX_FPS", 15))
        self.max_recovery = int(config.get("IOS_STREAM_MAX_RECOVERY", 3))
        self._lock = threading.Lock()
        self._device_locks: dict[str, threading.RLock] = {}
        self._recovery_count: dict[str, int] = {}
        self._stream_params: dict[str, dict] = {}
        self._no_recover: set[str] = set()  # udids the user explicitly stopped

    def _device_lock(self, udid: str) -> threading.RLock:
        with self._lock:
            lock = self._device_locks.get(udid)
            if lock is None:
                lock = threading.RLock()
                self._device_locks[udid] = lock
            return lock

    def choose_provider(self, udid: str, provider: Optional[str]) -> str:
        dev = state.get_device(udid)
        version = dev.ios_version if dev else ""
        return resolve_screen_provider(
            provider,
            version,
            default=str(self.config.get("IOS_SCREEN_PROVIDER", "mjpeg")),
        )

    @staticmethod
    def _clamp_fps(fps: Optional[int]) -> Optional[int]:
        if fps is None:
            return None
        try:
            return max(1, min(30, int(fps)))
        except (TypeError, ValueError):
            return None

    def start_stream(
        self,
        udid: str,
        provider: Optional[str] = None,
        fps: Optional[int] = None,
        _recovery: bool = False,
        viewer_sid: Optional[str] = None,
    ) -> dict:
        with self._device_lock(udid):
            return self._start_stream_locked(
                udid, provider=provider, fps=fps, _recovery=_recovery, viewer_sid=viewer_sid
            )

    def _start_stream_locked(
        self,
        udid: str,
        provider: Optional[str] = None,
        fps: Optional[int] = None,
        _recovery: bool = False,
        viewer_sid: Optional[str] = None,
    ) -> dict:
        adapter = get_adapter()
        provider_name = self.choose_provider(udid, provider)
        fps = self._clamp_fps(fps)

        # Reuse an already healthy stream of the same provider instead of
        # tearing it down and flashing every existing viewer.
        if not _recovery:
            existing = state.streams.get(udid)
            if existing is not None:
                st = existing.status()
                prev_fps = (self._stream_params.get(udid) or {}).get("fps")
                same_fps = fps is None or fps == prev_fps
                if st.get("running") and st.get("healthy") and existing.provider_name == provider_name and same_fps:
                    if viewer_sid and hasattr(existing, "send_config_to"):
                        existing.send_config_to(viewer_sid)
                    return st

        # WDA is a flaky XCTest process — it can die between connect and now
        # (device switch, idle, crash) while the device still reports
        # connected=True. Probe it and re-establish if it's not answering, so
        # switching back to a device / restarting a stream "just works" instead
        # of failing with WDA-not-reachable.
        if not adapter.check_wda(udid):
            _log.info("stream %s: WDA not answering — re-establishing before stream", udid)
            try:
                adapter.connect(udid)
            except AppError as exc:
                _log.warning("stream %s: re-establish failed (%s)", udid, exc.code)
        self._stop_session(udid)  # clean restart (does NOT cancel recovery)
        session_fps = fps or self.max_fps
        with self._lock:
            self._stream_params[udid] = {"fps": fps, "provider": provider_name}
            if not _recovery:
                # A user/initial start clears the recovery budget + stop flag.
                self._recovery_count.pop(udid, None)
                self._no_recover.discard(udid)

        session_box: list = []

        def _on_session_unhealthy(u: str) -> None:
            self._on_unhealthy(u, session_box[0] if session_box else None)

        try:
            if provider_name == "hevc":
                transport = adapter.make_screen_transport(udid)
                session = EncodedStreamSession(
                    udid, transport, on_unhealthy=_on_session_unhealthy
                )
            else:
                sp = adapter.make_screen_provider(udid, provider_name, fps=fps)
                session = StreamSession(
                    udid, sp, max_fps=session_fps, on_unhealthy=_on_session_unhealthy
                )
            session_box.append(session)
            session.start()
        except AppError as exc:
            # Only fall back to the screenshot provider for a *real* MJPEG
            # failure (WDA is up but its MJPEG server/forward isn't usable).
            # If the device isn't connected (no WDA / no forward port), the
            # screenshot path can't work either — re-raise so the client gets
            # a clean WDA_NOT_RUNNING instead of a httpx InvalidURL crash.
            non_recoverable = {
                ErrorCode.WDA_NOT_RUNNING,
                ErrorCode.DEVICE_DISCONNECTED,
                ErrorCode.DEVICE_IN_CALL,
                ErrorCode.DEVELOPER_MODE_DISABLED,
                ErrorCode.DEVICE_NOT_TRUSTED,
            }
            if provider_name == "hevc" and exc.code not in non_recoverable:
                # In CoreDevice mode there is no WDA MJPEG server; fall back
                # explicitly to screenshot so status/UI reflect the real provider.
                dev = state.get_device(udid)
                if dev and dev.control_backend == "coredevice":
                    _log.warning("HEVC transport failed (%s) in CoreDevice mode; falling back to screenshot", exc.code)
                    return self.start_stream(udid, provider="screenshot", fps=fps, _recovery=_recovery)
                _log.warning("HEVC transport failed (%s); falling back to MJPEG", exc.code)
                return self.start_stream(udid, provider="mjpeg", fps=fps, _recovery=_recovery)
            if provider_name == "mjpeg" and exc.code not in non_recoverable:
                _log.warning("MJPEG provider failed (%s); falling back to screenshot", exc.code)
                sp = adapter.fallback_provider(udid, fps=fps)
                session_box.clear()
                session = StreamSession(
                    udid, sp, max_fps=session_fps, on_unhealthy=_on_session_unhealthy,
                )
                session_box.append(session)
                session.start()
            else:
                raise
        state.streams[udid] = session
        dev = state.get_device(udid)
        if dev:
            dev.streaming = True
            dev.screen_provider = session.provider_name
        return session.status()

    def _on_unhealthy(self, udid: str, session=None) -> None:
        # Called from the dying stream thread. Guard under per-device lock and
        # verify identity so a stale dying thread can never pop/release a newer
        # session that already replaced it.
        with self._device_lock(udid):
            current = state.streams.get(udid)
            if session is not None and current is not session:
                return
            popped = state.streams.pop(udid, None)
            target = popped or session
            kind = getattr(target, "provider_name", "") if target else ""
            if target is not None:
                with suppress(Exception):
                    target.release()
            dev = state.get_device(udid)
            if dev:
                dev.streaming = False
        threading.Thread(
            target=self._recover, args=(udid, kind), name=f"recover-{udid}", daemon=True
        ).start()

    def _recover(self, udid: str, kind: str = "") -> None:
        with self._lock:
            if udid in self._no_recover:
                return  # user stopped it; don't resurrect
            n = self._recovery_count.get(udid, 0)
            if n >= self.max_recovery:
                _log.warning("stream %s: auto-recovery exhausted after %d tries", udid, n)
                return
            self._recovery_count[udid] = n + 1
            params = self._stream_params.get(udid) or {}
            fps = params.get("fps")
            if not kind:
                kind = params.get("provider") or ""
        time.sleep(1.0)  # let the failed provider/socket fully tear down
        dev = state.get_device(udid)
        has_backend = bool(dev and (dev.local_wda_port or dev.control_backend == "coredevice"))
        if not dev or not dev.connected or not has_backend:
            _log.info("stream %s: device gone, skipping recovery", udid)
            return
        if udid in self._no_recover:
            return
        try:
            # In CoreDevice mode, recover HEVC directly so live video AND HID
            # touch both come back (if HEVC fails again, start_stream falls back
            # to screenshot). In WDA mode, HEVC drops to MJPEG first.
            if kind == "hevc" and dev.control_backend == "coredevice":
                nxt = "hevc"
            elif kind == "hevc":
                nxt = "mjpeg"
            else:
                nxt = "screenshot"
            _log.info("stream %s: auto-recovering via %s (attempt %d/%d)",
                      udid, nxt, n + 1, self.max_recovery)
            self.start_stream(udid, provider=nxt, fps=fps, _recovery=True)
        except AppError as exc:
            _log.warning("stream %s: recovery attempt failed (%s)", udid, exc.code)

    @staticmethod
    def _stop_session(udid: str) -> None:
        """Stop the running session (internal; does not touch recovery state)."""
        session = state.streams.pop(udid, None)
        if session:
            session.stop()
        dev = state.get_device(udid)
        if dev:
            dev.streaming = False

    def stop_stream(self, udid: str) -> None:
        """User-initiated stop: cancel any pending/future auto-recovery too."""
        with self._device_lock(udid):
            with self._lock:
                self._no_recover.add(udid)
                self._recovery_count.pop(udid, None)
            self._stop_session(udid)

    @staticmethod
    def get_status(udid: str) -> dict:
        session = state.streams.get(udid)
        if not session:
            return {"udid": udid, "running": False, "provider": None, "frames": 0}
        return session.status()

    @staticmethod
    def request_keyframe(udid: str) -> None:
        session = state.streams.get(udid)
        req = getattr(session, "request_keyframe", None)
        if req:
            req()

    def fallback_provider(self, udid: str) -> dict:
        """Force-switch a running stream to the screenshot fallback."""
        return self.start_stream(udid, provider="screenshot")
