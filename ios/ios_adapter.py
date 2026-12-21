"""IOSAdapter — the single platform seam the services talk to.

When Android is folded in later, there'll be an AndroidAdapter exposing the
same surface (discover / connect / control / screen provider), and the
services become platform-agnostic. Keeping all iOS specifics behind this
class is what makes that merge cheap.
"""

from __future__ import annotations

import asyncio
import os
import threading
import subprocess
from contextlib import suppress
from typing import List, Optional

from ios.core_device_controller import CoreDeviceController
from ios.core_device_session import CoreDeviceSession
from ios.device_manager import IOSDeviceManager
from ios.device_models import IOSDevice
from ios.port_forward import IOSPortForward
from ios.screen_provider.base_provider import BaseScreenProvider
from ios.screen_provider.wda_mjpeg import WdaMjpegProvider
from ios.screen_provider.wda_screenshot import WdaScreenshotProvider
from ios.screen_transport.policy import hevc_supported_ios
from ios.wda_controller import WDAController
from ios.wda_launcher import WDALauncher
from ios.go_ios import GoIOS
from ios.tunnel_manager import TunnelManager
from services.runtime_state import state
from services.webrtc_bridge import WebRTCBridge
from utils.app_errors import AppError, ErrorCode
from utils.logging_setup import get_logger

_log = get_logger(__name__)

DEVELOPER_MODE_OFF_MESSAGE = (
    "设备未开启「开发者模式」（已自动在手机设置中呼出该选项）。"
    "请在 iPhone 打开：设置 → 隐私与安全性 → 开发者模式 → 开启并重启后重试。"
)


def check_and_reveal_developer_mode(udid: str) -> bool:
    """Return False only when the device explicitly reports Developer Mode is off.

    When off, calls AMFI ``reveal_developer_mode_option_in_ui()`` so iOS makes
    the hidden Developer Mode toggle visible under Settings -> Privacy & Security.
    Any probe error returns True (fail-open) so normal connect flow continues.
    """

    async def _probe() -> bool:
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.amfi import AmfiService

        lockdown = await create_using_usbmux(serial=udid)
        try:
            enabled = await lockdown.get_developer_mode_status()
            if enabled:
                return True
            try:
                await AmfiService(lockdown).reveal_developer_mode_option_in_ui()
                _log.info("amfi: revealed Developer Mode option in UI for %s", udid[:8])
            except Exception as reveal_exc:  # noqa: BLE001
                _log.warning("amfi: reveal Developer Mode failed for %s: %s", udid[:8], reveal_exc)
            return False
        finally:
            with suppress(Exception):
                await lockdown.close()

    try:
        return asyncio.run(asyncio.wait_for(_probe(), timeout=8.0))
    except Exception as exc:  # noqa: BLE001
        _log.debug("amfi: developer mode probe skipped for %s: %s", udid[:8], exc)
        return True


