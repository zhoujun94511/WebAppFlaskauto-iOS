"""Unified error codes + API response helpers.

Every HTTP/Socket.IO payload uses one of two shapes:

    success: {"success": true,  "data": {...}, "message": "ok"}
    failure: {"success": false, "code": "...", "message": "...", "detail": {...}}

Business errors raise :class:`AppError` carrying a stable ``code`` from
:class:`ErrorCode`; the API layer turns it into the failure envelope.
"""

from __future__ import annotations

from contextlib import suppress
from typing import Any, Optional


class ErrorCode:
    """Stable machine-readable error codes (mirrored in the README + frontend)."""

    PYMOBILEDEVICE3_NOT_INSTALLED = "PYMOBILEDEVICE3_NOT_INSTALLED"
    NO_IOS_DEVICE = "NO_IOS_DEVICE"
    DEVICE_NOT_TRUSTED = "DEVICE_NOT_TRUSTED"
    DEVELOPER_MODE_DISABLED = "DEVELOPER_MODE_DISABLED"
    DEVICE_DISCONNECTED = "DEVICE_DISCONNECTED"
    PORT_FORWARD_FAILED = "PORT_FORWARD_FAILED"
    WDA_NOT_RUNNING = "WDA_NOT_RUNNING"
    WDA_REQUEST_FAILED = "WDA_REQUEST_FAILED"
    SCREEN_PROVIDER_FAILED = "SCREEN_PROVIDER_FAILED"
    MJPEG_STREAM_FAILED = "MJPEG_STREAM_FAILED"
    SCREENSHOT_FAILED = "SCREENSHOT_FAILED"
    COORDINATE_MAPPING_FAILED = "COORDINATE_MAPPING_FAILED"
    LOCAL_PORT_IN_USE = "LOCAL_PORT_IN_USE"
    IOS17_TUNNEL_FAILED = "IOS17_TUNNEL_FAILED"
    DEVICE_IN_CALL = "DEVICE_IN_CALL"
    IOS_VERSION_UNSUPPORTED = "IOS_VERSION_UNSUPPORTED"
    DEVICE_LOCKED = "DEVICE_LOCKED"
    DDI_MOUNT_FAILED = "DDI_MOUNT_FAILED"
    COREDEVICE_ERROR = "COREDEVICE_ERROR"
    FEATURE_DISABLED = "FEATURE_DISABLED"
    # Auth / multi-user / reservations
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    RATE_LIMITED = "RATE_LIMITED"
    RESERVATION_DENIED = "RESERVATION_DENIED"
    # Generic fallbacks
    BAD_REQUEST = "BAD_REQUEST"
    INTERNAL_ERROR = "INTERNAL_ERROR"


# HTTP status hints for common codes (the rest default to 400).
_HTTP_STATUS = {
    ErrorCode.PYMOBILEDEVICE3_NOT_INSTALLED: 503,
    ErrorCode.NO_IOS_DEVICE: 404,
    ErrorCode.DEVICE_DISCONNECTED: 409,
    ErrorCode.WDA_NOT_RUNNING: 409,
    ErrorCode.LOCAL_PORT_IN_USE: 409,
    ErrorCode.DEVICE_IN_CALL: 409,
    ErrorCode.DEVICE_LOCKED: 409,
    ErrorCode.DDI_MOUNT_FAILED: 409,
    ErrorCode.IOS_VERSION_UNSUPPORTED: 400,
    ErrorCode.COREDEVICE_ERROR: 502,
    ErrorCode.FEATURE_DISABLED: 403,
    ErrorCode.INTERNAL_ERROR: 500,
    ErrorCode.WDA_REQUEST_FAILED: 502,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.RESERVATION_DENIED: 403,
}


class AppError(Exception):
    """A business error carrying a stable code + optional structured detail."""

    def __init__(
        self,
        code: str,
        message: str = "",
        detail: Optional[dict] = None,
        http_status: Optional[int] = None,
    ):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.detail = detail or {}
        self.http_status = http_status or _HTTP_STATUS.get(code, 400)

    def to_dict(self) -> dict:
        return {
            "success": False,
            "code": self.code,
            "message": self.message,
            "detail": self.detail,
        }


