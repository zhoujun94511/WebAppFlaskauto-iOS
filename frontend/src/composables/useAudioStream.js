import { onUnmounted, ref } from "vue";
import { useSocket } from "./useSocket";

// Plays 48 kHz stereo s16le PCM chunks emitted by backend `stream:audio`
// (decoded from CoreDevice AAC-ELD via PyAV) using WebAudio AudioContext.
export function useAudioStream(udid, { enabled = true } = {}) {
  const { on } = useSocket();
  const muted = ref(true); // start muted until user clicks to satisfy browser autoplay policy
  const active = ref(false);
  let ctx = null;
  let nextTime = 0;

  function ensureContext() {
    if (!ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      ctx = new AC({ sampleRate: 48000 });
      nextTime = ctx.currentTime;
    }
    if (ctx.state === "suspended") {
      ctx.resume().catch(() => {});
    }
    return ctx;
  }

  function toU8(raw) {
    if (!raw) return null;
    if (raw instanceof Uint8Array) return raw;
    if (raw instanceof ArrayBuffer) return new Uint8Array(raw);
    if (ArrayBuffer.isView(raw)) return new Uint8Array(raw.buffer, raw.byteOffset, raw.byteLength);
    return null;
  }

  function playChunk(bytes, sampleRate = 48000, channels = 2) {
    if (muted.value || (typeof document !== "undefined" && document.hidden)) return;
    const ac = ensureContext();
    if (!ac || bytes.byteLength < 4) return;
    const totalSamples = Math.floor(bytes.byteLength / 2);
    const frameCount = Math.floor(totalSamples / channels);
    if (frameCount <= 0) return;

    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const audioBuf = ac.createBuffer(channels, frameCount, sampleRate);
    for (let ch = 0; ch < channels; ch += 1) {
      const chData = audioBuf.getChannelData(ch);
      for (let i = 0; i < frameCount; i += 1) {
        const sample = view.getInt16((i * channels + ch) * 2, true);
        chData[i] = sample / 32768;
      }
    }

    const now = ac.currentTime;
    if (nextTime < now || nextTime > now + 0.25) {
      nextTime = now + 0.04;
    }
    const src = ac.createBufferSource();
    src.buffer = audioBuf;
    src.connect(ac.destination);
    src.onended = () => {
      try { src.disconnect(); } catch { /* ignore */ }
    };
    src.start(nextTime);
    nextTime += audioBuf.duration;
  }

  function toggleMute() {
    muted.value = !muted.value;
    if (!muted.value) {
      ensureContext();
    }
  }

  function stop() {
    active.value = false;
    if (ctx) {
      ctx.close().catch(() => {});
      ctx = null;
    }
  }

  const off = enabled
    ? on("stream:audio", (d) => {
        if (!d || d.udid !== udid) return;
        active.value = true;
        const bytes = toU8(d.pcm);
        if (bytes) playChunk(bytes, d.sampleRate || 48000, d.channels || 2);
      })
    : () => {};

  onUnmounted(() => {
    off();
    stop();
  });

  return { muted, active, toggleMute, stop };
}
