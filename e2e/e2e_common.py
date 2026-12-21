"""Shared helper for the real-device e2e scripts now that auth is always on.

Logs in as the seeded admin (admin bypasses the reservation gate) and returns a
cookie-carrying requests.Session plus the Cookie header to hand to a Socket.IO
client (so user_from_socket() resolves on the websocket/polling handshake too).
"""

from __future__ import annotations

import os
from contextlib import suppress

import requests


def isolated_backend_env(**overrides: str) -> dict[str, str]:
    """Child env for an isolated HTTP backend.

    ``app.py`` loads ``.env`` without overriding process env. Force
    ``HTTPS_ENABLED=0`` so e2e health checks stay on ``http://127.0.0.1``.
    """
    env = os.environ.copy()
    env["HTTPS_ENABLED"] = "0"
    for key, value in overrides.items():
        env[key] = str(value)
    return env


def disconnect_connected(session: requests.Session, base: str) -> None:
    """Best-effort disconnect so leftover WDA / CoreDevice sessions do not linger."""
    with suppress(Exception):
        body = session.get(base + "/api/devices?rescan=0", timeout=15).json()
        for device in (body.get("data") or {}).get("devices") or []:
            if device.get("connected") and device.get("udid"):
                with suppress(Exception):
                    session.post(
                        base + f"/api/devices/{device['udid']}/disconnect",
                        timeout=30,
                    )


def admin_session(base: str) -> tuple[requests.Session, dict]:
    s = requests.Session()
    r = s.post(base + "/api/auth/login",
               json={"username": "admin", "password": "admin123"}, timeout=30)
    if r.status_code != 200:
        raise SystemExit(f"[e2e] admin login failed: {r.status_code} {r.text[:120]}")
    cookie = s.cookies.get("session")
    return s, ({"Cookie": f"session={cookie}"} if cookie else {})
