<template>
  <!-- Horizontal device switcher shown inside the single-device stage, so you
       can hop between devices without going back to the list (mirrors Android's
       DeviceStrip). Streams stay lazy — switching just re-opens the stage. -->
  <div class="dstrip" role="tablist" :aria-label="t('detail.switchDevice')">
    <button
      v-for="d in devices"
      :key="d.udid"
      class="dstrip-item"
      :class="{ active: d.udid === current }"
      role="tab"
      :aria-selected="d.udid === current"
      :title="d.marketing || d.name || d.udid"
      @click="d.udid !== current && $emit('select', d.udid)"
    >
      <span class="dot" :class="dotClass(d)" />
      <span class="dlabel">{{ d.marketing || d.name || short(d.udid) }}</span>
    </button>
  </div>
</template>

<script setup>
import { useUiI18n } from "../composables/useUiI18n";

defineProps({
  devices: { type: Array, default: () => [] },
  current: { type: String, default: "" },
});
defineEmits(["select"]);
const { t } = useUiI18n();

const short = (u) => (u ? u.slice(0, 8) : "");
// green = connected/streaming, amber = online but not connected, gray = offline.
function dotClass(d) {
  if (d.streaming || d.connected) return "on";
  if (d.online === false || d.connected === false) return "off";
  return "idle";
}
</script>

<style scoped>
.dstrip {
  display: flex; gap: 6px; overflow-x: auto; padding: 0;
  scrollbar-width: none;
}
.dstrip::-webkit-scrollbar { display: none; }
.dstrip-item {
  flex: 0 0 auto; display: inline-flex; align-items: center; gap: 6px;
  min-height: 28px; padding: 3px 10px; border-radius: 7px;
  border: 1px solid var(--border); background: transparent; color: var(--muted);
  font-size: 12px; font-weight: 500; cursor: pointer; white-space: nowrap;
  transition: border-color .14s, background .14s, color .14s;
}
.dstrip-item:hover { color: var(--text-strong); border-color: var(--border-strong); background: var(--surface-2); }
.dstrip-item.active {
  color: var(--primary); border-color: rgba(47, 129, 247, 0.42);
  background: var(--primary-soft); font-weight: 600;
}
.dstrip-item .dot { width: 6px; height: 6px; border-radius: 50%; flex: 0 0 auto; background: var(--muted); }
.dstrip-item .dot.on { background: #22c55e; }
.dstrip-item .dot.off { background: #ef4444; }
.dstrip-item .dot.idle { background: #f59e0b; }
.dlabel { max-width: 140px; overflow: hidden; text-overflow: ellipsis; }
</style>
