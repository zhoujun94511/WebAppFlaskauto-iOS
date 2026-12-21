"""Device file transfer backed by pure pymobiledevice3 (AFC + HouseArrest).

Works over usbmux with zero go-ios dependency:
  * Media root (``app=None``): ``AfcService``
  * App sandbox (``app=<bundleId>``): ``HouseArrestService`` (tries
    ``VendContainer`` first, falls back to ``VendDocuments`` for App Store
    apps that expose ``UIFileSharingEnabled``).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from contextlib import asynccontextmanager, suppress
from typing import Optional

from utils.app_errors import AppError, ErrorCode, classify_ios_error
from utils.logging_setup import get_logger

_log = get_logger(__name__)

_INVALID_CHARS = set('"*/:<>?\\|')


def _child(parent: str, name: str) -> str:
    if parent in ("", "/"):
        return "/" + name
    return parent.rstrip("/") + "/" + name


def media_afc_path(path: str) -> str:
    """Map a panel path (``.`` or ``DCIM/100APPLE``) to an AFC absolute path."""
    raw = (path or ".").strip().replace("\\", "/")
    if raw in (".", "", "/"):
        return "/"
    return "/" + raw.strip("/")


def safe_filename(name: str, max_bytes: int = 200) -> Optional[str]:
    """Sanitize a filename for iOS AFC (strip forbidden chars, bound UTF-8 size)."""
    cleaned = "".join("_" if (ord(ch) < 32 or ch in _INVALID_CHARS) else ch for ch in (name or ""))
    cleaned = cleaned.strip().rstrip(".")
    if not cleaned or all(ch in (".", "_") for ch in cleaned):
        return None
    encoded = cleaned.encode("utf-8")
    if len(encoded) > max_bytes:
        stem, ext = _split_ext(cleaned)
        if len(ext.encode("utf-8")) > 16:
            ext = ""
        budget = max_bytes - len(ext.encode("utf-8"))
        while stem and len(stem.encode("utf-8")) > budget:
            stem = stem[:-1]
        cleaned = stem + ext
    return cleaned or None


def _split_ext(name: str) -> tuple[str, str]:
    idx = name.rfind(".")
    if idx > 0:
        return name[:idx], name[idx:]
    return name, ""


def numbered_filename(name: str, n: int) -> str:
    stem, ext = _split_ext(name)
    return f"{stem} ({n}){ext}"


_TREE_TIMEOUT = 30.0
_TRANSFER_TIMEOUT = 180.0


def _active_rsd_session(udid: str):
    try:
        from services import get_adapter

        return get_adapter().active_rsd_session(udid)
    except (ImportError, RuntimeError, AttributeError):
        return None


@asynccontextmanager
async def _open_afc_on(service_provider, app: Optional[str] = None):
    from pymobiledevice3.exceptions import PyMobileDevice3Exception
    from pymobiledevice3.services.afc import AfcService
    from pymobiledevice3.services.house_arrest import HouseArrestService

    if app:
        try:
            afc = await HouseArrestService.create(service_provider, bundle_id=app, documents_only=False)
        except (PyMobileDevice3Exception, OSError, RuntimeError):
            # App Store apps only allow VendDocuments
            afc = await HouseArrestService.create(service_provider, bundle_id=app, documents_only=True)
        try:
            yield afc
        finally:
            with suppress(Exception):
                await afc.close()
    else:
        async with AfcService(service_provider) as afc:
            yield afc


def _run_afc(udid: str, app: Optional[str], fn, timeout: float):
    """Run ``await fn(afc)`` over live CoreDevice RSD (Wi-Fi/USB) or usbmux with timeout."""
    sess = _active_rsd_session(udid)
    if sess is not None and sess.rsd is not None:
        async def _via_rsd():
            async with _open_afc_on(sess.rsd, app=app) as afc:
                return await fn(afc)

        return sess.run(_via_rsd(), timeout=timeout)

    async def _via_usbmux():
        from pymobiledevice3.lockdown import create_using_usbmux

        lockdown = await create_using_usbmux(serial=udid)
        try:
            async with _open_afc_on(lockdown, app=app) as afc:
                result = await fn(afc)
        finally:
            with suppress(Exception):
                await lockdown.close()
        return result

    return asyncio.run(asyncio.wait_for(_via_usbmux(), timeout=timeout))


class IOSFileService:
    @classmethod
    def tree(cls, udid: str, path: str = ".", app: Optional[str] = None) -> dict:
        remote = media_afc_path(path)
        try:
            entries = _run_afc(udid, app, lambda afc: cls._list_dir_on(afc, remote), _TREE_TIMEOUT)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise classify_ios_error(
                exc, default_code=ErrorCode.BAD_REQUEST, context=f"列举目录失败 ({path})"
            ) from exc
        return {"path": path, "app": app, "entries": entries}

    @staticmethod
    async def _list_dir_on(afc, remote: str) -> list[dict]:
        names = [name for name in await afc.listdir(remote) if name not in (".", "..")]
        # One AFC operation at a time; AFC is not safe to fan out concurrently.
        entries = []
        for name in names:
            child_path = _child(remote, name)
            is_dir = await afc.isdir(child_path)
            rel = media_afc_path(child_path).lstrip("/")
            entries.append({"name": name, "path": rel, "isDir": bool(is_dir)})
        entries.sort(key=lambda item: (not item["isDir"], item["name"].lower()))
        return entries

    @classmethod
    def pull_to_temp(cls, udid: str, src_path: str, app: Optional[str] = None) -> str:
        """Pull a device file into a fresh temp DIR and return its local path."""
        remote = media_afc_path(src_path)
        tmp_dir = tempfile.mkdtemp(prefix="iosfile_")
        raw_name = os.path.basename(remote.rstrip("/")) or "download"
        name = safe_filename(raw_name) or "download"
        local = os.path.join(tmp_dir, name)
        try:
            _run_afc(
                udid,
                app,
                lambda afc: afc.pull(remote, local, progress_bar=False),
                _TRANSFER_TIMEOUT,
            )
        except Exception as exc:  # noqa: BLE001
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise classify_ios_error(
                exc, default_code=ErrorCode.BAD_REQUEST, context=f"下载文件失败 ({src_path})"
            ) from exc
        if not os.path.exists(local):
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise AppError(ErrorCode.BAD_REQUEST, f"下载文件失败: {src_path}", {"src": src_path})
        return local

    @classmethod
    def push(cls, udid: str, local_path: str, dst_path: str, app: Optional[str] = None) -> dict:
        remote = media_afc_path(dst_path)
        try:
            final_remote = _run_afc(
                udid,
                app,
                lambda afc: cls._push_file_on(afc, local_path, remote),
                _TRANSFER_TIMEOUT,
            )
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise classify_ios_error(
                exc, default_code=ErrorCode.BAD_REQUEST, context=f"上传文件失败 ({dst_path})"
            ) from exc
        _log.info("pushed file to %s on %s", final_remote, udid[:12])
        return {"dst_path": final_remote, "pushed": True}

    @staticmethod
    async def _push_file_on(afc, local_path: str, remote: str) -> str:
        # If destination is a directory (or "/"), place sanitized basename inside it.
        is_dir = remote == "/"
        if not is_dir:
            with suppress(Exception):
                is_dir = await afc.isdir(remote)
        if is_dir:
            base = safe_filename(os.path.basename(local_path)) or "upload"
            target = _child(remote, base)
        else:
            parent = os.path.dirname(remote) or "/"
            base = safe_filename(os.path.basename(remote)) or "upload"
            target = _child(parent, base)

        # Avoid silently clobbering existing files by numbering collisions.
        parent_dir = os.path.dirname(target) or "/"
        file_name = os.path.basename(target)
        candidate = target
        for idx in range(1, 1000):
            exists = False
            with suppress(Exception):
                exists = bool(await afc.exists(candidate))
            if not exists:
                break
            candidate = _child(parent_dir, numbered_filename(file_name, idx))
        await afc.push(local_path, candidate, progress_bar=False)
        return candidate