def ok(data: Any = None, message: str = "ok") -> dict:
    return {"success": True, "data": data if data is not None else {}, "message": message}


def err(code: str, message: str = "", detail: Optional[dict] = None) -> dict:
    return AppError(code, message, detail).to_dict()


def truncate_error_text(text: str, limit: int = 240) -> str:
    """Keep error messages concise and strip huge plist/stack dumps."""
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) > limit:
        return cleaned[:limit] + "..."
    return cleaned


def classify_ios_error(
    exc: BaseException,
    *,
    default_code: str = ErrorCode.COREDEVICE_ERROR,
    context: str = "",
) -> AppError:
    """Map raw pymobiledevice3 / CoreDevice / lockdown / usbmux exceptions into
    a unified :class:`AppError` with stable ErrorCode and actionable message.
    """
    if isinstance(exc, AppError):
        return exc

    with suppress(Exception):
        from pymobiledevice3.remote.core_device.display_service import is_media_in_use_error

        if is_media_in_use_error(exc):
            return AppError(
                ErrorCode.DEVICE_IN_CALL,
                "设备当前正在语音或视频通话中（CoreDevice 9022），请先挂断通话再重试",
                {"coredevice_code": 9022},
            )

    raw = str(exc) or type(exc).__name__
    low = raw.lower()
    short = truncate_error_text(raw)

    if "9022" in raw or "call is currently in progress" in low:
        return AppError(
            ErrorCode.DEVICE_IN_CALL,
            "设备当前正在语音或视频通话中（CoreDevice 9022），请先挂断通话再重试",
            {"coredevice_code": 9022},
        )
    if "9021" in raw or "requires ios 27" in low:
        return AppError(
            ErrorCode.IOS_VERSION_UNSUPPORTED,
            "当前设备系统版本不支持原生远程控制（CoreDevice 9021，需要 iOS 27.0+）",
            {"coredevice_code": 9021},
        )
    if (
        "developermodeisnotenabled" in low
        or "developer mode" in low
        or "开发者模式" in raw
    ):
        return AppError(
            ErrorCode.DEVELOPER_MODE_DISABLED,
            "设备未开启「开发者模式」，请在 设置 → 隐私与安全性 → 开发者模式 中开启并重启后重试",
        )
    if (
        "invalidhostid" in low
        or "pairingdialogresponsepending" in low
        or "pair record" in low
        or "not paired" in low
        or "trust this computer" in low
    ):
        return AppError(
            ErrorCode.DEVICE_NOT_TRUSTED,
            "设备尚未信任此电脑或配对记录已失效，请解锁设备并点击「信任」后重试",
        )
    if (
        "passwordprotected" in low
        or "device is locked" in low
        or "passcode" in low
    ):
        return AppError(
            ErrorCode.DEVICE_LOCKED,
            "设备处于锁屏状态，请先解锁设备后重试",
        )
    if (
        "developer disk image" in low
        or "image mounter" in low
        or "ddi" in low
    ):
        return AppError(
            ErrorCode.DDI_MOUNT_FAILED,
            f"开发者磁盘镜像（DDI）挂载失败：{short}",
        )
    if (
        "broken pipe" in low
        or "connection reset" in low
        or "muxerror" in low
        or "device not found" in low
        or "not connected" in low
        or "disconnected" in low
    ):
        return AppError(
            ErrorCode.DEVICE_DISCONNECTED,
            "设备连接已断开，请检查数据线连接后重试",
        )
    if isinstance(exc, TimeoutError) or (
        isinstance(exc, OSError) and ("timed out" in low or "timeout" in low)
    ):
        return AppError(
            default_code,
            f"{context}超时，请确认设备已亮屏解锁并检查连接后重试"
            if context
            else "设备响应超时，请确认设备已亮屏解锁并检查连接后重试",
        )

    msg = f"{context}: {short}" if context else short
    return AppError(default_code, msg)
