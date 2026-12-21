<template>
  <div v-if="!compact" class="stage-rig">
    <article ref="cardEl" class="device-card" :class="{ live }" :style="{ '--card-aspect': aspect }">
      <header class="device-card-head">
        <span class="device-card-title">{{ deviceName }}</span>
        <span class="device-card-chip" :class="live ? 'on' : 'off'">
          <span class="dot" />{{ chipText }}
        </span>
      </header>

      <DeviceScreen
        :udid="udid"
        :frame="mode === 'jpeg' ? stream.frame.value : ''"
        :stream="mode === 'webrtc' ? rtc.stream.value : null"
        :hevc="mode === 'hevc'"
        :continuous-touch="mode === 'hevc' && device?.control_backend === 'coredevice'"
        :rtc-control="mode === 'webrtc' ? rtc.sendControl : null"
        :on-media="onMedia"
      />

      <p v-if="activeError" class="banner err" style="margin: 6px 0 0; border-radius: 8px">
        {{ activeError }}
      </p>

      <!-- MJPEG fallback (Socket.IO) provider/fps knobs — only when WebRTC is off -->
      <StreamPanel
        v-if="mode === 'jpeg'"
        :running="stream.running.value"
        :connected="connected"
        :active-provider="stream.provider.value"
        :live-fps="stream.fps.value"
        :error="stream.error.value"
        @start="(o) => stream.start(o.provider, o.fps)"
        @stop="stream.stop()"
      />
    </article>

    <!-- Sonic Cloud / BrowserStack Floating Vertical Hardware Action Rail -->
    <div class="hw-rail" role="toolbar" aria-label="device hardware controls">
      <NTooltip placement="right" trigger="hover">
        <template #trigger>
          <button class="hw-btn" @click="ctrl.pressButton('home')">
            <Home :size="16" />
          </button>
        </template>
        {{ t("control.home") }}
      </NTooltip>

      <NTooltip placement="right" trigger="hover">
        <template #trigger>
          <button class="hw-btn" @click="ctrl.pressButton('lock')">
            <Lock :size="16" />
          </button>
        </template>
        {{ t("control.lock") }}
      </NTooltip>

      <NTooltip placement="right" trigger="hover">
        <template #trigger>
          <button class="hw-btn" @click="ctrl.pressButton('unlock')">
            <LockOpen :size="16" />
          </button>
        </template>
        {{ t("control.unlock") }}
      </NTooltip>

      <NTooltip placement="right" trigger="hover">
        <template #trigger>
          <button class="hw-btn" :class="{ active: dpadOpen }" @click="dpadOpen = !dpadOpen">
            <Gamepad2 :size="16" />
          </button>
        </template>
        {{ t("quick.dpad") }}
      </NTooltip>

      <span class="hw-sep" />

      <NTooltip placement="right" trigger="hover">
        <template #trigger>
          <button class="hw-btn" @click="ctrl.pressButton('volumeup')">
            <Volume2 :size="16" />
          </button>
        </template>
        {{ t("control.volUp") }}
      </NTooltip>

      <NTooltip placement="right" trigger="hover">
        <template #trigger>
          <button class="hw-btn" @click="ctrl.pressButton('volumedown')">
            <Volume1 :size="16" />
          </button>
        </template>
        {{ t("control.volDown") }}
      </NTooltip>

      <NTooltip v-if="audio.active.value || device?.capabilities?.audio_supported" placement="right" trigger="hover">
        <template #trigger>
          <button class="hw-btn" :class="{ active: !audio.muted.value }" @click="audio.toggleMute()">
            <VolumeX v-if="audio.muted.value" :size="16" />
            <Headphones v-else :size="16" />
          </button>
        </template>
        {{ audio.muted.value ? t("control.audioUnmute") : t("control.audioMute") }}
      </NTooltip>

      <NTooltip v-if="device?.capabilities?.stealth_dim" placement="right" trigger="hover">
        <template #trigger>
          <button class="hw-btn" :class="{ active: dimmed }" @click="toggleStealthDim">
            <Moon :size="16" />
          </button>
        </template>
        {{ dimmed ? t("control.stealthDimOff") : t("control.stealthDimOn") }}
      </NTooltip>

      <span class="hw-sep" />

      <NTooltip placement="right" trigger="hover">
        <template #trigger>
          <button class="hw-btn" :class="{ active: moreOpen }" @click="emit('toggle-more')">
            <SlidersHorizontal :size="16" />
          </button>
        </template>
        {{ t("control.more") }}
      </NTooltip>
    </div>
  </div>

  <!-- compact (grid tile): bare screen only; CoreDevice grid tiles are read-only previews -->
  <DeviceScreen
    v-else
    :udid="udid"
    :frame="mode === 'jpeg' ? stream.frame.value : ''"
    :stream="mode === 'webrtc' ? rtc.stream.value : null"
    :hevc="false"
    :interactive="device?.control_backend !== 'coredevice'"
    :rtc-control="mode === 'webrtc' ? rtc.sendControl : null"
  />

  <!-- Floating D-pad — summoned from the footer navpad button. Teleported to
       <body> and anchored to the card's outer-right edge (Android-style relative
       positioning) so it never covers the screen. Center is a visual hub only. -->
  <Teleport to="body">
    <transition name="dpad-pop">
      <div v-if="dpadOpen" ref="dpadEl" class="dpad-pop" :style="dpadStyle" role="group" :aria-label="t('quick.dpad')">
        <button class="dpad-close" :title="t('detail.close')" :aria-label="t('detail.close')" @click="dpadOpen = false">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="6" y1="6" x2="18" y2="18" /><line x1="18" y1="6" x2="6" y2="18" /></svg>
        </button>
        <button class="dpad-key up" :title="t('quick.up')" @click="dir('up')">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 11 12 5 18 11" /><line x1="12" y1="19" x2="12" y2="5" /></svg>
        </button>
        <button class="dpad-key left" :title="t('quick.left')" @click="dir('left')">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="11 6 5 12 11 18" /><line x1="19" y1="12" x2="5" y2="12" /></svg>
        </button>
        <span class="dpad-hub" aria-hidden="true" />
        <button class="dpad-key right" :title="t('quick.right')" @click="dir('right')">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="13 6 19 12 13 18" /><line x1="5" y1="12" x2="19" y2="12" /></svg>
        </button>
        <button class="dpad-key down" :title="t('quick.down')" @click="dir('down')">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 13 12 19 18 13" /><line x1="12" y1="5" x2="12" y2="19" /></svg>
        </button>
      </div>
    </transition>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import { NTooltip } from "naive-ui";
