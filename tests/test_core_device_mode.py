"""Unit tests for unified iOS error classification, CoreDevice mode routing,
HID coordinate mapping, automation gating, and PyAV AAC-ELD initialization."""

from __future__ import annotations

import pytest

from ios.core_device_controller import (
    build_two_finger_report,
    char_to_hid_usages,
    passcode_key_reports,
    relock_allowed,
    to_hid_point,
)
from ios.device_models import IOSDevice
from ios.ios_adapter import IOSAdapter
from ios.screen_transport.hevc_rsd import PyAvAacEldDecoder
from services.ios_app_service import format_installed_apps
from services.ios_automation_service import IOSAutomationService
from services.ios_file_service import numbered_filename, safe_filename
from utils.app_errors import AppError, ErrorCode, classify_ios_error


@pytest.mark.parametrize(
    ("raw_exc", "expected_code"),
    [
        (RuntimeError("CoreDevice error 9022"), ErrorCode.DEVICE_IN_CALL),
        (RuntimeError("A phone or VoIP call is currently in progress"), ErrorCode.DEVICE_IN_CALL),
        (RuntimeError("Remote control requires iOS 27.0 (code 9021)"), ErrorCode.IOS_VERSION_UNSUPPORTED),
        (RuntimeError("DeveloperModeIsNotEnabledError"), ErrorCode.DEVELOPER_MODE_DISABLED),
        (RuntimeError("InvalidHostID"), ErrorCode.DEVICE_NOT_TRUSTED),
        (RuntimeError("PasswordProtected"), ErrorCode.DEVICE_LOCKED),
        (RuntimeError("Developer Disk Image mount failed"), ErrorCode.DDI_MOUNT_FAILED),
        (RuntimeError("Broken pipe"), ErrorCode.DEVICE_DISCONNECTED),
    ],
)
def test_classify_ios_error_maps_known_errors(raw_exc, expected_code):
    app_err = classify_ios_error(raw_exc)
    assert isinstance(app_err, AppError)
    assert app_err.code == expected_code


def test_classify_ios_error_passes_through_app_error_and_truncates():
    existing = AppError(ErrorCode.CONFLICT, "already classified")
    assert classify_ios_error(existing) is existing

    huge = classify_ios_error(RuntimeError("z" * 500), context="op")
    assert huge.code == ErrorCode.COREDEVICE_ERROR
    assert huge.message.startswith("op: ")
    assert len(huge.message) <= 250


def test_to_hid_point_portrait_and_landscape():
    assert to_hid_point(0, 0, 100, 200, "PORTRAIT") == (0, 0)
    assert to_hid_point(100, 200, 100, 200, "PORTRAIT") == (65535, 65535)
    assert to_hid_point(50, 100, 100, 200, "PORTRAIT") == (32768, 32768)
    # Out-of-bounds clamped safely
    assert to_hid_point(-50, 999, 100, 200, "PORTRAIT") == (0, 65535)
    # Landscape maps into portrait 0..65535
    lx, ly = to_hid_point(200, 0, 100, 200, "LANDSCAPE")
    assert lx == 0 and ly == 0


def test_control_backend_routing_and_capabilities():
    adapter_auto = IOSAdapter({"IOS_CONTROL_MODE": "auto", "IOS_ENABLE_AUTOMATION": "0"})
    assert adapter_auto.resolve_control_backend("27.2.1") == "coredevice"
    assert adapter_auto.resolve_control_backend("18.6.2") == "wda"

    caps_27 = adapter_auto.capabilities_for(IOSDevice(udid="a", ios_version="27.2.1"))
    assert caps_27["control_backend"] == "coredevice"
    assert caps_27["automation_enabled"] is False
    assert caps_27["stealth_dim"] is True
    assert caps_27["audio_supported"] is True

    caps_18 = adapter_auto.capabilities_for(IOSDevice(udid="b", ios_version="18.6.2"))
    assert caps_18["control_backend"] == "wda"
    assert caps_18["automation_enabled"] is False
    assert caps_18["stealth_dim"] is False
    assert caps_18["audio_supported"] is False

    adapter_auto_on = IOSAdapter({"IOS_CONTROL_MODE": "auto", "IOS_ENABLE_AUTOMATION": "1"})
    assert adapter_auto_on.resolve_control_backend("27.2.1") == "wda"
    assert adapter_auto_on.capabilities_for(IOSDevice(udid="a", ios_version="27.2.1"))["automation_enabled"] is True


