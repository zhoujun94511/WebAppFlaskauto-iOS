<template>
  <div class="log-pane">
    <!-- Top toolbar: live status + stream actions -->
    <div class="log-toolbar">
      <NTag size="small" :type="streaming ? 'success' : 'default'" :bordered="false" round>
        <span class="live-dot" :class="{ on: streaming }"></span>
        {{ streaming ? t("logs.live") : t("logs.paused") }}
      </NTag>

      <div class="log-acts">
        <NButton
          size="small"
          :type="streaming ? 'warning' : 'primary'"
          secondary
          @click="togglePause"
        >
          <template #icon>
            <Pause v-if="streaming" :size="13" />
            <Play v-else :size="13" />
          </template>
          {{ streaming ? t("logs.pause") : t("logs.start") }}
        </NButton>
        <NTooltip trigger="hover">
          <template #trigger>
            <NButton size="small" secondary @click="copyLines">
              <template #icon><Copy :size="13" /></template>
            </NButton>
          </template>
          {{ t("logs.copy") }}
        </NTooltip>
        <NTooltip trigger="hover">
          <template #trigger>
            <NButton size="small" secondary @click="clearLines">
              <template #icon><Trash2 :size="13" /></template>
            </NButton>
          </template>
          {{ t("logs.clear") }}
        </NTooltip>
        <NTooltip trigger="hover">
          <template #trigger>
            <NButton size="small" secondary :disabled="!allLines.length" @click="exportLog">
              <template #icon><Download :size="13" /></template>
            </NButton>
          </template>
          {{ t("logs.export") }}
        </NTooltip>
      </div>
    </div>

    <!-- Filter rows -->
    <div class="log-filters">
      <div class="log-filter-row">
        <NInput
          v-model:value="search"
          size="small"
          clearable
          :status="searchErr ? 'error' : undefined"
          :placeholder="regexOn ? t('logs.regexPlaceholder') : t('logs.searchPlaceholder')"
          style="flex: 1; min-width: 0"
        >
          <template #prefix>
            <Search :size="13" style="opacity: 0.55" />
          </template>
        </NInput>
        <NTooltip trigger="hover">
          <template #trigger>
            <NButton
              size="small"
              :type="regexOn ? 'primary' : 'default'"
              :secondary="!regexOn"
              style="font-family: ui-monospace, Consolas, monospace; min-width: 32px; padding: 0 7px"
              @click="regexOn = !regexOn"
            >
              .*
            </NButton>
          </template>
          {{ t("logs.regex") }}
        </NTooltip>
      </div>
      <div class="log-filter-row">
        <NInput
          v-model:value="proc"
          size="small"
          clearable
          :placeholder="t('logs.proc')"
          style="flex: 1; min-width: 0"
        />
        <NSelect
          v-model:value="level"
          size="small"
          :options="levelOptions"
          style="width: 110px; flex: 0 0 auto"
        />
      </div>
    </div>

    <!-- Compact display options + count -->
    <div class="log-opts">
      <NCheckbox v-model:checked="showTs" size="small">{{ t("logs.timestamp") }}</NCheckbox>
      <NCheckbox v-model:checked="wrap" size="small">{{ t("logs.wrap") }}</NCheckbox>
      <span class="log-count">{{ filtered.length }} / {{ allLines.length }}</span>
    </div>

    <!-- Full-height dark IDE terminal viewport -->
    <div class="log-wrap">
      <div ref="listEl" class="log-terminal" :class="{ nowrap: !wrap }" @scroll="onScroll">
        <div v-for="item in filtered" :key="item.id" class="log-line" :class="levelClass(item.raw)">
          <span class="msg">{{ display(item.raw) }}</span>
        </div>
        <div v-if="!filtered.length" class="log-empty">{{ emptyMsg }}</div>
      </div>
      <NTooltip v-if="!atBottom" trigger="hover">
        <template #trigger>
          <NButton class="log-jump" circle size="small" type="primary" @click="jumpBottom">
            <template #icon><ArrowDown :size="14" /></template>
          </NButton>
        </template>
        {{ t("logs.jumpBottom") }}
      </NTooltip>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { NButton, NCheckbox, NInput, NSelect, NTag, NTooltip } from "naive-ui";