class IOSAdapter:
    platform = "ios"

    def __init__(self, config: dict):
        self.config = config
        self.device_manager = IOSDeviceManager(
            command_timeout=int(config.get("IOS_COMMAND_TIMEOUT", 15))
        )
        self.port_forward = IOSPortForward(
            local_port_start=int(config.get("IOS_LOCAL_PORT_START", 18100))
        )
        self.wda_remote_port = int(config.get("IOS_WDA_REMOTE_PORT", 8100))
        self.wda_timeout = float(config.get("IOS_WDA_TIMEOUT", 15))
        self.auto_launch_wda = str(config.get("IOS_AUTO_LAUNCH_WDA", "0")) == "1"
        self.wda_launcher = WDALauncher(
            bundle_id=config.get(
                "IOS_WDA_BUNDLE_ID",
                "com.facebook.WebDriverAgentRunner.xctrunner",
            ),
            launch_timeout=float(config.get("IOS_WDA_LAUNCH_TIMEOUT", 40)),
            # USE_PORT opens WDA's control server (8100); MJPEG_SERVER_PORT
            # opens its MJPEG broadcaster (9100). Without the latter the build
            # never binds 9100 and the stream falls back to screenshots.
            env={
                "USE_PORT": str(self.wda_remote_port),
                "MJPEG_SERVER_PORT": str(int(config.get("IOS_MJPEG_REMOTE_PORT", 9100))),
            },
        )
        # go-ios engine (no-admin userspace tunnel + runwda) — fills the one
        # gap pymobiledevice3 has on Windows/iOS 17+. Optional + degrades.
        self.use_goios = str(config.get("IOS_USE_GOIOS", "1")) == "1"
        self.control_mode = str(config.get("IOS_CONTROL_MODE", "auto")).strip().lower()
        self.automation_enabled = str(config.get("IOS_ENABLE_AUTOMATION", "0")) == "1"
        self.audio_enabled = str(config.get("IOS_ENABLE_AUDIO", "1")) == "1"
        self.auto_unlock_passcode = str(config.get("IOS_AUTO_UNLOCK_PASSCODE", "") or "")
        self.goios = GoIOS(
            config.get("IOS_GOIOS_BIN") or None,
            prefer_system=str(config.get("IOS_GOIOS_PREFER_SYSTEM", "0")) == "1",
            tunnel_info_port=int(config.get("IOS_GOIOS_TUNNEL_INFO_PORT", 28100)),
        )
        self.tunnel = TunnelManager(self.goios)
        self._goios_tunnel_enabled = str(config.get("IOS_GOIOS_TUNNEL", "1")) == "1"
        self._wda_procs: dict[str, subprocess.Popen] = {}  # udid -> go-ios runwda Popen
        self._cd_sessions: dict[str, CoreDeviceSession] = {}  # udid -> shared CoreDeviceSession
        self._ddi_error: dict[str, str] = {}  # udid -> last DDI-mount failure reason (or absent)
        # WebRTC transport (optional, IOS_ENABLE_WEBRTC). Reuses the JPEG
        # ScreenProviders as its video source.
        self.webrtc = WebRTCBridge(config)
        self._lock = threading.RLock()
        self._device_locks: dict[str, threading.RLock] = {}

    def _device_lock(self, udid: str) -> threading.RLock:
        with self._lock:
            lock = self._device_locks.get(udid)
            if lock is None:
                lock = threading.RLock()
                self._device_locks[udid] = lock
            return lock

    def resolve_control_backend(self, ios_version: str) -> str:
        """Choose ``coredevice`` (zero-WDA) or ``wda`` for a device."""
        if self.control_mode == "coredevice":
            return "coredevice"
        if self.control_mode == "wda":
            return "wda"
        # auto: iOS 27+ defaults to zero-WDA CoreDevice unless UI automation is enabled.
        if hevc_supported_ios(ios_version) and not self.automation_enabled:
            return "coredevice"
        return "wda"

    def capabilities_for(self, device: IOSDevice) -> dict:
        backend = device.control_backend or self.resolve_control_backend(device.ios_version)
        is_cd = backend == "coredevice"
        return {
            "control_backend": backend,
            "automation_enabled": bool(self.automation_enabled and not is_cd),
            "audio_supported": bool(self.audio_enabled and hevc_supported_ios(device.ios_version)),
            "stealth_dim": is_cd,
        }

    # ── discovery ────────────────────────────────────────────────────
    def is_backend_available(self) -> bool:
        return self.device_manager.is_available()

    def active_rsd_session(self, udid: str):
        """Return the live CoreDeviceSession for ``udid`` if connected, else None."""
        with self._lock:
            sess = self._cd_sessions.get(udid)
        return sess if (sess is not None and sess.alive) else None

    def discover(self) -> List[IOSDevice]:
        scanned = self.device_manager.scan_devices()
        present = set()
        for dev in scanned:
            present.add(dev.udid)
            dev.capabilities = self.capabilities_for(dev)
            state.upsert_device(dev)
        # Keep any actively connected Wi-Fi device in `present` while its RSD
        # session is alive, so DeviceWatcher does not tear it down when the
        # 45s mDNS discovery cache expires.
        with self._lock:
            live_wifi = [
                u for u, sess in self._cd_sessions.items()
                if sess.alive and getattr(sess, "prefer_wifi", False)
            ]
        for udid in live_wifi:
            present.add(udid)
        # Devices that vanished from the scan were unplugged: drop them and tear
        # down our side (forwards + WDA), otherwise we'd keep relaunching WDA for
        # a device that's "not found" and leave a ghost card in the grid.
        for udid in state.remove_missing(present):
            _log.info("device unplugged, tearing down: %s", udid)
            with suppress(Exception):
                self.disconnect(udid)
        if scanned:
            # The image file does not need the connect click. Mount still does.
            from ios.ddi_prefetch import schedule_personalized_ddi_prefetch

            schedule_personalized_ddi_prefetch()
        return state.list_devices()

    def refresh_device(self, udid: str) -> IOSDevice:
        info = self.device_manager.get_device_info(udid)
        return state.upsert_device(info)

    # ── connection / WDA ─────────────────────────────────────────────
    def connect(self, udid: str) -> IOSDevice:
        with self._device_lock(udid):
            return self._connect_locked(udid)

    def _connect_locked(self, udid: str) -> IOSDevice:
        device = state.get_device(udid)
        if not device:
            # Try a fresh scan before giving up.
            self.discover()
            device = state.get_device(udid)
        if not device:
            raise AppError(ErrorCode.NO_IOS_DEVICE, f"Device {udid} not found")

        if self.resolve_control_backend(device.ios_version) == "coredevice":
            return self._connect_coredevice(device)

        handle = self.port_forward.start_forward(
            udid, remote_port=self.wda_remote_port
        )
        device.local_wda_port = handle.local_port

        controller = self._controller(udid, handle.local_port)
        if not controller.health_check():
            self._bring_up_wda(udid, controller)
            if not controller.health_check():
                out = self._wda_launch_output(udid)
                if out:
                    _log.warning("runwda output for %s:\n%s", udid, out)
                msg = (
                    "WebDriverAgent did not answer /status. Either start the WDA "
                    "runner on the device, or enable auto-launch (go-ios is "
                    "bundled for a no-admin launch on iOS 17+)."
                )
                if out:
                    # Surface the launcher's own reason (signing expired, device
                    # locked, runner not installed/trusted, wrong bundle id, …).
                    msg += f"\nrunwda: {out[-300:]}"
                # Supplementary hint only — a DDI-mount problem is a likely cause,
                # but NOT a hard gate (WDA can still run if a DDI was mounted by
                # Xcode/another tool). go-ios's own `image auto` matches the DDI
                # per device/version; we don't override its result.
                ddi_err = self._ddi_error.get(udid)
                if ddi_err == DEVELOPER_MODE_OFF_MESSAGE:
                    msg = DEVELOPER_MODE_OFF_MESSAGE
                elif ddi_err:
                    msg += "\n提示:开发者磁盘镜像(DDI)自动挂载未成功,若仍无法连接可更新 go-ios 或用 Xcode 挂载对应 DDI。"
                raise AppError(
                    ErrorCode.WDA_NOT_RUNNING, msg,
                    {"local_port": handle.local_port, "runwda_output": out[-600:], "ddi_error": ddi_err or ""},
                )
        controller.create_session(force=True)  # WDA may have restarted → new session
        # Enable/tune WDA's MJPEG broadcaster (device 9100) — best-effort.
        try:
            controller.update_settings(
                {
                    "mjpegServerFramerate": int(self.config.get("IOS_MJPEG_FRAMERATE", 30)),
                    "mjpegServerScreenshotQuality": int(self.config.get("IOS_MJPEG_QUALITY", 60)),
                    "mjpegScalingFactor": int(self.config.get("IOS_MJPEG_SCALING", 100)),
                    # Don't pause screen capture / control waiting for the UI to go
                    # idle — main fix for frame-drops during a swipe (WDA otherwise
                    # stalls while the scroll animation settles).
                    "waitForIdleTimeout": 0,
                    "animationCoolOffTimeout": 0,
                    # Lighter element payloads → less per-request WDA overhead.
                    "shouldUseCompactResponses": True,
                }
            )
        except AppError as exc:
            _log.info("MJPEG settings not applied (will use screenshot fallback): %s", exc.code)
        device.wda_running = True
        device.connected = True
        device.control_backend = "wda"
        device.capabilities = self.capabilities_for(device)
        state.touch(udid)  # reset idle clock on (re)connect
        try:
            w, h = controller.get_window_size()
            if w and h:
                device.screen_width, device.screen_height = w, h
            device.orientation = controller.get_orientation()
        except AppError:
            pass
        return device

    def _connect_coredevice(self, device: IOSDevice) -> IOSDevice:
        """Zero-WDA connect path for iOS 27+ over a single shared UserspaceRsdTunnel (USB or Wi-Fi)."""
        udid = device.udid
        is_wifi = getattr(device, "connection_type", "usb") == "wifi"
        # Mount Developer Disk Image over USB before opening CoreDevice services;
        # over Wi-Fi the DDI is already mounted or served via the RemotePairing RSD.
        if not is_wifi:
            mounted, mmsg = self._mount_ddi(udid)
            if mmsg == DEVELOPER_MODE_OFF_MESSAGE:
                raise AppError(ErrorCode.DEVELOPER_MODE_DISABLED, DEVELOPER_MODE_OFF_MESSAGE)
            if mounted:
                self._ddi_error.pop(udid, None)
            else:
                self._ddi_error[udid] = str(mmsg)
                _log.warning(
                    "coredevice: DDI auto-mount not confirmed for %s (continuing): %s",
                    udid[:8],
                    str(mmsg)[-200:],
                )
        with self._lock:
            session = self._cd_sessions.get(udid)
            if session is None or not session.alive:
                if session is not None:
                    session.close()

                def _on_orient(orient: str) -> None:
                    dev = state.get_device(udid)
                    ctrl = state.controllers.get(udid)
                    if ctrl is not None and hasattr(ctrl, "_orientation"):
                        ctrl._orientation = orient
                    if dev:
                        dev.orientation = orient
                        if ctrl is not None and hasattr(ctrl, "get_window_size"):
                            with suppress(Exception):
                                ow, oh = ctrl.get_window_size()
                                if ow and oh:
                                    dev.screen_width, dev.screen_height = ow, oh

                def _on_lock() -> None:
                    _log.info("coredevice: device %s locked", udid[:8])
                    if not self.auto_unlock_passcode:
                        return
                    ctrl = state.controllers.get(udid)
                    if ctrl is not None and hasattr(ctrl, "wake_unlock"):
                        threading.Thread(
                            target=ctrl.wake_unlock,
                            args=(self.auto_unlock_passcode,),
                            name=f"unlock-{udid[:8]}",
                            daemon=True,
                        ).start()

                session = CoreDeviceSession(
                    udid,
                    prefer_wifi=is_wifi,
                    on_orientation=_on_orient,
                    on_lock=_on_lock if self.auto_unlock_passcode else None,
                )
                self._cd_sessions[udid] = session
        try:
            session.start()
        except AppError as exc:
            ddi_err = self._ddi_error.get(udid)
            if ddi_err and exc.code == ErrorCode.IOS17_TUNNEL_FAILED:
                raise AppError(
                    ErrorCode.DDI_MOUNT_FAILED,
                    f"{exc.message}（DDI 挂载未确认: {ddi_err[-160:]}）",
                    {**exc.detail, "ddi_error": ddi_err[-400:]},
                ) from exc
            raise
        controller = CoreDeviceController(session)
        with self._lock:
            state.controllers[udid] = controller
        device.connected = True
        device.wda_running = False
        device.control_backend = "coredevice"
        device.capabilities = self.capabilities_for(device)
        state.touch(udid)
        with suppress(Exception):
            w, h = controller.get_window_size()
            if w and h:
                device.screen_width, device.screen_height = w, h
        _log.info("connected %s via zero-WDA CoreDevice", udid[:8])
        return device

    def _ensure_tunnel(self, udid: str, timeout: float):
        """Start the userspace tunnel, repairing a stale HostID once.

        A newer ``.plist.tmp`` is the pair record the device already accepted.
        go-ios will not see it until it replaces ``.plist``. The running agent
        keeps the old HostID in memory, so a repair restarts the agent.
        """
        from ios.pair_record import promote_pending_pair_record

        if promote_pending_pair_record(udid):
            self.tunnel.stop()
        ok, msg = self.tunnel.ensure_running(timeout=timeout)
        if ok or "InvalidHostID" not in str(msg):
            return ok, msg
        if not promote_pending_pair_record(udid):
            return ok, msg
        _log.info("InvalidHostID for %s; retrying tunnel with the pending pair record", udid)
        self.tunnel.stop()
        return self.tunnel.ensure_running(timeout=timeout)

    def _mount_ddi(self, udid: str) -> tuple[bool, str]:
        """Mount the Developer Disk Image — needed for iOS 17+ CoreDevice/WDA.

        Fast path (in-process pymobiledevice3): checks ``is_image_mounted``
        first (<1s when already mounted — avoids 180s CLI hangs on iOS 27+),
        then calls ``auto_mount`` if needed. Fallback: go-ios ``image auto``.
        Best-effort, never raises.
        """
        if not check_and_reveal_developer_mode(udid):
            return False, DEVELOPER_MODE_OFF_MESSAGE

        async def _check_or_mount() -> tuple[bool, str]:
            from pymobiledevice3.lockdown import create_using_usbmux
            from pymobiledevice3.services.mobile_image_mounter import (
                AlreadyMountedError,
                PersonalizedImageMounter,
                auto_mount,
            )

            lockdown = await create_using_usbmux(serial=udid, autopair=False)
            result: tuple[bool, str] = (False, "")
            try:
                async with PersonalizedImageMounter(lockdown) as mounter:
                    for img_type in ("Personalized", "Developer"):
                        try:
                            if await mounter.is_image_mounted(img_type):
                                result = (True, f"{img_type} DDI already mounted")
                                break
                        except Exception as probe_exc:  # noqa: BLE001
                            _log.debug("DDI %s probe skipped for %s: %s", img_type, udid[:8], probe_exc)
                if not result[0]:
                    try:
                        await asyncio.wait_for(auto_mount(lockdown), timeout=60.0)
                        result = (True, "pymobiledevice3 auto_mount ok")
                    except AlreadyMountedError:
                        result = (True, "DDI already mounted")
            finally:
                with suppress(Exception):
                    await lockdown.close()
            return result

        try:
            return asyncio.run(asyncio.wait_for(_check_or_mount(), timeout=65.0))
        except Exception as exc:  # noqa: BLE001 — best-effort, fall through to go-ios
            pmd_msg = str(exc) or type(exc).__name__

        ok, gmsg = self.goios.mount_developer_image(udid, self.config.get("IOS_DDI_CACHE") or None)
        return ok, (gmsg if ok else f"pymobiledevice3: {pmd_msg}; go-ios: {gmsg}")

    @staticmethod
    def resolve_wda_bundle(configured: str, installed: list[str]) -> str:
        """Pick the runner that is actually on the phone.

        ``ios apps`` often lists the xctrunner with one extra ``.xctrunner``
        suffix beyond the id written in config. The phone wins.
        """
        configured = (configured or "").strip()
        present = [bundle for bundle in installed if bundle]
        if configured and configured in present:
            return configured
        doubled = f"{configured}.xctrunner" if configured else ""
        if doubled and doubled in present:
            return doubled
        runners = [bundle for bundle in present if "WebDriverAgentRunner" in bundle]
        if len(runners) == 1:
            return runners[0]
        if configured:
            prefixed = [bundle for bundle in runners if bundle.startswith(configured)]
            if prefixed:
                return min(prefixed, key=len)
        return configured

    def _bring_up_wda(self, udid: str, controller) -> None:
        """Auto-start WebDriverAgent if it isn't answering.

        Preferred path (no admin): go-ios userspace tunnel + ``ios runwda``.
        Fallback: the pymobiledevice3 xcuitest launcher (needs an admin
        tunneld), only when explicitly enabled via IOS_AUTO_LAUNCH_WDA.
        """
        launch_timeout = float(self.config.get("IOS_WDA_LAUNCH_TIMEOUT", 40))

        if self.use_goios and self.goios.is_available():
            if self._goios_tunnel_enabled:
                ok, msg = self._ensure_tunnel(udid, launch_timeout)
                if not ok:
                    _log.warning("go-ios tunnel not ready: %s", msg)
                    raise AppError(
                        ErrorCode.IOS17_TUNNEL_FAILED,
                        "iOS 17+ 用户态隧道没有建立，已停止挂载开发者镜像和启动 "
                        "WebDriverAgent。请解锁手机、确认已信任此电脑后重试。\n"
                        + str(msg)[-500:],
                        {"reason": str(msg)[-800:]},
                    )
            # iOS 17+ xctest/WDA needs the Developer Disk Image mounted, or
            # runwda fails with "cannot initiate an IDE session: ... broken pipe".
            # Auto-mount it (no-admin, via the tunnel; cached + fast no-op when
            # already mounted) so connect doesn't depend on a manual mount step.
            # Cache dir defaults to resources/devimages (override: IOS_DDI_CACHE).
            mounted, mmsg = self._mount_ddi(udid)
            # Best-effort only: go-ios's `image auto` matches the DDI per device/
            # version itself. If it didn't mount (e.g. a DDI is already mounted by
            # Xcode, or go-ios mis-resolved a too-new iOS), DON'T block — still try
            # runwda; it works whenever a valid DDI is present by any means.
            if mounted:
                self._ddi_error.pop(udid, None)
            else:
                self._ddi_error[udid] = str(mmsg)
                _log.info("DDI auto-mount not confirmed for %s (continuing to runwda anyway): %s",
                          udid, str(mmsg)[-160:])
            proc = self._wda_procs.get(udid)
            if proc is None or proc.poll() is not None:
                configured = self.config.get(
                    "IOS_WDA_BUNDLE_ID", "com.facebook.WebDriverAgentRunner.xctrunner"
                )
                installed = [
                    app["bundle_id"] for app in self.goios.list_apps(udid)
                ]
                bundle = self.resolve_wda_bundle(configured, installed)
                if bundle != configured:
                    _log.info(
                        "WDA bundle %s is not on %s; using installed %s",
                        configured, udid[:8], bundle,
                    )
                _log.info("launching WDA via go-ios runwda for %s (%s)", udid, bundle)
                self._wda_procs[udid] = self.goios.run_wda(
                    udid,
                    bundle_id=bundle,
                    test_runner_bundle_id=self.config.get("IOS_WDA_TEST_RUNNER_BUNDLE_ID") or None,
                    xctest_config=self.config.get("IOS_WDA_XCTEST_CONFIG", "WebDriverAgentRunner.xctest"),
                    env={
                        "USE_PORT": str(self.wda_remote_port),
                        "MJPEG_SERVER_PORT": str(int(self.config.get("IOS_MJPEG_REMOTE_PORT", 9100))),
                    },
                )
            self._poll_wda(udid, controller, launch_timeout, lambda: self._wda_procs.get(udid))
            return

        if self.auto_launch_wda:
            _log.info("WDA not answering; auto-launching via pymobiledevice3 for %s", udid)
            self.wda_launcher.launch(udid)
            self._poll_wda(udid, controller, launch_timeout, lambda: self.wda_launcher.process_for(udid))

    def _wda_launch_output(self, udid: str) -> str:
        """Tail of the runwda launcher's captured stdout/stderr (the reason it
        died, if it did). Empty when there's no log file."""
        proc = self._wda_procs.get(udid)
        path = getattr(proc, "_goios_log", None)
        if not path:
            return ""
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read().strip()
        except OSError:
            return ""

    @staticmethod
    def _poll_wda(udid, controller, timeout, proc_getter) -> None:
        import time

        deadline = time.time() + timeout
        while time.time() < deadline:
            proc = proc_getter()
            if proc is not None and proc.poll() is not None:
                # Launcher exited early (signing / trust / device-locked / tunnel).
                out = ""
                path = getattr(proc, "_goios_log", None)
                if path:
                    with suppress(OSError):
                        with open(path, "r", encoding="utf-8", errors="replace") as fh:
                            out = fh.read().strip()[-800:]
                _log.warning("WDA launcher for %s exited early (code %s)%s",
                             udid, proc.poll(), f":\n{out}" if out else "")
                break
            if controller.health_check():
                _log.info("WDA came up for %s", udid)
                return
            time.sleep(1.0)

    def disconnect(self, udid: str) -> None:
        with self._device_lock(udid):
            self._disconnect_locked(udid)

    def _disconnect_locked(self, udid: str) -> None:
        # Close any WebRTC peer connections for this device FIRST. That cascades
        # into track.stop() → provider.stop() which sets _stopping=True on the
        # MJPEG reader, so the in-flight chunked-stream read that's about to die
        # when we tear down port forwards below is recognized as an intentional
        # shutdown (DEBUG log) instead of a WinError 10054 traceback (WARN).
        with suppress(Exception):
            self.webrtc.stop_device(udid)
        self.stop_stream(udid)
        with self._lock:
            controller = state.controllers.pop(udid, None)
            cd_session = self._cd_sessions.pop(udid, None)
        if controller and hasattr(controller, "close"):
            with suppress(Exception):
                controller.close()
        if cd_session is not None:
            with suppress(Exception):
                cd_session.close()
        if self.auto_launch_wda:
            self.wda_launcher.stop(udid)
        proc = self._wda_procs.pop(udid, None)
        if proc is not None and proc.poll() is None:
            with suppress(Exception):
                proc.terminate()
        if proc is not None:
            log_path = getattr(proc, "_goios_log", None)
            if log_path:
                with suppress(OSError):
                    os.remove(log_path)
        self.port_forward.stop_forward(udid)
        self.port_forward.stop_forward(f"{udid}#mjpeg")
        device = state.get_device(udid)
        if device:
            device.connected = False
            device.wda_running = False
            device.control_backend = ""
            device.streaming = False
            device.local_wda_port = None
            device.screen_provider = None
            device.capabilities = self.capabilities_for(device)
        state.forget(udid)  # clear idle/viewer bookkeeping for the released device

    def check_wda(self, udid: str) -> bool:
        cd_session = self._cd_sessions.get(udid)
        if cd_session is not None and cd_session.alive:
            return True
        device = state.get_device(udid)
        if not device or not device.local_wda_port:
            return False
        controller = self._controller(udid, device.local_wda_port)
        alive = controller.health_check()
        device.wda_running = alive
        return alive

    # ── accessibility quick-toggles (go-ios; works over usbmux, no tunnel) ──
    _ACCESSIBILITY = ("assistivetouch", "voiceover", "zoom")

    def accessibility(self, udid: str, feature: str, action: str = "toggle") -> dict:
        """Toggle/query an iOS accessibility software button via go-ios
        (`ios assistivetouch|voiceover|zoom enable|disable|toggle|get`)."""
        import json as _json

        feature = (feature or "").strip().lower()
        action = (action or "toggle").strip().lower()
        if feature not in self._ACCESSIBILITY:
            raise AppError(ErrorCode.BAD_REQUEST,
                           f"unknown feature '{feature}' ({'/'.join(self._ACCESSIBILITY)})")
        if action not in ("toggle", "enable", "disable", "get"):
            raise AppError(ErrorCode.BAD_REQUEST,
                           f"unknown action '{action}' (toggle/enable/disable/get)")
        if not (self.use_goios and self.goios.is_available()):
            raise AppError(ErrorCode.INTERNAL_ERROR, "go-ios not available for accessibility")
        rc, out, err = self.goios.run([feature, action], udid=udid, timeout=20)
        if rc != 0:
            raise AppError(ErrorCode.INTERNAL_ERROR,
                           f"go-ios {feature} {action} failed", {"stderr": (err or "")[-200:]})
        enabled = None
        for line in reversed((out or "").strip().splitlines()):
            try:
                data = _json.loads(line)
                enabled = next((v for k, v in data.items() if "Enabled" in k), None)
                break
            except ValueError:
                continue
        return {"feature": feature, "action": action, "enabled": enabled}

    def set_mjpeg_scaling(self, udid: str, scaling: int) -> dict:
        """Live-adjust WDA's MJPEG downscale % (mjpegScalingFactor). Used by the
        multi-device grid to drop to ~70% (CPU relief — the re-encode cost scales
        with resolution × device count) and restore 100% when back to single view.
        Best-effort: needs WDA up; never raises."""
        scaling = max(10, min(100, int(scaling)))
        device = state.get_device(udid)
        applied = False
        if device and device.local_wda_port:
            with suppress(Exception):
                self._controller(udid, device.local_wda_port).update_settings(
                    {"mjpegScalingFactor": scaling}
                )
                applied = True
        return {"udid": udid, "scaling": scaling, "applied": applied}

    # ── controllers ──────────────────────────────────────────────────
    def controller(self, udid: str):
        with self._lock:
            cd_session = self._cd_sessions.get(udid)
            if cd_session is not None and cd_session.alive:
                ctrl = state.controllers.get(udid)
                if ctrl is None:
                    ctrl = CoreDeviceController(cd_session)
                    state.controllers[udid] = ctrl
                return ctrl
        device = state.get_device(udid)
        if not device or not device.local_wda_port:
            raise AppError(
                ErrorCode.WDA_NOT_RUNNING,
                f"Device {udid} is not connected. Call connect first.",
            )
        return self._controller(udid, device.local_wda_port)

    def _controller(self, udid: str, local_port: int) -> WDAController:
        with self._lock:
            ctrl = state.controllers.get(udid)
            if ctrl is None or getattr(ctrl, "base_url", "").endswith(str(local_port)) is False:
                ctrl = WDAController(
                    base_url=f"http://127.0.0.1:{local_port}", timeout=self.wda_timeout
                )
                state.controllers[udid] = ctrl
            return ctrl

    # ── screen providers ─────────────────────────────────────────────
    def make_screen_provider(
        self, udid: str, provider_name: Optional[str] = None, fps: Optional[int] = None
    ) -> BaseScreenProvider:
        device = state.get_device(udid)
        shot_fps = int(fps or self.config.get("IOS_SCREENSHOT_FPS", 8))
        cd_session = self._cd_sessions.get(udid)
        if cd_session is not None and cd_session.alive:
            return WdaScreenshotProvider(self.controller(udid), fps=shot_fps)
        if not device or not device.local_wda_port:
            raise AppError(ErrorCode.WDA_NOT_RUNNING, "Connect the device first")
        provider_name = (provider_name or self.config.get("IOS_SCREEN_PROVIDER", "mjpeg")).lower()
        controller = self._controller(udid, device.local_wda_port)

        if provider_name == "mjpeg":
            # WDA's MJPEG server listens on device port 9100; reuse the same
            # forwarded host but the MJPEG port. For phase 1 we forward 9100
            # alongside 8100 lazily via the same local port base + 1000.
            mjpeg_port = self._ensure_mjpeg_forward(udid)
            return WdaMjpegProvider(mjpeg_url=f"http://127.0.0.1:{mjpeg_port}")

        # default / fallback
        return WdaScreenshotProvider(
            controller,
            fps=shot_fps,
        )

    def make_screen_transport(self, udid: str):
        """Native HEVC over pymobiledevice3's userspace RSD.

        Reuses the device's shared :class:`CoreDeviceSession` when connected in
        zero-WDA CoreDevice mode, or opens its own tunnel alongside WDA.
        """
        from ios.screen_transport.hevc_rsd import HevcRsdTransport

        cd_session = self._cd_sessions.get(udid)
        if cd_session is not None and cd_session.alive:
            return HevcRsdTransport(
                udid,
                session=cd_session,
                enable_audio=self.audio_enabled,
            )
        device = state.get_device(udid)
        if not device or not device.local_wda_port:
            raise AppError(ErrorCode.WDA_NOT_RUNNING, "Connect the device first")
        return HevcRsdTransport(udid, enable_audio=self.audio_enabled)

    def fallback_provider(self, udid: str, fps: Optional[int] = None) -> BaseScreenProvider:
        cd_session = self._cd_sessions.get(udid)
        shot_fps = int(fps or self.config.get("IOS_SCREENSHOT_FPS", 8))
        if cd_session is not None and cd_session.alive:
            return WdaScreenshotProvider(self.controller(udid), fps=shot_fps)
        device = state.get_device(udid)
        if not device or not device.local_wda_port:
            # No WDA forward → there's nothing to screenshot. Surface a clean
            # WDA_NOT_RUNNING instead of building an http://127.0.0.1:None URL.
            raise AppError(ErrorCode.WDA_NOT_RUNNING, "Connect the device first")
        controller = self._controller(udid, device.local_wda_port)
        return WdaScreenshotProvider(controller, fps=shot_fps)

    def _ensure_mjpeg_forward(self, udid: str) -> int:
        """Forward the WDA MJPEG port (9100) for this device; return local port.

        Tracked under a distinct ``"<udid>#mjpeg"`` key in the same
        port-forward registry so it has an independent lifecycle from the
        WDA-control (8100) forward.
        """
        key = f"{udid}#mjpeg"
        if self.port_forward.health_check(key):
            return self.port_forward.local_port(key)  # type: ignore[return-value]
        base = int(self.config.get("IOS_LOCAL_PORT_START", 18100)) + 1000
        from utils.port_utils import find_free_port

        local = find_free_port(base)
        remote = int(self.config.get("IOS_MJPEG_REMOTE_PORT", 9100))
        handle = self.port_forward.start_forward(
            key, local_port=local, remote_port=remote, device_udid=udid
        )
        return handle.local_port

    # ── stream lifecycle (delegated to StreamService via registry) ───
    @staticmethod
    def stop_stream(udid: str) -> None:
        session = state.streams.get(udid)
        if session and hasattr(session, "stop"):
            session.stop()

    def shutdown(self) -> None:
        with suppress(Exception):
            from services import device_log

            device_log.stop_all()
        with suppress(Exception):
            self.webrtc.shutdown()
        for udid in list(state.streams.keys()):
            self.stop_stream(udid)
        with self._lock:
            cd_sessions = list(self._cd_sessions.values())
            self._cd_sessions.clear()
        for sess in cd_sessions:
            with suppress(Exception):
                sess.close()
        for proc in self._wda_procs.values():
            if proc is not None and proc.poll() is None:
                with suppress(Exception):
                    proc.terminate()
        self._wda_procs.clear()
        self.wda_launcher.stop_all()
        if self._goios_tunnel_enabled:
            with suppress(Exception):
                self.tunnel.stop()
        self.port_forward.stop_all()