import {
  Gamepad2,
  Headphones,
  Home,
  Lock,
  LockOpen,
  Moon,
  SlidersHorizontal,
  Volume1,
  Volume2,
  VolumeX,
} from "lucide-vue-next";
import DeviceScreen from "./DeviceScreen.vue";
import StreamPanel from "./StreamPanel.vue";
import { useStream } from "../composables/useStream";
import { useWebRTC } from "../composables/useWebRTC";
import { useHevcStream, browserSupportsHevc, iosSupportsHevc } from "../composables/useHevcStream";
import { useAudioStream } from "../composables/useAudioStream";
import { useDevices } from "../composables/useDevices";
import { useControl } from "../composables/useControl";
import { useSocket } from "../composables/useSocket";
import { controlApi } from "../api/control";
import { useToast } from "../composables/useToast";
import { useUiI18n } from "../composables/useUiI18n";

const { t } = useUiI18n();
const { push: toast } = useToast();
const { on: onSocket } = useSocket();
let lastCtlErrAt = 0;
const offCtlErr = onSocket("control:error", (d) => {
  if (!d || (d.udid && d.udid !== props.udid)) return;
  const now = performance.now();
  if (now - lastCtlErrAt < 2000) return;
  lastCtlErrAt = now;
  toast(d.message || t("control.touchFailed"), "err");
});

