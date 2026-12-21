<div align="center">

# Browser-based iOS Real-Device Mirroring & Control Platform

<img src="frontend/public/logo.svg" width="96" alt="WebAppFlaskauto-iOS logo" />

**A Dual-Engine Web-based iOS Screen Mirroring, Control, and Operations Platform (Zero-WDA CoreDevice on iOS 27+, Auto-Fallback to WDA on Older iOS)**

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://python.org)
[![Flask](https://img.shields.io/badge/Flask-3.x-green.svg)](https://flask.palletsprojects.com)
[![Vue](https://img.shields.io/badge/Vue-3.x-42b883.svg)](https://vuejs.org)
[![WebRTC](https://img.shields.io/badge/WebRTC-aiortc-orange.svg)](https://github.com/aiortc/aiortc)
[![pymobiledevice3](https://img.shields.io/badge/pymobiledevice3-pure--python-blueviolet.svg)](https://github.com/doronz88/pymobiledevice3)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[中文](README.md) • [English](README_en.md)

[Features](#features) • [Quick Start](#quick-start) • [Security](#security-design) • [API](#api-reference) • [Troubleshooting](#troubleshooting) • [Acknowledgments](#acknowledgments)

</div>

> This repo is the **iOS counterpart** of the Android project **WebAppFlaskscrcpy**. It deliberately mirrors that project's architecture and tech stack (Flask + Flask-SocketIO backend, `api/` + `services/` + a platform adapter, a Vue 3 frontend with `components/` + `composables/`) so the two can be merged into one platform later. **This repo implements iOS only.**

## Introduction

WebAppFlaskauto-iOS is a **pure-browser** iOS real-device mirroring and control platform. With no client to install, open a web page to: discover connected iPhones/iPads, mirror screen & audio live, remotely tap/drag/swipe/type/sync clipboard, screenshot, manage apps, browse/preview/transfer files, watch live syslog, and optionally run UI-automation locators.

Under the hood it uses a **dual-engine architecture (`IOS_CONTROL_MODE=auto`)**:
- **iOS 27+ (Zero-WDA CoreDevice by default)**: pure-Python `pymobiledevice3` opens a shared userspace CoreDevice RSD tunnel for native **HEVC hardware streaming (WebCodecs)**, **48 kHz audio (WebAudio)**, and **CoreDevice HID touch/continuous drag/keys/clipboard/stealth-dim** — no WDA signing or runner required.
- **iOS < 27 (Auto-fallback to WDA)**: bundled **go-ios** brings up an admin-free tunnel and **WebDriverAgent (WDA)** for **WDA MJPEG** (optional WebRTC re-encode) and screenshot fallback.
- **Discovery, apps & files**: pure-Python `pymobiledevice3` (`usbmux`, `InstallationProxy`, `AFC`, `HouseArrest`).

On top of mirroring, the platform ships a full **account system** and a **device reservation (occupancy)** model, so it works as a shared team iOS device-ops console: who's using which device is obvious, and admins can force-release and manage users.

## Screenshots

<div align="center">

**Single-device view**

<img src="pic/单设备界面-EN.png" alt="Single-device view" />

**Multi-device view**

<img src="pic/多设备状态-EN.png" alt="Multi-device view" />

</div>

## Background

### Industry context

Remote control of real iOS devices is common in testing, ops, and demos, but it's harder than Android:

- **Heavy onboarding** — Appium/Xcode/tidevice chains are heavyweight; iOS 17+ also needs a tunnel (often admin).
- **Contention** — one device gets grabbed by many people at once with no exclusivity.
- **No permission boundary** — anyone can connect/control; no accounts, no audit.
- **Cross-platform fragmentation** — tunnel/usbmux/process management differ across Windows / macOS / Linux.

### Goals

1. **Zero client** — the browser is the console; reachable from any device on the LAN.
2. **Admin-free** — for iOS 17+, go-ios brings up an **userspace RSD tunnel** and launches WDA without an elevated tunneld.
3. **Governable** — accounts + roles + reservations turn real devices into schedulable, auditable shared resources.
4. **Cross-platform & lightweight** — talk to WDA directly (no Appium Server), one codebase on all three OSes.

## Pain Points Solved

### 1. High barrier to iOS remote control
**Problem:** Appium Server / Xcode / toolchains are heavy and version-sensitive.
**Solution:** Talk to **WebDriverAgent directly over HTTP** — no Appium Server process. Discovery / usbmux forwarding / WDA HTTP all go through pure-Python **pymobiledevice3**, which is Flask-friendly.

### 2. iOS 17+ tunnel needs admin
**Problem:** The iOS-17+ RSD tunnel usually needs admin on Windows.
**Solution:** The bundled **go-ios** binary owns only the one thing pymobiledevice3 can't do admin-free — an **userspace RSD tunnel + `ios runwda`** to launch WDA (default `IOS_USE_GOIOS=1`). It's complementary; if absent the code falls back to the pymobiledevice3 xcuitest launcher.

### 3. Multiple people fighting over one device
**Problem:** Real devices are scarce; concurrent connections interrupt each other.
**Solution:** A **reservation model** — claim a device for a window; only the owner can control it; self-release, auto-reclaim on expiry, admin force-release.

### 4. No permissions or audit
**Problem:** No accounts; anyone can connect, nothing is controllable or traceable.
**Solution:** A three-tier role system (super admin / admin / user), server-side sessions, a unified login gate, and an admin user-management panel.

### 5. Cross-platform differences
**Problem:** Tunnel/usbmux/port/process management differ across the three OSes.
**Solution:** The `start_dev.py` launcher branches per OS (port cleanup, process groups, venv paths); the go-ios binary is bundled per platform (extracted on first use on macOS/Linux).

## How It Works

### Core architecture

```
Browser (Vue3 SPA)
   │  HTTP /api/*      Socket.IO (devices/stream/control/logs)   WebRTC (optional: video + control DataChannel)
   ▼                         ▼                                       ▼
Flask + Flask-SocketIO (async_mode="threading")
   │  api/  →  services/  →  ios/ios_adapter.py
   ▼
IOSAdapter
 ├─ DeviceManager   pymobiledevice3: discovery / lockdown info             ┐ Flask-native
 ├─ PortForward     pymobiledevice3 usbmux: local → WDA 8100/9100          │ main path
 ├─ WDAController   WebDriverAgent HTTP: tap/swipe/text/screenshot/apps     ┘ (no tunnel)
 ├─ GoIOS + Tunnel  go-ios: userspace RSD tunnel (no admin) + `runwda`     ← iOS 17+ bring-up
 ├─ ScreenTransport pymobiledevice3: native HEVC on iOS 27+ (its own RSD tunnel)
 ├─ ScreenProvider  wda_mjpeg / wda_screenshot
 └─ StreamBridge    MJPEG frames → Socket.IO room=udid
                    HEVC → stream:hevc-config / stream:hevc
                    WebRTCBridge → aiortc (JpegVideoTrack, MJPEG path only)
   ▼
SQLite (accounts / sessions / reservations)
```

### Engine split (deliberate)

- **pymobiledevice3 (pure Python, primary engine):** device discovery, usbmux forwarding, DDI mounting, app/file management (`InstallationProxy` / `AFC` / `HouseArrest`), and the **iOS 27+ shared CoreDevice RSD session** (native HEVC video, 48 kHz audio, CoreDevice HID touch/drag/keys/clipboard/screenshot).
- **go-ios (optional, complement):** admin-free userspace tunnel + `runwda` bring-up for **iOS < 27** (or when `IOS_ENABLE_AUTOMATION=1`), plus live device syslog. (go-ios ≠ tidevice; tidevice is not used.)
- **Shared CoreDevice tunnel on iOS 27+:** video, audio, HID control, clipboard, and screenshots all share one per-device Userspace RSD session without requiring WDA.

### Picture pipeline

On a single device running iOS 27 or later, the UI requests `auto` and the backend uses pymobiledevice3's CoreDevice screen stream:

```
iPhone
  ↓  pymobiledevice3 Userspace RSD tunnel (separate from the go-ios WDA tunnel)
  ↓  com.apple.coredevice.feature.startmediastream
  ↓  device-pushed HEVC RTP
  ↓  Socket.IO: stream:hevc-config (codec + hvcC), then stream:hevc access units
  ↓  browser WebCodecs decode onto a canvas
```

On iOS 27+ in default zero-WDA CoreDevice mode, taps, continuous 60 Hz dragging (`control:touch`), keys, clipboard, and 48 kHz audio all run over the same shared CoreDevice RSD session. Multi-device grid tiles use lightweight read-only screenshot previews in CoreDevice mode (click a tile to enter single-device HEVC + HID control) and MJPEG/WebRTC in WDA mode. If HEVC drops mid-stream, CoreDevice auto-recovers back to HEVC (falling back to screenshots if HEVC cannot reopen), while WDA mode falls back to MJPEG then screenshots. While HEVC is up, this is an exclusive remote-control media session, so the camera and microphone are held by the system.

Below iOS 27, and whenever the native stream is off, the picture is **WDA MJPEG** plus **screenshot polling**. Optional **WebRTC** (`IOS_ENABLE_WEBRTC=1`): `JpegVideoTrack` decodes MJPEG bytes and re-encodes them on the host with aiortc (H264 first, VP8 fallback); a browser `control` DataChannel reuses the same PeerConnection for input. `IOS_WEBRTC_MAX_BITRATE` (default 6 Mbps) is **host-side libx264**, so CPU scales with resolution × device count, and the multi-device grid auto-downscales tiles.

> History: QuickTime-over-USB hardware H.264 (QVH) was evaluated and **fully removed** — macOS libusb's whole-device claim broke usbmux/WDA control and there was no Windows build. Stability first.

#### Why the documented iOS 17+ path does not start HEVC on 18.6

pymobiledevice3 documents `display serve-web` and `start-video-stream` under the iOS 17+ CoreDevice/RSD stack. That describes **when the tunnel and the service exist**. After a developer disk image is mounted, iOS 18.6.2 already has `com.apple.coredevice.displayservice`, and the client library does not check the OS version.

Calling `startmediastream` is refused by the phone, in these words:

```text
Remote control requires iOS 27.0 or later on this device. (code 9021)
```

That string is a CoreDevice error from the device (code **9021**). It is not hard-coded in this repo or in pymobiledevice3. Retested on 2026-09-23: **iPhone16,2 / iOS 18.6.2 (22G100)** still returns 9021, while **iPhone17,5 / iOS 27.0** on the same USB cable produces a keyframe and hvcC. The product floor follows the device: **iOS 27.0+** (`ios/screen_transport/policy.py`). iOS 18.6.5 is also below 27.0 and gets the same refusal; the single-device view stays on WDA MJPEG.

### Reservation model

- `device_id` is the reservation table's primary key — a UNIQUE constraint resolves concurrent claims (the loser gets an IntegrityError, not a half-success).
- Unified release paths: self-cancel / admin force / expiry sweep thread.
- Control endpoints verify ownership; non-owners are read-only.

## Project Layout

```
WebAppFlaskauto-iOS/
├── app.py                      # Flask + Socket.IO entry; blueprints, login gate, SPA hosting
├── start_dev.py                # Cross-platform launcher (backend 5001 + Vite 5173)
├── api/                        # HTTP / Socket.IO routes (thin adapter layer)
│   ├── auth_api.py             #   login/register/session/user mgmt + lockout
│   ├── reservations_api.py     #   device reservations REST
│   ├── devices_api.py          #   list / connect / disconnect / WDA status
│   ├── control_api.py          #   tap/swipe/input/screenshot/launch/terminate/alert/clipboard
│   ├── streams_api.py          #   stream start/stop/quality/scaling
│   ├── files_api.py            #   file tree / pull / push / inline preview
│   ├── apps_api.py             #   list / install / uninstall apps
│   ├── automation_api.py       #   WDA selector find/tap/type, foreground app, page source
│   └── ...                     #   device info / accessibility / syslog (SSE)
├── services/                   # business logic
│   ├── app_db.py               #   SQLite, schema, seed accounts
│   ├── auth_service.py         #   password hashing, session tokens, roles
│   ├── request_validators.py   #   ★reusable: username/email/password rules (single source)
│   ├── rate_limit.py           #   ★reusable: login-failure limiter (anti brute-force)
│   ├── reservation_service.py  #   reservations: claim/release/sweep/assert_owner
│   ├── device_info.py          #   lockdown info aggregation (single in-process connection)
│   ├── ios_file_service.py     #   pure pymobiledevice3 AFC / HouseArrest file transfer
│   ├── ios_app_service.py      #   pure pymobiledevice3 InstallationProxy app management
│   ├── stream_bridge.py        #   MJPEG / screenshot frames → Socket.IO
│   ├── encoded_stream.py       #   HEVC access units + 48 kHz audio → Socket.IO
│   ├── webrtc_bridge.py        #   aiortc pipeline (WDA MJPEG path only)
│   └── ...
├── ios/                        # iOS platform adapter
│   ├── ios_adapter.py          #   unified facade (discover/dual-engine connect/control/stream)
│   ├── core_device_session.py  #   iOS 27+ shared CoreDevice RSD session
│   ├── core_device_controller.py # zero-WDA HID touch/drag/keys/clipboard/stealth-dim
│   ├── wifi_pairing.py         #   one-click USB Wi-Fi enablement + wireless discovery
│   ├── go_ios.py               #   go-ios wrapper (iOS < 27 tunnel/runwda/accessibility/syslog)
│   ├── tunnel_manager.py       #   userspace RSD tunnel lifecycle
│   ├── port_forward.py         #   usbmux port forwarding
│   ├── screen_provider/        #   wda_mjpeg / wda_screenshot
│   └── screen_transport/       #   HEVC + AAC-ELD audio: hevc_rsd.py + policy.py (floor: iOS 27)
├── frontend/                   # Vue 3 + Vite + Naive UI (dist/ hosted by Flask)
│   └── src/{views,theme,components,composables,locales}/   # en / zh-CN / zh-TW
├── utils/{app_errors.py,tls_cert.py}   # unified error codes & self-signed LAN HTTPS cert helper
├── certs/                      # generic self-signed dev cert (server.crt/key; local.* gitignored)
├── docs/                       # architecture & dependency audit docs (e.g. go-ios-version-audit.md)
├── scripts/{init_db.py,run_checks.py}
├── resources/{executable/<os>,utils,wintun/<arch>}/   # go-ios binary, extract source, wintun.dll
├── tests/                      # pytest white-box tests
└── data/                       # SQLite (app.db)
```

## Features

### Mirroring & control
- Live screen: **native HEVC + 48 kHz audio on a single iOS 27+ device** (browser WebCodecs + WebAudio, zero-WDA); CoreDevice grid uses lightweight read-only screenshot previews; older iOS uses WDA **MJPEG** / **screenshot** / optional **WebRTC** (H264/VP8, tunable bitrate)
- Single-device stage / multi-device live grid (CoreDevice tiles use screenshot previews; WDA tiles stay on JPEG/WebRTC and auto-downscale)
- Tap, 60 Hz continuous drag (CoreDevice `control:touch`), swipe, text input, two-way clipboard, Home/Lock/Unlock/Volume/Stealth-Dim, directional D-pad (routes via CoreDevice HID or WDA swipe), screenshot
- **Accessibility quick toggles**: AssistiveTouch / VoiceOver / Zoom (via go-ios)

### Device ops
- **File browser**: expand/collapse tree, tap a file to download, **in-app preview** (image/audio/video/PDF/text in a modal), upload to device (target dir linked to the browsed path)
- **App management**: list installed apps, launch/terminate, install `.ipa`, uninstall
- **UI automation**: locate by accessibility id / predicate / xpath / class / name, find/tap/type, foreground app, **formatted page source (XML)**
- Live **syslog** (SSE; regex/process/level filters; manual start/stop to avoid idle long connections)
- Device-info card: lockdown values (model, OS, CPU, serial, UDID, IMEI×2, MACs, activation, region/time zone), battery/storage rings

### Accounts & reservations
- Three roles: super admin / admin / user; self-registration for users
- Reservations: claim for a window, self-release, auto-reclaim on expiry, admin force-release
- Admin panel: create / change email / reset password / change role / enable-disable / delete

### Experience
- Light / dark theme (with a device-card glow); English + Simplified/Traditional Chinese
- **In-app dialogs only** (no native `confirm()`/`alert()`): confirmations via `ConfirmDialog`, notices via `Toasts`
- A detail-view **DeviceStrip** to switch devices without going back; persisted view mode

## Tech Stack

**Backend:** Python 3.10+ · Flask 3.x + Flask-SocketIO (`async_mode="threading"`, keeps real OS sockets for aiortc) · pymobiledevice3 (pure Python) + bundled go-ios · aiortc + av + opencv/Pillow · WebDriverAgent (direct HTTP) · SQLite.

**Frontend:** Vue 3 + Vite + Naive UI + Lucide Icons SPA · socket.io-client · components + composables · 3-language i18n & light/dark themes.

## Quick Start

### Requirements & Windows Runtime Dependencies

| Platform / Item | Requirement | Notes |
|---|---|---|
| **Python** | 3.10+ (3.12 recommended) | Backend runtime (`pymobiledevice3`, `Flask`, `aiortc`, `PyAV`, etc. via `pip install -r requirements.txt`) |
| **Node.js** | 18+ | Required only to build/develop the frontend SPA |
| **Browser** | Chrome / Edge 110+ | WebCodecs + WebAudio required for iOS 27+ HEVC + 48 kHz audio; LAN IP requires HTTPS (see below) |
| **Windows Required: Apple Driver** | **Apple Devices** (Microsoft Store) or **iTunes** | Provides `Apple Mobile Device Service` (`usbmux`); **without it Windows cannot detect USB iPhones** |
| **Windows Optional: `wintun.dll`** | Only for **iOS 17–26 (go-ios WDA tunnel)** | See [Windows wintun.dll setup](#windows-wintundll-setup); **iOS 27+ zero-WDA CoreDevice uses pure userspace TCP and needs neither `wintun.dll` nor admin** |
| **Internet (first connect)** | Public access (first time only) | Auto-fetches and caches the Developer Disk Image (DDI) under `~/.pymobiledevice3/` |
| **Wi-Fi Wireless (optional)** | Same L2 subnet + mDNS allowed | Zero-Bonjour; phone and PC must be on the **same L2 subnet** without AP/multicast isolation (UDP 5353 does not cross VLAN routers) |

### Install

```bash
# 1) Backend deps (virtualenv recommended)
python -m venv .venv
# Windows:    .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 2) Frontend deps + build
cd frontend && npm install && npm run build && cd ..

# 3) Initialize the database (first run)
python scripts/init_db.py init
```

### Device prep (one-time)

1. **Trust** — connect over USB, unlock, tap "Trust This Computer".
2. **Developer Mode** (iOS 16+): Settings → Privacy & Security → Developer Mode → On (reboot; auto-revealed on first connect).
3. **iOS 27+ users are ready now** — default zero-WDA CoreDevice requires no Xcode signing or WDA runner.
4. **Only for iOS < 27 (or when enabling `IOS_ENABLE_AUTOMATION=1`)**:
   - Install **WebDriverAgent** via Xcode or a prebuilt signed `.ipa` (see [Building & Compiling WebDriverAgent for iOS Automation](wdadoc/Building-WebDriverAgent-for-iOS-Automation.en.md));
   - Set `IOS_WDA_BUNDLE_ID` in `.env` to your installed runner (e.g. `com.facebook.WebDriverAgentRunner.xxx.xctrunner`).

> **Automatic WDA bring-up (iOS < 27 default):** with `IOS_USE_GOIOS=1`, `connect` starts an admin-free userspace tunnel and `ios runwda` to launch WDA, forwarding device ports 8100/9100 — no manual `xcodebuild`/`tunneld`.
> **Manual:** set `IOS_USE_GOIOS=0` to run WDA yourself; the backend just forwards to WDA on 8100/9100.

### Run

```bash
# A: one-click launcher (backend 5001 + Vite 5173, opens browser)
python start_dev.py
#   python start_dev.py stop                 # free ports only
#   python start_dev.py start --local-only    # bind 127.0.0.1 only
#   python start_dev.py start --no-browser

# B: backend only (serves the built SPA)
python app.py        # http://127.0.0.1:5001

# C: frontend dev server only (proxies /api + /socket.io to :5001)
cd frontend && npm run dev   # http://127.0.0.1:5173
```

Open `http://localhost:5173` (dev) or `http://localhost:5001` (backend only) and log in.

### Seed accounts

| Role        | Username     | Password        | Notes                                 |
|-------------|--------------|-----------------|---------------------------------------|
| Super admin | `superadmin` | `superadmin123` | Cannot be deleted/disabled            |
| Admin       | `admin`      | `admin123`      | Manages users, force-releases devices |
| User        | —            | —               | Self-register on the login page       |

> **Password policy** (shared front/back: `services/request_validators.py` ↔ `frontend/src/composables/useValidators.js`): username **3–32 chars, starts with a letter/digit** (letters/digits/`.` `_` `-` only); password **8–128 chars with both letters and digits**.
> ⚠️ **Change the seed passwords before real use**, and pin `SECRET_KEY` (otherwise a backend restart invalidates all sessions).

## Windows wintun.dll setup

Only for **Windows + iOS 17–26 (go-ios WDA tunnel)**; **iOS 27+ zero-WDA CoreDevice mode does not need `wintun.dll`**. go-ios looks for it next to its binary or in `C:\Windows\System32`.

1. Pick a CPU-arch folder under `resources/wintun/`: `amd64` (64-bit Intel/AMD, most PCs) / `arm64` / `x86`.
2. Ensure it's a real DLL (~400 KB), not a placeholder; if unsure grab the official `bin\<arch>\wintun.dll` from <https://www.wintun.net/>.
3. Put it where go-ios can load it (either):
   - copy next to the binary: `resources\executable\win\wintun.dll`, or
   - copy to `C:\Windows\System32\wintun.dll` (system-wide; one-time admin).

```powershell
copy resources\wintun\amd64\wintun.dll resources\executable\win\wintun.dll
```

Connecting an iOS 17+ device should now bring the tunnel up without `IOS17_TUNNEL_FAILED` / wintun load errors.

## Configuration

Via environment variables (or `.env`). Common ones:

| Variable                 | Default            | Description                                                                    |
|--------------------------|--------------------|--------------------------------------------------------------------------------|
| `SECRET_KEY`             | random             | Session cookie signing key; **pin in production**, else restart drops sessions |
| `HOST` / `PORT`          | `0.0.0.0` / `5001` | Backend bind address / port                                                    |
| `OPEN_BROWSER`           | `1`                | Auto-open the browser (`0` to disable)                                         |
| `IOS_CONTROL_MODE`       | `auto`             | Engine mode: `auto` (zero-WDA on iOS 27+, WDA below) / `coredevice` / `wda`    |
| `IOS_ENABLE_AUTOMATION`  | `0`                | Enable WDA UI automation panel (forces WDA for XML tree inspection)            |
| `IOS_ENABLE_AUDIO`       | `1`                | Enable 48 kHz audio stream in iOS 27+ CoreDevice mode                          |
| `IOS_UNLOCK_PASSCODE`    | empty              | Optional 6-digit passcode for CoreDevice quick wake-and-unlock                 |
| `HTTPS_ENABLED`          | `0`                | Set `1` to enable private HTTPS (required for LAN WebCodecs HEVC & clipboard)  |
| `HTTPS_CERT_FILE` / `HTTPS_KEY_FILE` | `certs/server.*` | Custom cert/key paths (host-specific `certs/local.*` is gitignored)       |
| `TRUST_PROXY_HEADERS`    | `0`                | Set `1` only behind a trusted reverse proxy to prevent rate-limit IP spoofing  |
| `IOS_USE_GOIOS`          | `1`                | Use go-ios for the admin-free tunnel + WDA (`0` = manual)                      |
| `IOS_WDA_BUNDLE_ID`      | —                  | The installed WDA runner bundle id                                             |
| `IOS_SCREEN_PROVIDER`    | `mjpeg`            | Default picture source. The single-device view requests `auto`: HEVC on iOS 27+, otherwise MJPEG |
| `IOS_ENABLE_WEBRTC`      | `1`                | Enable WebRTC video (`0` = MJPEG/screenshot only; HEVC does not use this path) |
| `IOS_WEBRTC_MAX_BITRATE` | `6000000`          | WebRTC bitrate ceiling (host-side libx264; affects CPU)                        |
| `IOS_MJPEG_FRAMERATE`    | `40`               | MJPEG frame rate                                                               |
| `IOS_MJPEG_QUALITY`      | `70`               | MJPEG JPEG quality                                                             |
| `IOS_MJPEG_SCALING`      | `100`              | MJPEG scale % (temporarily lowered in grid view)                               |

More `IOS_*` options live in `.env` and the `ios/` sources.

## Security Design

| Area                   | Implementation                                                                                                     |
|------------------------|--------------------------------------------------------------------------------------------------------------------|
| **SQL injection**      | Parameterized queries throughout; dynamic parts use only fixed column names                                        |
| **Password store**     | Werkzeug hash + per-user random salt; never plaintext                                                              |
| **Sessions**           | Opaque server-side tokens with 24 h sliding TTL; preserved across restarts; revoked on password change/logout/admin |
| **Login gate**         | `before_request` guards `/api/`, allowing only login/register/auth-check                                           |
| **Brute force**        | `rate_limit.py` counts failures per `ip+username`, locks for a window (`detail.seconds` returned for localized UI) |
| **Input validation**   | `request_validators.py` single source + frontend `useValidators` mirror                                            |
| **Anti-enumeration**   | Failed login always returns "incorrect username or password"                                                       |
| **Error localization** | Backend returns stable `code`; frontend localizes by code                                                          |
| **Ownership**          | Control endpoints verify reservation ownership; non-owners are read-only                                           |

## Usage

1. **Log in / register** — new users self-register on the login page (subject to the policy).
2. **Pick a device** — the list shows free/occupied + WDA status; claim it.
3. **Enter control** — "Open / Control" opens the single-device stage; the top **DeviceStrip** switches devices.
4. **Mirror & control** — stream auto-starts on connect; tap/type/D-pad/volume; the footer "More" opens the right control drawer (control/automation/apps/files/logs).
5. **Release** — self-release any time; auto-reclaim on expiry; admins can force-release.
6. **Admin** — the left "Admin" nav opens user management.

## API Reference

Unified envelope: success `{"success":true,"data":{},"message":"ok"}`; failure `{"success":false,"code":"...","message":"...","detail":{}}`.

### Auth & users (`/api/auth/*`)

| Method              | Path                        | Access | Notes                              |
|---------------------|-----------------------------|--------|------------------------------------|
| POST                | `/api/auth/register`        | public | register (role forced to `user`)   |
| POST                | `/api/auth/login`           | public | login (with lockout)               |
| POST                | `/api/auth/logout`          | auth   | logout                             |
| GET                 | `/api/auth/check-auth`      | public | session state                      |
| GET                 | `/api/auth/profile`         | auth   | current user                       |
| POST                | `/api/auth/change-password` | auth   | change password (revokes sessions) |
| GET/POST/PUT/DELETE | `/api/auth/users[/<id>]`    | admin  | user CRUD + enable/disable         |

### Reservations (`/api/reservations*`)

| Method | Path                            | Notes                         |
|--------|---------------------------------|-------------------------------|
| GET    | `/api/reservations`             | list + max duration           |
| POST   | `/api/reservations`             | claim (device_id, minutes)    |
| DELETE | `/api/reservations/<device_id>` | release (self or admin force) |

### Devices / control / stream / ops (auth required; control needs ownership)

| Method   | Path                                                          | Notes                               |
|----------|---------------------------------------------------------------|-------------------------------------|
| GET      | `/api/health`, `/api/devices?rescan=1`, `/api/devices/<udid>` | health / list / detail. `hevc_available` means the HEVC library imports on this host |
| GET      | `/api/devices/<udid>/info`                                    | lockdown device info                |
| POST     | `/api/devices/<udid>/connect` `/disconnect`                   | connect / disconnect (CoreDevice on iOS 27+, WDA below) |
| POST     | `/api/devices/<udid>/wifi/{prepare,disable}`                  | enable USB Wi-Fi pairing / disable Wi-Fi & revoke record |
| GET      | `/api/devices/wifi/discover`                                  | scan LAN mDNS for paired Wi-Fi devices              |
| POST     | `/api/devices/<udid>/tap` `/swipe` `/input` `/screenshot`     | input / screenshot                                  |
| POST     | `/api/devices/<udid>/stealth-dim` `/wake-unlock`              | CoreDevice stealth dim / wake-and-unlock            |
| POST     | `/api/devices/<udid>/launch` `/terminate`                     | launch / terminate app              |
| POST     | `/api/devices/<udid>/accessibility`                           | accessibility toggle                |
| GET/POST | `/api/devices/<udid>/stream/{start,stop,status,quality}`      | stream control                      |
| GET/POST | `/api/devices/<udid>/files/{tree,pull,push}`                  | file tree / download / upload       |
| GET/POST | `/api/devices/<udid>/apps[/install,/uninstall]`               | app management                      |
| POST     | `/api/devices/<udid>/automation/*`                            | WDA find/tap/type, page source      |
| GET      | `/api/devices/<udid>/syslog`                                  | live syslog (SSE)                   |

> File `pull` defaults to `attachment`; add `?inline=1` to stream with the right mimetype for in-browser preview.

### Socket.IO events
- **Stream/control:** `stream:start/stop/status`, `control:tap/swipe/input/touch` (control errors emit `control:error` without disrupting `stream:error`)
- **HEVC + Audio** (single device, iOS 27+ only): `stream:hevc-config` (codec + base64 hvcC), `stream:hevc` (access unit), `stream:audio` (48 kHz PCM), `stream:keyframe` (request a keyframe)
- **WebRTC signaling** (non-trickle): `webrtc:offer` (→ `webrtc:answer` / `webrtc:error`), `webrtc:stop`
- **Devices/broadcast:** `devices:list/refresh` (→ `devices:changed`, `device:connected/disconnected`, `wda:status`)

## Database Tool

```bash
python scripts/init_db.py init    # create tables + seed accounts (idempotent)
python scripts/init_db.py status  # show accounts / reservations / file size
python scripts/init_db.py clear   # wipe runtime data, keep super_admin / admin
python scripts/init_db.py reset   # drop & recreate (destructive)
python scripts/init_db.py backup  # timestamped backup of data/app.db
```

## Testing

```bash
python -m pytest tests/ -q       # full white-box suite (accounts/validation/limit/reservation/adapter)
python scripts/run_checks.py     # one-click: build SPA + unit + self-booting e2e + front/back contract
```

`run_checks.py` chains build → `pytest` → isolated-backend real-device e2e (smoke/multidevice/idle/webrtc) → the contract suite, printing a PASS/FAIL/SKIP summary; a suite whose port is taken is **skipped** (with a reason) rather than crashing.

## Deployment / Cross-platform

- **Dev:** `python start_dev.py` (Werkzeug dev server, dev only).
- **Production:** the bundled server is a dev server; use a real WSGI server, pin `SECRET_KEY`, change seed passwords, and limit exposure with `--local-only` or a reverse proxy.
- **All three OSes** run MJPEG/screenshot; `start_dev.py` branches per OS for ports/process-groups/venv paths; the go-ios binary is bundled per platform (auto-extracted on macOS/Linux; Windows needs `wintun.dll`). Linux is not yet fully validated on real hardware.

## Troubleshooting

- **No devices** → unlocked? trusted? does `python -m pymobiledevice3 usbmux list` show it?
- **WDA_NOT_RUNNING** → WDA installed and running on 8100? `IOS_WDA_BUNDLE_ID` correct?
- **IOS17_TUNNEL_FAILED** → iOS 17+ tunnel didn't start: on Windows check `wintun.dll`; or set `IOS_USE_GOIOS=0` and start the tunnel/WDA manually.
- **Black screen** → try the `screenshot` provider; MJPEG needs WDA's MJPEG server (9100).
- **No HEVC / clipboard on LAN IP (`http://<LAN-IP>:5001`)** → Chrome/Edge only expose WebCodecs (`VideoDecoder`) and Clipboard API in Secure Contexts (`localhost` or `https://`). To unlock 60 fps native HEVC over LAN:
  1. Set `HTTPS_ENABLED=1` in `.env` (the bundled `certs/server.crt` + `certs/server.key` is a generic dev certificate with SANs limited to `localhost`, `127.0.0.1`, and `::1` — **no personal LAN IPs** are embedded);
  2. To embed your deployment host's LAN IP (for OS root-store trust), run `python -m utils.tls_cert --force` locally (optionally with `HTTPS_CERT_HOSTS`; avoid committing a host-specific cert back to a public repo — pass `--no-lan` for generic certs);
  3. Restart and open **`https://<LAN-IP>:5001`** (or `https://<LAN-IP>:5173` in dev), accept the self-signed certificate once in the browser (or trust `certs/server.crt` in your OS cert store).
- **No HEVC on iOS 18 / code 9021** → the phone returns `Remote control requires iOS 27.0 or later on this device. (code 9021)`. The tunnel and the display service can be present and the device still refuses the stream. Anything below iOS 27.0 stays on MJPEG. See [Why the documented iOS 17+ path does not start HEVC on 18.6](#why-the-documented-ios-17-path-does-not-start-hevc-on-186).
- **Camera unavailable during HEVC** → `startmediastream` holds the remote-control media session, so the system keeps the camera locked; it is released when the view returns to MJPEG or screenshots.
- **Re-login after restart** → `SECRET_KEY` not pinned (random key changes each boot); pin it to fix.
- **Windows usbmux finds nothing** → install **Apple Devices** (Microsoft Store) or **iTunes** (provides the Apple Mobile Device Service).
- **Wi-Fi scan finds no paired devices** → make sure you clicked "Enable Wi-Fi" over USB first and that the PC and iPhone share the **same L2 subnet** without AP/multicast isolation (mDNS UDP 5353 does not cross VLAN routers; if wired Ethernet and Wi-Fi are on separate subnets, connect the PC's Wi-Fi adapter to the same SSID). Use "Disable Wi-Fi" in Device Info to revoke pairing anytime.

## Acknowledgments

Screen, tunnel, and control sit on these projects:

- [**pymobiledevice3**](https://github.com/doronz88/pymobiledevice3) — device discovery, usbmux, lockdown, DDI mounting, app/file management, and the iOS 27+ CoreDevice shared session (HEVC video, 48 kHz audio, HID touch/keys, screenshots, and pasteboard).
- [**go-ios**](https://github.com/danielpaulus/go-ios) — admin-free userspace RSD tunnel and `runwda` bring-up for iOS < 27, plus live device syslog.
- [**WebDriverAgent**](https://github.com/appium/WebDriverAgent) — on-device control and MJPEG server for iOS < 27 and opt-in UI automation.

---

> Architecturally aligned with the Android project **WebAppFlaskscrcpy** (matching layout/layers/accounts-reservations/frontend components) for a future unified Android + iOS platform.