def test_automation_service_blocked_when_disabled(monkeypatch):
    adapter = IOSAdapter({"IOS_ENABLE_AUTOMATION": "0"})
    monkeypatch.setattr("services.ios_automation_service.get_adapter", lambda: adapter)
    with pytest.raises(AppError) as exc_info:
        IOSAutomationService.foreground("udid-1")
    assert exc_info.value.code == ErrorCode.FEATURE_DISABLED


def test_pyav_aac_eld_decoder_initializes_and_handles_empty():
    dec = PyAvAacEldDecoder()
    assert dec.decode(b"") == b""


def test_safe_filename_and_numbering():
    assert safe_filename("a/b:c*?.txt") == "a_b_c__.txt"
    assert safe_filename("  hello.  ") == "hello"
    assert safe_filename("...") is None
    assert safe_filename("_._") is None
    long_utf8 = ("测" * 90) + ".mp4"
    sanitized = safe_filename(long_utf8)
    assert sanitized is not None
    assert len(sanitized.encode("utf-8")) <= 200
    assert sanitized.endswith(".mp4")
    assert numbered_filename("photo.jpg", 2) == "photo (2).jpg"
    assert numbered_filename(".bashrc", 1) == ".bashrc (1)"


def test_format_installed_apps_sorts_and_extracts_file_sharing():
    raw = {
        "com.example.z": {"CFBundleDisplayName": "Zeta", "CFBundleShortVersionString": "1.2", "UIFileSharingEnabled": True},
        "com.example.a": {"CFBundleName": "Alpha", "CFBundleVersion": "42"},
    }
    apps = format_installed_apps(raw)
    assert [a["bundle_id"] for a in apps] == ["com.example.a", "com.example.z"]
    assert apps[0]["version"] == "42" and apps[0]["file_sharing"] is False
    assert apps[1]["name"] == "Zeta" and apps[1]["file_sharing"] is True


def test_passcode_key_reports_and_relock_rate_limit():
    assert char_to_hid_usages("a") == [0x04]
    assert char_to_hid_usages("A") == [0xE1, 0x04]
    # 6-digit numeric passcode does not append Enter
    six = passcode_key_reports("123456")
    assert len(six) == 6
    # Alphanumeric passcode appends Enter (0x28)
    alpha = passcode_key_reports("ab12")
    assert alpha[-1] == [0x28]

    recent: list[float] = []
    assert relock_allowed(10.0, None, recent) is True
    # Within 1s of last unlock -> blocked
    assert relock_allowed(10.5, 10.0, recent) is False
    assert relock_allowed(12.0, 10.0, recent) is True
    assert relock_allowed(15.0, 12.0, recent) is True
    # 4th attempt within 30s -> blocked
    assert relock_allowed(20.0, 15.0, recent) is False
    # After 30s window clears -> allowed again
    assert relock_allowed(45.0, 15.0, recent) is True


def test_build_two_finger_report_length_and_header():
    rep = build_two_finger_report(True, (1000, 2000), (3000, 4000), timestamp=1234)
    assert len(rep) == 58
    assert rep[0] == 0x09 and rep[1] == 0x02


def test_per_device_locks_and_shutdown_closes_coredevice_sessions():
    adapter = IOSAdapter({})
    assert adapter._device_lock("dev-a") is adapter._device_lock("dev-a")
    assert adapter._device_lock("dev-a") is not adapter._device_lock("dev-b")

    from typing import Any, cast

    closed = []

    class _FakeSession:
        @staticmethod
        def close():
            closed.append(True)

    adapter._cd_sessions["dev-a"] = cast(Any, _FakeSession())
    adapter.shutdown()
    assert closed == [True]
    assert "dev-a" not in adapter._cd_sessions


def test_sqlite_busy_timeout_configured():
    from services import app_db

    conn = app_db.get_conn()
    try:
        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        assert timeout >= 10000
    finally:
        conn.close()


def test_file_inline_preview_allowlist_blocks_active_content():
    from api.files_api import is_safe_inline_filename

    for safe in ("photo.PNG", "clip.mp4", "doc.pdf", "notes.txt", "data.json"):
        assert is_safe_inline_filename(safe) is True
    for unsafe in ("evil.html", "xss.htm", "icon.svg", "payload.js", "feed.xml", "noext"):
        assert is_safe_inline_filename(unsafe) is False


def test_file_access_enforces_reservation_ownership(monkeypatch):
    from api.files_api import _assert_file_access
    from services import auth_service, reservation_service

    monkeypatch.setenv("IOS_REQUIRE_AUTH", "1")
    monkeypatch.setattr(auth_service, "current_user", lambda: {"id": 99, "role": "user"})

    def _deny(_udid, _user):
        raise reservation_service.ReservationError("请先占用设备")

    monkeypatch.setattr(reservation_service, "assert_owner", _deny)
    with pytest.raises(AppError) as exc_info:
        _assert_file_access("udid-locked")
    assert exc_info.value.code == ErrorCode.RESERVATION_DENIED
    assert exc_info.value.http_status == 403