import { ArrowDown, Copy, Download, Pause, Play, Search, Trash2 } from "lucide-vue-next";
import { useUiI18n } from "../composables/useUiI18n";
import { useToast } from "../composables/useToast";

// Device (phone) syslog over HTTP SSE — GET /api/devices/<udid>/syslog
const props = defineProps({
  udid: { type: String, default: "" },
  connected: { type: Boolean, default: false },
});

const { t } = useUiI18n();
const { push: toast } = useToast();
const LEVELS = ["Default", "Info", "Debug", "Notice", "Error", "Fault"];
const MAX = 2000;
const PREFS_KEY = "ios-remote-log-prefs";
const TS_RE = /^[A-Z][a-z]{2}\s+\d+\s+[\d:]+\s+\S+\s+/;
const PROC_RE = /(?:^|\s)([A-Za-z0-9_.\-]+)(?:\([^)]*\))?\[\d+\]/;

const allLines = ref([]);
const paused = ref(false);
const search = ref("");
const regexOn = ref(false);
const proc = ref("");
const level = ref("");
const wrap = ref(true);
const showTs = ref(true);
const searchErr = ref(false);
const statusMsg = ref("");
const listEl = ref(null);
const atBottom = ref(true);
const live = ref(false);
let es = null;
let buffer = [];
let nextLineId = 1;
let flushTimer = null;
let retryTimer = null;
let reconnects = 0;
let openedAt = 0;
const MAX_RECONNECT = 4;

const levelOptions = computed(() => [
  { label: t("logs.all"), value: "" },
  ...LEVELS.map((lv) => ({ label: lv, value: lv })),
]);

try {
  const p = JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
  if (LEVELS.includes(p.level)) level.value = p.level;
  regexOn.value = !!p.regexOn;
  wrap.value = p.wrap !== false;
  showTs.value = p.showTs !== false;
} catch { /* ignore */ }
watch([level, regexOn, wrap, showTs], () => {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify({
      level: level.value, regexOn: regexOn.value, wrap: wrap.value, showTs: showTs.value,
    }));
  } catch { /* ignore */ }
});

const streaming = computed(() => live.value && !paused.value);

function procOf(line) {
  const m = line.match(PROC_RE);
  return m ? m[1] : "";
}

const filtered = computed(() => {
  let arr = allLines.value;
  if (level.value) arr = arr.filter((item) => item.raw.includes(`<${level.value}>`));
  if (proc.value.trim()) {
    const q = proc.value.trim().toLowerCase();
    arr = arr.filter((item) => procOf(item.raw).toLowerCase().includes(q));
  }
  const q = search.value.trim();
  searchErr.value = false;
  if (q) {
    if (regexOn.value) {
      let re = null;
      try { re = new RegExp(q, "i"); } catch { searchErr.value = true; }
      if (re) arr = arr.filter((item) => re.test(item.raw));
    } else {
      const lq = q.toLowerCase();
      arr = arr.filter((item) => item.raw.toLowerCase().includes(lq));
    }
  }
  return arr;
});

const emptyMsg = computed(() =>
  allLines.value.length ? t("logs.noMatch") : statusMsg.value,
);

function display(l) {
  return showTs.value ? l : l.replace(TS_RE, "");
}
function levelClass(l) {
  if (l.includes("<Error>") || l.includes("<Fault>")) return "lvl-error";
  if (l.includes("<Notice>")) return "lvl-notice";
  if (l.includes("<Debug>")) return "lvl-debug";
  return "";
}

function onScroll() {
  const el = listEl.value;
  if (el) atBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
}
function scrollDown() {
  nextTick(() => {
    const el = listEl.value;
    if (el && atBottom.value) el.scrollTop = el.scrollHeight;
  });
}
function jumpBottom() {
  const el = listEl.value;
  if (el) el.scrollTop = el.scrollHeight;
  atBottom.value = true;
}

function flush() {
  if (!buffer.length) return;
  allLines.value.push(...buffer);
  buffer = [];
  if (allLines.value.length > MAX) allLines.value.splice(0, allLines.value.length - MAX);
  scrollDown();
}

