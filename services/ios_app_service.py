"""App management: list / install / uninstall installed apps.

Backed by pure pymobiledevice3 ``InstallationProxyService`` over usbmux —
independent of both WDA and go-ios, working as soon as the device is paired.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from pathlib import Path

from utils.app_errors import AppError, ErrorCode, classify_ios_error
from utils.logging_setup import get_logger

_log = get_logger(__name__)


def format_installed_apps(raw_apps: dict) -> list[dict]:
    """Normalize InstallationProxyService.get_apps() dict into sorted UI records."""
    apps = []
    for bundle_id, info in (raw_apps or {}).items():
        if not isinstance(info, dict):
            info = {}
        name = (
            info.get("CFBundleDisplayName")
            or info.get("CFBundleName")
            or bundle_id
        )
        version = str(
            info.get("CFBundleShortVersionString")
            or info.get("CFBundleVersion")
            or ""
        )
        apps.append(
            {
                "bundle_id": str(bundle_id),
                "name": str(name),
                "version": version,
                "file_sharing": bool(info.get("UIFileSharingEnabled")),
            }
        )
    apps.sort(key=lambda item: (item["name"].lower(), item["bundle_id"].lower()))
    return apps


_LIST_TIMEOUT = 30.0
_UNINSTALL_TIMEOUT = 45.0
_INSTALL_TIMEOUT = 300.0


def _active_rsd_session(udid: str):
    try:
        from services import get_adapter

        return get_adapter().active_rsd_session(udid)
    except (ImportError, RuntimeError, AttributeError):
        return None


def _run_proxy(udid: str, fn, timeout: float):
    """Run ``await fn(InstallationProxyService)`` over live RSD (Wi-Fi/CoreDevice) or usbmux."""
    sess = _active_rsd_session(udid)
    if sess is not None and sess.rsd is not None:
        async def _via_rsd():
            from pymobiledevice3.services.installation_proxy import InstallationProxyService

            async with InstallationProxyService(sess.rsd) as proxy:
                return await fn(proxy)

        return sess.run(_via_rsd(), timeout=timeout)

    async def _via_usbmux():
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.installation_proxy import InstallationProxyService

        lockdown = await create_using_usbmux(serial=udid)
        try:
            async with InstallationProxyService(lockdown) as proxy:
                result = await fn(proxy)
        finally:
            with suppress(Exception):
                await lockdown.close()
        return result

    return asyncio.run(asyncio.wait_for(_via_usbmux(), timeout=timeout))


class IOSAppService:
    @classmethod
    def list_apps(cls, udid: str, system: bool = False) -> dict:
        try:
            app_type = "Any" if system else "User"
            raw = _run_proxy(udid, lambda p: p.get_apps(application_type=app_type), _LIST_TIMEOUT)
            apps = format_installed_apps(raw)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise classify_ios_error(
                exc, default_code=ErrorCode.BAD_REQUEST, context="获取应用列表失败"
            ) from exc
        return {"apps": apps}

    @classmethod
    def uninstall(cls, udid: str, bundle_id: str) -> dict:
        try:
            _run_proxy(udid, lambda p: p.uninstall(bundle_id), _UNINSTALL_TIMEOUT)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise classify_ios_error(
                exc, default_code=ErrorCode.BAD_REQUEST, context=f"卸载应用失败 ({bundle_id})"
            ) from exc
        _log.info("uninstalled %s from %s", bundle_id, udid[:12])
        return {"bundle_id": bundle_id, "uninstalled": True}

    @classmethod
    def install(cls, udid: str, ipa_path: str) -> dict:
        try:
            _run_proxy(udid, lambda p: p.install_from_local(Path(ipa_path)), _INSTALL_TIMEOUT)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise classify_ios_error(
                exc, default_code=ErrorCode.BAD_REQUEST, context="安装 IPA 失败"
            ) from exc
        _log.info("installed ipa on %s", udid[:12])
        return {"installed": True, "detail": "ok"}