def test_match_process_pids_handles_coredevice_executable_url_and_private_prefix():
    from ios.core_device_controller import match_process_pids

    procs = [
        {
            "processIdentifier": 412,
            "executableURL": {
                "relative": "file:///private/var/containers/Bundle/Application/AAA-111/DragonRead.app/DragonRead"
            },
        },
        {
            "processIdentifier": 413,
            "executableURL": {
                "relative": "file:///var/containers/Bundle/Application/AAA-111/DragonRead.app/PlugIns/Widget.appex/Widget"
            },
        },
        {
            "processIdentifier": 999,
            "executableURL": {
                "relative": "file:///private/var/containers/Bundle/Application/BBB-222/Other.app/Other"
            },
        },
    ]
    app_path = "/var/containers/Bundle/Application/AAA-111/DragonRead.app"
    assert match_process_pids(procs, "com.dragon.read", app_path) == [412, 413]
    assert match_process_pids(procs, "com.other.app", "") == []


def test_coredevice_session_concurrent_start_spawns_only_one_thread():
    import threading
    import time
    from ios.core_device_session import CoreDeviceSession

    sess = CoreDeviceSession("udid-race", connect_timeout=5.0)
    starts = []

    def _fake_thread_main():
        starts.append(threading.current_thread().ident)
        time.sleep(0.08)
        with sess._lock:
            sess._alive = True
            sess._rsd = object()
            sess._loop = type("_Loop", (), {"is_running": lambda self: True})()
            sess._starting = False
        sess._ready.set()
        time.sleep(0.2)

    sess._thread_main = _fake_thread_main  # type: ignore[method-assign]
    errs = []

    def _call():
        try:
            sess.start()
        except Exception as exc:  # noqa: BLE001
            errs.append(exc)

    threads = [threading.Thread(target=_call) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=3.0)

    assert not errs
    assert len(starts) == 1
    with sess._lock:
        sess._alive = False
        sess._loop = None
        sess._rsd = None


def test_stream_unhealthy_ignores_stale_session():
    from services.ios_stream_service import IOSStreamService
    from services.runtime_state import state

    svc = IOSStreamService({})
    released = []

    class _Sess:
        def __init__(self, name):
            self.provider_name = name

        def release(self):
            released.append(self.provider_name)

    old_s = _Sess("old")
    new_s = _Sess("new")
    udid = "udid-stale-stream"
    state.streams[udid] = new_s
    try:
        svc._on_unhealthy(udid, session=old_s)
        assert state.streams.get(udid) is new_s
        assert released == []
    finally:
        state.streams.pop(udid, None)


def test_encoded_stream_send_config_to_replays_cached_config():
    from ios.screen_transport.base import BaseScreenTransport
    from services.encoded_stream import EncodedStreamSession
    import services.encoded_stream as es_mod

    emitted = []
    keyframes = []

    class _FakeTransport(BaseScreenTransport):
        name = "hevc"

        def start(self) -> None:
            pass

        def stop(self) -> None:
            pass

        def read_packet(self):
            return None

        def health(self) -> bool:
            return True

        def request_keyframe(self) -> None:
            keyframes.append(self.name == "hevc")

    orig_emit = es_mod._emit_safe
    es_mod._emit_safe = lambda ev, payload, room: emitted.append((ev, payload, room))
    try:
        sess = EncodedStreamSession("udid-hevc", _FakeTransport())
        assert sess.send_config_to("sid-2") is False
        sess._last_config = {"udid": "udid-hevc", "codec": "hev1.1.6.L150.B0", "description": "AA=="}
        assert sess.send_config_to("sid-2") is True
        assert [e[0] for e in emitted] == ["stream:started", "stream:hevc-config"]
        assert emitted[1][2] == "sid-2"
        assert keyframes == [True]
    finally:
        es_mod._emit_safe = orig_emit


def test_normalize_orientation_preserves_four_directions_and_window_size():
    from ios.core_device_controller import CoreDeviceController, normalize_orientation
    from ios.core_device_session import CoreDeviceSession

    assert normalize_orientation("PORTRAIT") == "PORTRAIT"
    assert normalize_orientation("PORTRAIT_UPSIDE_DOWN") == "PORTRAIT_UPSIDEDOWN"
    assert normalize_orientation("LANDSCAPE_LEFT") == "LANDSCAPE_LEFT"
    assert normalize_orientation("LANDSCAPE_RIGHT") == "LANDSCAPE_RIGHT"

    ctrl = CoreDeviceController(CoreDeviceSession("udid-orient"))
    ctrl._screen_size = (1179, 2556)
    ctrl._orientation = "PORTRAIT"
    assert ctrl.get_window_size() == (1179, 2556)
    ctrl._orientation = "LANDSCAPE_RIGHT"
    assert ctrl.get_window_size() == (2556, 1179)