function stopStream() {
  if (flushTimer) { clearInterval(flushTimer); flushTimer = null; }
  if (retryTimer) { clearTimeout(retryTimer); retryTimer = null; }
  buffer = [];
  live.value = false;
  if (es) { es.close(); es = null; }
}

function start() {
  stopStream();
  if (!props.udid) { statusMsg.value = ""; return; }
  if (!props.connected) { statusMsg.value = t("logs.deviceConnectFirst"); return; }
  statusMsg.value = t("logs.deviceWaiting");
  es = new EventSource(`/api/devices/${encodeURIComponent(props.udid)}/syslog`);
  live.value = true;
  es.onopen = () => { live.value = true; openedAt = performance.now(); };
  es.onmessage = (ev) => buffer.push({ id: nextLineId++, raw: ev.data });
  es.onerror = () => {
    if (!es || es.readyState !== EventSource.CLOSED) return;
    const ranLong = performance.now() - openedAt > 15000;
    stopStream();
    if (!allLines.value.length) { statusMsg.value = t("logs.deviceError"); return; }
    if (ranLong) reconnects = 0;
    if (!paused.value && reconnects < MAX_RECONNECT) {
      reconnects += 1;
      retryTimer = setTimeout(start, 2000);
    }
  };
  flushTimer = setInterval(flush, 250);
}

function togglePause() {
  if (streaming.value) { paused.value = true; stopStream(); }
  else { paused.value = false; reconnects = 0; start(); }
}
function clearLines() {
  allLines.value = [];
}
async function copyLines() {
  const sel = (window.getSelection && window.getSelection().toString()) || "";
  const text = sel.trim() ? sel : filtered.value.map((item) => display(item.raw)).join("\n");
  try { await navigator.clipboard.writeText(text); toast(t("logs.copied")); }
  catch { /* clipboard blocked */ }
}
function exportLog() {
  const blob = new Blob([allLines.value.map((item) => item.raw).join("\n")], { type: "text/plain" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `syslog-${props.udid.slice(0, 8)}-${Date.now()}.log`;
  a.click();
  URL.revokeObjectURL(a.href);
}

watch(
  () => [props.udid, props.connected],
  () => { stopStream(); paused.value = false; reconnects = 0; statusMsg.value = t("logs.startHint"); },
);
onMounted(() => { statusMsg.value = t("logs.startHint"); });
onUnmounted(stopStream);
</script>

<style scoped>
.log-pane {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.log-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex: 0 0 auto;
}
.live-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  margin-right: 5px;
  background: currentColor;
  opacity: 0.55;
  vertical-align: middle;
}
.live-dot.on {
  opacity: 1;
  box-shadow: 0 0 0 2px rgba(24, 160, 88, 0.25);
}
.log-acts {
  display: flex;
  align-items: center;
  gap: 5px;
}
.log-filters {
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 0 0 auto;
}
.log-filter-row {
  display: flex;
  align-items: center;
  gap: 6px;
}
.log-opts {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 2px;
  flex: 0 0 auto;
}
.log-count {
  margin-left: auto;
  font-size: 11px;
  color: var(--muted);
  font-family: ui-monospace, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}
.log-wrap {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.log-terminal {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 6px 0;
  background: #0b0f17;
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 9px;
  font-family: ui-monospace, "Cascadia Code", Menlo, Consolas, monospace;
  font-size: 11.5px;
  line-height: 1.5;
}
.log-terminal.nowrap .msg {
  white-space: pre;
}
.log-line {
  padding: 1.5px 10px;
}
.log-line:hover {
  background: rgba(148, 163, 184, 0.08);
}
.log-line .msg {
  white-space: pre-wrap;
  word-break: break-word;
}
.lvl-error .msg {
  color: #f87171;
}
.lvl-notice .msg {
  color: #93c5fd;
}
.lvl-debug .msg {
  color: #64748b;
}
.log-empty {
  padding: 20px 12px;
  color: #64748b;
  text-align: center;
  font-family: inherit;
  font-size: 12px;
}
.log-jump {
  position: absolute;
  right: 12px;
  bottom: 12px;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35);
}
</style>