const props = defineProps({
  udid: { type: String, required: true },
  connected: { type: Boolean, default: false },
  compact: { type: Boolean, default: false }, // grid tile: screen only, no chrome
  moreOpen: { type: Boolean, default: false }, // highlight footer "更多" when drawer is open
});
const emit = defineEmits(["toggle-more"]);

const { devices, webrtcEnabled, hevcAvailable } = useDevices();

const stream = useStream(props.udid);
const rtc = useWebRTC(props.udid);
const hevc = useHevcStream(props.udid);
const audio = useAudioStream(props.udid, { enabled: !props.compact });
const ctrl = useControl(props.udid);
const dimmed = ref(false);

watch(
  () => props.connected,
  (isConn) => {
    if (!isConn) {
      dimmed.value = false;
      audio.stop();
    }
  },
);

async function toggleStealthDim() {
  try {
    const res = await controlApi.stealthDim(props.udid);
    dimmed.value = !!res?.dimmed;
  } catch (e) {
    toast(e?.message || t("control.stealthDimFailed"), "err");
  }
}
// "" until health + connect decide. Grid never uses HEVC.
const mode = ref("");

function onMedia(el) {
  hevc.bind(el);
}

function useJpeg() {
  mode.value = "jpeg";
  if (!stream.running.value) stream.start("mjpeg");
}

function useWebRtc() {
  mode.value = "webrtc";
  rtc.start();
}

function leaveHevc(serverProvider) {
  hevc.error.value = "";
  // CoreDevice mode has no WDA MJPEG server — never switch to WebRTC here
  // (which would kill any recovering HEVC stream). Use screenshot fallback.
  if (device.value?.control_backend === "coredevice") {
    mode.value = "jpeg";
    if (serverProvider !== "screenshot" && !stream.running.value) {
      stream.start("screenshot");
    }
    return;
  }
  // WDA mode: server moved to MJPEG/screenshot; switch to WebRTC when enabled.
  if (webrtcEnabled.value) {
    stream.stop();
    useWebRtc();
    return;
  }
  if (serverProvider === "mjpeg" || serverProvider === "screenshot") {
    mode.value = "jpeg";
    return;
  }
  useJpeg();
}
hevc.setFallback(leaveHevc);

const device = computed(() => devices.value.find((d) => d.udid === props.udid));
// Prefer the marketing name ("iPhone 15 Pro Max") over the lockdown DeviceName
// (typically just "iPhone" if the user never renamed the device). Backend stamps
// `marketing` onto every device in /api/devices via IOSDevice.to_dict().
const deviceName = computed(() => device.value?.marketing || device.value?.name || props.udid.slice(0, 14));
// Card hugs the device aspect ratio (w/h); fall back to a modern-phone portrait.
const aspect = computed(() => {
  const w = device.value?.screen_width, h = device.value?.screen_height;
  return w && h ? +(w / h).toFixed(4) : 0.49;
});
// Floating D-pad (footer-summoned). iOS has no hardware arrows, so directions
// are WDA swipes from screen-center on a normalized 1000×1000 box (the backend
// maps proportionally to device pixels). There is no center action — the hub is
// a visual anchor only (mirrors Android's `dpad-hub`).
const dpadOpen = ref(false);
const dpadEl = ref(null);
const cardEl = ref(null);
const dpadStyle = ref({});
const B = 1000, C = 500, NEAR = 320, FAR = 680;
function dir(d) {
  const m = {
    up: [C, FAR, C, NEAR],
    down: [C, NEAR, C, FAR],
    left: [FAR, C, NEAR, C],
    right: [NEAR, C, FAR, C],
  }[d];
  if (m) ctrl.swipe(m[0], m[1], m[2], m[3], B, B, 0.18);
}