def test_coredevice_touch_requires_active_media_stream():
    from ios.core_device_controller import CoreDeviceController
    from ios.core_device_session import CoreDeviceSession

    sess = CoreDeviceSession("udid-no-stream")
    ctrl = CoreDeviceController(sess)
    ctrl._screen_size = (1179, 2556)
    with pytest.raises(AppError) as exc_info:
        ctrl.tap(100, 100)
    assert exc_info.value.code == ErrorCode.SCREEN_PROVIDER_FAILED


def test_coredevice_continuous_touch_event_validates_phase_and_stream():
    from ios.core_device_controller import CoreDeviceController
    from ios.core_device_session import CoreDeviceSession

    sess = CoreDeviceSession("udid-touch-stream")
    ctrl = CoreDeviceController(sess)
    ctrl._screen_size = (1179, 2556)
    with pytest.raises(AppError) as bad_phase:
        ctrl.touch_event("hover", 10, 20)
    assert bad_phase.value.code == ErrorCode.BAD_REQUEST

    with pytest.raises(AppError) as no_stream:
        ctrl.touch_event("down", 10, 20)
    assert no_stream.value.code == ErrorCode.SCREEN_PROVIDER_FAILED


def test_control_service_uses_live_rotated_coredevice_dimensions():
    from ios.core_device_controller import CoreDeviceController
    from ios.core_device_session import CoreDeviceSession
    from services.ios_control_service import IOSControlService
    from services.runtime_state import state

    udid = "udid-rotate-map"
    dev = IOSDevice(udid=udid, ios_version="27.2", connected=True, screen_width=1179, screen_height=2556)
    state.devices[udid] = dev
    ctrl = CoreDeviceController(CoreDeviceSession(udid))
    ctrl._screen_size = (1179, 2556)
    ctrl._orientation = "LANDSCAPE_RIGHT"
    try:
        svc = IOSControlService()
        w, h = svc._device_size(udid, ctrl)
        assert (w, h) == (2556, 1179)
        assert (dev.screen_width, dev.screen_height) == (2556, 1179)
    finally:
        state.devices.pop(udid, None)


def test_control_events_emit_control_error_not_stream_error(monkeypatch):
    from socketio_handlers import control_events

    emitted = []

    class _FakeSio:
        def __init__(self):
            self.handlers = {}

        def on(self, name):
            def _wrap(fn):
                self.handlers[name] = fn
                return fn
            return _wrap

        @staticmethod
        def emit(ev, payload):
            emitted.append((ev, payload))

    sio = _FakeSio()
    control_events.register(sio)
    monkeypatch.setattr("socketio_handlers.reservation_gate", lambda _u: None)
    monkeypatch.setattr(
        control_events._svc,
        "touch_event",
        lambda _u, _d: (_ for _ in ()).throw(AppError(ErrorCode.SCREEN_PROVIDER_FAILED, "no stream")),
    )
    sio.handlers["control:touch"]({"udid": "u-1", "phase": "down", "x": 1, "y": 1})
    assert len(emitted) == 1
    assert emitted[0][0] == "control:error"
    assert emitted[0][1]["udid"] == "u-1"


def test_pyav_aac_eld_decoder_handles_corrupt_packet_on_pyav16():
    from ios.screen_transport.hevc_rsd import PyAvAacEldDecoder

    dec = PyAvAacEldDecoder()
    # Must return b"" on garbage audio AU instead of crashing with AttributeError('AVError')
    assert dec.decode(b"\xff\x00\xde\xad\xbe\xef") == b""


