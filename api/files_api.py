"""Device file transfer HTTP API: tree (list) / pull (download) / push (upload).

Scope: the AFC media root (the device's general file area — Downloads, DCIM,
…). No admin, no tunnel. App-sandbox access (house_arrest) isn't reliable
no-admin on iOS 17+, so it's intentionally not exposed.
"""

from __future__ import annotations

import os
import tempfile
from contextlib import suppress

from flask import Blueprint, after_this_request, jsonify, request, send_file

from api import api
from services import auth_service, reservation_service as reservations
from services.ios_file_service import IOSFileService
from services.request_validators import require
from utils.app_errors import AppError, ErrorCode

bp = Blueprint("files", __name__, url_prefix="/api/devices")
_svc = IOSFileService()

# Only allow inline browser preview for safe media/document extensions;
# active content (.html, .svg, .js, .xml, ...) is always forced to download.
_SAFE_INLINE_EXTS = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico", ".heic",
        ".mp4", ".mov", ".m4v", ".webm",
        ".mp3", ".m4a", ".wav", ".ogg", ".aac", ".flac",
        ".pdf", ".txt", ".log", ".json", ".csv", ".md",
    }
)


def is_safe_inline_filename(name: str) -> bool:
    ext = os.path.splitext((name or "").strip().lower())[1]
    return ext in _SAFE_INLINE_EXTS


def _assert_file_access(udid: str) -> None:
    """Enforce reservation ownership on file read routes (matches /syslog)."""
    if os.environ.get("IOS_REQUIRE_AUTH", "1") == "0":
        return
    try:
        reservations.assert_owner(udid, auth_service.current_user())
    except reservations.ReservationError as exc:
        raise AppError(ErrorCode.RESERVATION_DENIED, str(exc)) from exc


@bp.get("/<udid>/files/tree")
@api
def tree(udid: str):
    _assert_file_access(udid)
    return _svc.tree(udid, request.args.get("path", "."))


@bp.get("/<udid>/files/pull")
def pull(udid: str):
    """Download a device file. Raw route — streams bytes, not the JSON envelope."""
    try:
        _assert_file_access(udid)
    except AppError as exc:
        return jsonify(exc.to_dict()), exc.http_status
    src = request.args.get("path")
    if not src:
        return jsonify({"success": False, "code": ErrorCode.BAD_REQUEST,
                        "message": "path required", "detail": {}}), 400
    try:
        local = _svc.pull_to_temp(udid, src)
    except AppError as exc:
        return jsonify(exc.to_dict()), exc.http_status

    @after_this_request
    def _cleanup(response):
        import shutil
        shutil.rmtree(os.path.dirname(local), ignore_errors=True)
        return response

    # ?inline=1 → render in the browser only for safe media/text extensions.
    want_inline = request.args.get("inline") in ("1", "true", "yes")
    name = os.path.basename(src.rstrip("/")) or "download"
    allow_inline = want_inline and is_safe_inline_filename(name)
    resp = send_file(local, as_attachment=not allow_inline, download_name=name)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if allow_inline:
        resp.headers["Content-Security-Policy"] = "sandbox"
    return resp


@bp.post("/<udid>/files/push")
@api
def push(udid: str):
    """Upload a file to the device AFC root (multipart ``file`` + form ``dst_path``)."""
    f = request.files.get("file")
    if f is None or not f.filename:
        raise AppError(ErrorCode.BAD_REQUEST, "no file uploaded (multipart field 'file')")
    require(request.form, "dst_path")
    dst_path = str(request.form["dst_path"])
    fd, local = tempfile.mkstemp(suffix="_upload")
    os.close(fd)
    try:
        f.save(local)
        return _svc.push(udid, local, dst_path)
    finally:
        with suppress(OSError):
            os.remove(local)