// Anchor the D-pad to the card's OUTER-right edge (fall back to outer-left, then
// to floating over the lower-right corner on viewports too narrow for either),
// vertically aligned to the lower third of the card so it sits within thumb
// reach. Re-runs on resize/scroll + a ResizeObserver on the stage so it tracks
// the card when the control drawer pushes the layout. Mirrors Android's JS
// relative-positioning (CSS Anchor Positioning isn't in Safari/FF yet).
const GAP = 12, PAD_W = 132, MARGIN = 8;
function positionDpad() {
  const card = cardEl.value;
  if (!dpadOpen.value || !card) return;
  const r = card.getBoundingClientRect();
  const pad = dpadEl.value?.getBoundingClientRect();
  const w = pad?.width || PAD_W;
  const h = pad?.height || PAD_W;
  const vw = window.innerWidth, vh = window.innerHeight;

  let left;
  if (r.right + GAP + w <= vw - MARGIN) left = r.right + GAP;        // right of card
  else if (r.left - GAP - w >= MARGIN) left = r.left - GAP - w;       // left of card
  else left = Math.min(r.right - w - GAP, vw - w - MARGIN);           // overlay lower-right

  // Sit in the card's lower third (thumb reach), clamped to the viewport.
  let top = r.top + r.height * 0.62 - h / 2;
  top = Math.max(MARGIN, Math.min(top, vh - h - MARGIN));
  left = Math.max(MARGIN, Math.min(left, vw - w - MARGIN));
  dpadStyle.value = { top: `${Math.round(top)}px`, left: `${Math.round(left)}px` };
}

let _raf = 0;
function scheduleReposition() {
  if (_raf) return;
  _raf = requestAnimationFrame(() => { _raf = 0; positionDpad(); });
}
let _ro = null;
function bindRepositionListeners() {
  window.addEventListener("resize", scheduleReposition);
  window.addEventListener("scroll", scheduleReposition, true);
  if (cardEl.value && "ResizeObserver" in window) {
    _ro = new ResizeObserver(scheduleReposition);
    // Observe the stage cell (parent) so a drawer-induced layout shift retracks.
    _ro.observe(cardEl.value);
    if (cardEl.value.parentElement) _ro.observe(cardEl.value.parentElement);
  }
}
function unbindRepositionListeners() {
  window.removeEventListener("resize", scheduleReposition);
  window.removeEventListener("scroll", scheduleReposition, true);
  _ro?.disconnect();
  _ro = null;
}
watch(dpadOpen, async (open) => {
  if (open) {
    await nextTick();
    positionDpad();
    positionDpad(); // 2nd pass now that the element has a measured size
    bindRepositionListeners();
  } else {
    unbindRepositionListeners();
  }
});

const live = computed(() => {
  if (mode.value === "hevc") return hevc.running.value;
  if (mode.value === "webrtc") return rtc.running.value;
  return stream.running.value;
});
const activeError = computed(() => {
  if (mode.value === "hevc") return hevc.error.value;
  if (mode.value === "webrtc") return rtc.error.value;
  if (mode.value === "jpeg") return stream.error.value;
  return hevc.error.value || rtc.error.value || stream.error.value;
});
const chipText = computed(() => {
  if (mode.value === "hevc") {
    return hevc.running.value ? t("stream.live") + " · HEVC" : t("stream.connecting");
  }
  if (mode.value === "webrtc") {
    return rtc.running.value ? t("stream.live") + " · WebRTC" : t("stream.connecting");
  }
  return stream.running.value ? t("stream.live") : t("stream.connecting");
});