def test_ensure_self_signed_cert_generates_san_cert(tmp_path):
    from cryptography import x509
    from utils.tls_cert import ensure_self_signed_cert

    c, k = ensure_self_signed_cert(
        tmp_path / "srv.crt", tmp_path / "srv.key", extra_hosts=["10.0.0.8"], force=True
    )
    assert c.exists() and k.exists()
    cert = x509.load_pem_x509_certificate(c.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    names = {str(x.value) for x in san}
    assert "localhost" in names
    assert "127.0.0.1" in names
    assert "10.0.0.8" in names


def test_wifi_device_merge_and_connection_type(monkeypatch):
    from ios.device_manager import IOSDeviceManager
    from ios.device_models import IOSDevice

    net_dev = IOSDevice.from_pymobiledevice3_output(
        {"Identifier": "u-net", "ConnectionType": "Network", "DeviceName": "AirPhone"}
    )
    assert net_dev.connection_type == "wifi"

    usb_dev = IOSDevice(udid="u-both", name="USBPhone", connection_type="usb")
    monkeypatch.setattr(
        "ios.wifi_pairing.get_cached_wifi_devices",
        lambda: [
            {"udid": "u-both", "name": "USBPhone", "product_type": "iPhone17,5", "ios_version": "27.2.1"},
            {"udid": "u-wifi", "name": "WirelessPhone", "product_type": "iPhone17,5", "ios_version": "27.2.1"},
        ],
    )
    merged = IOSDeviceManager._merge_wifi_devices([usb_dev])
    by_udid = {d.udid: d for d in merged}
    assert set(by_udid.keys()) == {"u-both", "u-wifi"}
    assert by_udid["u-both"].connection_type == "usb"
    assert by_udid["u-wifi"].connection_type == "wifi"
    assert by_udid["u-wifi"].ios_version == "27.2.1"


def test_disable_wifi_revokes_record_and_cache(tmp_path, monkeypatch):
    from ios import wifi_pairing

    fake_rec = tmp_path / "remote_u-rev.plist"
    fake_rec.write_bytes(b"plist")
    fake_meta = tmp_path / "wifi_devices.json"
    fake_meta.write_text('{"u-rev": {"udid": "u-rev", "name": "Test"}}', encoding="utf-8")

    monkeypatch.setattr(wifi_pairing, "_remote_pair_record_path", lambda _u: fake_rec)
    monkeypatch.setattr(wifi_pairing, "_META_PATH", fake_meta)
    wifi_pairing._WIFI_CACHE["u-rev"] = {"udid": "u-rev"}

    assert wifi_pairing.is_wifi_paired("u-rev") is True
    res = wifi_pairing.disable_wifi("u-rev")
    assert res["wifi_enabled"] is False
    assert res["pair_record_removed"] is True
    assert not fake_rec.exists()
    assert wifi_pairing.is_wifi_paired("u-rev") is False
    assert "u-rev" not in wifi_pairing._WIFI_CACHE


def test_wifi_tunnel_refcount_protects_concurrent_tunnels():
    from types import SimpleNamespace
    from ios import wifi_pairing

    fake_ts = SimpleNamespace(USE_USERSPACE_TUNNEL=False)
    wifi_pairing._WIFI_TUNNEL_REFS = 0
    wifi_pairing._acquire_userspace_tunnel(fake_ts)
    wifi_pairing._acquire_userspace_tunnel(fake_ts)
    assert fake_ts.USE_USERSPACE_TUNNEL is True
    wifi_pairing._release_userspace_tunnel(fake_ts)
    assert fake_ts.USE_USERSPACE_TUNNEL is True  # second tunnel still active
    wifi_pairing._release_userspace_tunnel(fake_ts)
    assert fake_ts.USE_USERSPACE_TUNNEL is False


def test_discover_keeps_live_wifi_session_after_cache_expires(monkeypatch):
    from ios.device_models import IOSDevice
    from ios.ios_adapter import IOSAdapter
    from services.runtime_state import state

    udid = "u-wifi-live"
    dev = IOSDevice(udid=udid, name="AirPhone", connection_type="wifi", connected=True)
    state.upsert_device(dev)
    adapter = IOSAdapter({})

    class _AliveWifiSession:
        alive = True
        prefer_wifi = True

    adapter._cd_sessions[udid] = _AliveWifiSession()  # type: ignore[assignment]
    monkeypatch.setattr(adapter.device_manager, "scan_devices", lambda: [])
    disconnected = []
    monkeypatch.setattr(adapter, "disconnect", lambda u: disconnected.append(u))
    try:
        adapter.discover()
        assert udid not in disconnected
        assert state.get_device(udid) is not None
    finally:
        adapter._cd_sessions.pop(udid, None)
        state.devices.pop(udid, None)


def test_coredevice_session_run_closes_coro_on_start_failure():
    from ios.core_device_session import CoreDeviceSession

    sess = CoreDeviceSession("u-fail")
    sess.start = lambda: (_ for _ in ()).throw(AppError(ErrorCode.DEVICE_DISCONNECTED, "gone"))  # type: ignore[method-assign]

    async def _noop():
        return 1

    coro = _noop()
    with pytest.raises(AppError):
        sess.run(coro)
    assert coro.cr_frame is None  # coroutine was closed, not leaked