async function pickTransport() {
  if (!props.connected || mode.value) return;
  // CoreDevice grid tiles use lightweight screenshot polling directly (avoids
  // pointless WebRTC libx264 re-encoding of screenshots; click tile to open HEVC).
  if (props.compact && device.value?.control_backend === "coredevice") {
    mode.value = "jpeg";
    if (!stream.running.value) stream.start("screenshot");
    return;
  }
  // Single-device stage only. The grid stays on MJPEG/WebRTC for WDA devices.
  const version = device.value?.ios_version || "";
  if (!props.compact && hevcAvailable.value === true && iosSupportsHevc(version)) {
    const ok = await browserSupportsHevc();
    if (!props.connected || mode.value) return;
    if (ok) {
      mode.value = "hevc";
      hevc.start();
      return;
    }
    // Browser cannot decode HEVC (most commonly non-HTTPS LAN IP where Chrome
    // disables WebCodecs). For CoreDevice, use crisp screenshot frames instead
    // of blurry WebRTC libx264 re-encoding of screenshots.
    if (device.value?.control_backend === "coredevice") {
      mode.value = "jpeg";
      if (!stream.running.value) stream.start("screenshot");
      if (!window.isSecureContext) {
        toast(t("stream.lanHttpFallback"), "err");
      }
      return;
    }
  }
  if (!props.compact && hevcAvailable.value === null) return;
  if (device.value?.control_backend === "coredevice") {
    mode.value = "jpeg";
    if (!stream.running.value) stream.start("screenshot");
    return;
  }
  if (webrtcEnabled.value) useWebRtc();
  else useJpeg();
}

watch(
  () => props.connected,
  (isConnected) => {
    if (!isConnected) {
      mode.value = "";
      return;
    }
    pickTransport();
  },
  { immediate: true },
);
watch([hevcAvailable, webrtcEnabled], () => {
  if (props.connected) pickTransport();
});

onUnmounted(() => {
  offCtlErr();
  hevc.stop();
  hevc.dispose();
  stream.stop();
  stream.dispose();
  rtc.stop();
  rtc.dispose();
  unbindRepositionListeners();
});
</script>

<style scoped>
.stage-rig {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  max-width: 100%;
  max-height: 100%;
}
.hw-rail {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 8px 6px;
  border-radius: 14px;
  background: var(--panel-solid);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-sm);
}
.hw-btn {
  width: 34px;
  height: 34px;
  min-height: 34px;
  padding: 0;
  border-radius: 9px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: background .14s, color .14s, border-color .14s;
}
.hw-btn:hover {
  background: var(--surface-2);
  color: var(--text-strong);
  border-color: var(--border);
}
.hw-btn.active {
  background: var(--primary);
  color: #ffffff;
  border-color: transparent;
}
.hw-sep {
  width: 18px;
  height: 1px;
  background: var(--border);
  margin: 2px 0;
}
/* Floating D-pad — fixed-positioned (coords set in JS), anchored beside the card
   so it never covers the screen. No center action: the hub is a visual anchor. */
.dpad-pop {
  position: fixed; z-index: 38;
  display: grid; grid-template-columns: repeat(3, 1fr); grid-template-rows: repeat(3, 1fr);
  gap: 6px; width: 132px; aspect-ratio: 1; padding: 8px;
  background: var(--panel-solid); border: 1px solid var(--border-strong);
  border-radius: 16px; box-shadow: var(--shadow); backdrop-filter: blur(10px);
}
.dpad-key { min-height: 0; height: 100%; padding: 0; display: flex; align-items: center; justify-content: center; }
.dpad-key svg { width: 18px; height: 18px; }
.dpad-close {
  grid-area: 1 / 3; align-self: start; justify-self: end;
  min-height: 0; width: 22px; height: 22px; padding: 0; border-radius: 7px;
  display: flex; align-items: center; justify-content: center; color: var(--muted);
}
.dpad-close svg { width: 13px; height: 13px; }
.dpad-close:hover { color: var(--text-strong); }
.dpad-key.up { grid-area: 1 / 2; }
.dpad-key.left { grid-area: 2 / 1; }
.dpad-key.right { grid-area: 2 / 3; }
.dpad-key.down { grid-area: 3 / 2; }
.dpad-hub { grid-area: 2 / 2; align-self: center; justify-self: center; width: 12px; height: 12px; border-radius: 50%; background: var(--border-strong); }
.dpad-pop-enter-active, .dpad-pop-leave-active { transition: opacity 0.16s ease, transform 0.16s ease; }
.dpad-pop-enter-from, .dpad-pop-leave-to { opacity: 0; transform: scale(0.92); }
</style>
