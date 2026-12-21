<template>
  <div class="info-pane">
    <!-- Hero header -->
    <div class="info-hero">
      <div class="hero-meta">
        <div class="hero-model">{{ info?.marketing || info?.name || udid.slice(0, 12) }}</div>
        <div class="hero-sub">
          {{ info?.product_type }}<template v-if="info?.ios_version"> · iOS {{ info.ios_version }}</template>
        </div>
      </div>
      <div class="hero-acts">
        <NTag size="small" :type="isWifi ? 'success' : 'info'" :bordered="false" round>
          {{ isWifi ? "Wi-Fi" : "USB" }}
        </NTag>
        <NTooltip v-if="isWifi || wifiPaired" trigger="hover">
          <template #trigger>
            <NButton size="small" secondary type="warning" :loading="wifiBusy" @click="disableWifi">
              <template #icon><WifiOff :size="13" /></template>
              {{ t("info.wifiDisableBtn") }}
            </NButton>
          </template>
          {{ t("info.wifiDisableTip") }}
        </NTooltip>
        <NTooltip v-else trigger="hover">
          <template #trigger>
            <NButton size="small" secondary type="primary" :loading="wifiBusy" @click="enableWifi">
              <template #icon><Wifi :size="13" /></template>
              {{ t("info.wifiBtn") }}
            </NButton>
          </template>
          {{ t("info.wifiTip") }}
        </NTooltip>
        <NTooltip trigger="hover">
          <template #trigger>
            <NButton size="small" quaternary :loading="loading" @click="load">
              <template #icon><RefreshCw :size="13" /></template>
            </NButton>
          </template>
          {{ t("info.refresh") }}
        </NTooltip>
      </div>
    </div>

    <NAlert v-if="error" type="error" :bordered="false" style="padding: 6px 10px">
      {{ error }}
    </NAlert>
    <p v-else-if="loading && !info" class="info-loading">{{ t("info.loading") }}</p>

    <template v-if="info">
      <!-- Battery & Storage metric rings -->
      <div v-if="info.battery || info.storage" class="metric-grid">
        <div v-if="info.battery" class="metric-card">
          <Ring :pct="info.battery.level" :tone="batteryTone" />
          <div class="metric-meta">
            <div class="mm-label">{{ t("info.battery") }}</div>
            <div class="mm-value">
              {{ info.battery.level }}%<span v-if="info.battery.charging" class="bolt">⚡</span>
            </div>
          </div>
        </div>
        <div v-if="info.storage" class="metric-card">
          <Ring :pct="storagePct" :tone="storageTone" />
          <div class="metric-meta">
            <div class="mm-label">{{ t("info.storage") }}</div>
            <div class="mm-value">{{ gb(info.storage.used) }} / {{ gb(info.storage.total) }}</div>
          </div>
        </div>
      </div>

      <!-- Grouped specification cards -->
      <section v-for="group in groups" :key="group.key" class="spec-group">
        <div class="spec-group-head">
          <component :is="group.icon" :size="13" />
          <span>{{ group.title }}</span>
        </div>
        <div class="spec-list">
          <div
            v-for="row in group.rows"
            :key="row.k"
            class="spec-row"
            :class="{ copyable: row.copy }"
            :title="row.copy ? t('info.clickCopy', { val: row.v }) : row.v"
            @click="row.copy && copySpec(row.k, row.v)"
          >
            <span class="spec-k">{{ row.k }}</span>
            <span class="spec-v" :class="{ mono: row.mono }">
              <span class="spec-val-text">{{ row.v }}</span>
              <Copy v-if="row.copy" :size="11" class="copy-ic" />
            </span>
          </div>
        </div>
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, h, ref, watch } from "vue";
import { NAlert, NButton, NTag, NTooltip } from "naive-ui";
import { Copy, Cpu, Fingerprint, RefreshCw, Wifi, WifiOff } from "lucide-vue-next";
import { devicesApi } from "../api/devices";
import { useDevices } from "../composables/useDevices";
import { useUiI18n } from "../composables/useUiI18n";
import { useToast } from "../composables/useToast";

const props = defineProps({ udid: { type: String, required: true } });
const { t } = useUiI18n();
const { push: toast } = useToast();
const { devices, refresh: refreshDevices } = useDevices();

const isWifi = computed(() => {
  const dev = devices.value.find((d) => d.udid === props.udid);
  return dev?.connection_type === "wifi" || info.value?.connection === "wifi";
});
const wifiPaired = computed(() => Boolean(info.value?.wifi_paired));

function copySpec(label, val) {
  if (!val || !navigator.clipboard) return;
  navigator.clipboard.writeText(String(val)).then(() => {
    toast(t("info.copiedVal", { label, val: String(val).slice(0, 28) }));
  }).catch(() => {});
}

const info = ref(null);
const loading = ref(false);
const wifiBusy = ref(false);
const error = ref("");

async function enableWifi() {
  wifiBusy.value = true;
  try {
    const res = await devicesApi.prepareWifi(props.udid);
    if (info.value) info.value = { ...info.value, wifi_paired: true };
    toast(`${t("info.wifiEnabled")}${res?.device_name ? ` (${res.device_name})` : ""}`);
  } catch (e) {
    toast(e?.message || t("info.wifiFailed"), "err");
  } finally {
    wifiBusy.value = false;
  }
}

async function disableWifi() {
  wifiBusy.value = true;
  try {
    await devicesApi.disableWifi(props.udid);
    if (info.value) info.value = { ...info.value, wifi_paired: false };
    toast(t("info.wifiDisabled"));
    await refreshDevices(true).catch(() => {});
  } catch (e) {
    toast(e?.message || t("info.wifiDisableFailed"), "err");
  } finally {
    wifiBusy.value = false;
  }
}

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const res = await devicesApi.info(props.udid);
    info.value = res.info || res.data?.info || res;
  } catch (e) {
    error.value = e.message || "failed";
  } finally {
    loading.value = false;
  }
}
watch(() => props.udid, load, { immediate: true });

const storagePct = computed(() =>
  info.value?.storage ? Math.round((info.value.storage.used / info.value.storage.total) * 100) : 0,
);
const batteryTone = computed(() => {
  const l = info.value?.battery?.level ?? 100;
  return l < 20 ? "danger" : l < 50 ? "warn" : "ok";
});
const storageTone = computed(() => (storagePct.value > 90 ? "danger" : storagePct.value > 75 ? "warn" : "ok"));

function gb(bytes) {
  return (bytes / 1e9).toFixed(1) + "G";
}

function activationLabel(s) {
  if (!s) return "";
  if (s === "Activated") return t("info.activated");
  if (s === "Unactivated") return t("info.unactivated");
  return s;
}

const groups = computed(() => {
  const i = info.value || {};
  const pick = (list) => list.filter((r) => !!r.v);

  const sysRows = pick([
    { k: t("info.version"), v: i.ios_version && `${i.ios_version}${i.build ? " (" + i.build + ")" : ""}` },
    { k: t("info.resolution"), v: i.resolution ? `${i.resolution.w} × ${i.resolution.h}` : "" },
    { k: t("info.cpu"), v: i.cpu_arch, mono: true },
    { k: t("info.modelNumber"), v: i.model_number, mono: true },
    { k: t("info.hardwareModel"), v: i.hardware_model, mono: true },
    { k: t("info.activation"), v: activationLabel(i.activation_state) },
    { k: t("info.region"), v: i.region },
    { k: t("info.timezone"), v: i.timezone },
  ]);

  const idRows = pick([
    { k: t("info.udid"), v: i.udid, mono: true, copy: true },
    { k: t("info.serial"), v: i.serial, mono: true, copy: true },
    { k: t("info.imei"), v: i.imei, mono: true, copy: true },
    { k: t("info.imei2"), v: i.imei2, mono: true, copy: true },
    { k: t("info.phone"), v: i.phone_number, mono: true, copy: true },
  ]);

  const netRows = pick([
    { k: t("info.wifiMac"), v: i.wifi_mac, mono: true, copy: true },
    { k: t("info.btMac"), v: i.bt_mac, mono: true, copy: true },
    { k: t("info.ethernetMac"), v: i.ethernet_mac, mono: true, copy: true },
  ]);

  return [
    { key: "sys", title: t("info.groupSys"), icon: Cpu, rows: sysRows },
    { key: "id", title: t("info.groupId"), icon: Fingerprint, rows: idRows },
    { key: "net", title: t("info.groupNet"), icon: Wifi, rows: netRows },
  ].filter((g) => g.rows.length > 0);
});

const Ring = (p) => {
  const R = 18, C = 2 * Math.PI * R;
  const off = C * (1 - Math.max(0, Math.min(100, p.pct)) / 100);
  return h("svg", { class: ["metric-ring", "ring-" + p.tone], viewBox: "0 0 44 44" }, [
    h("circle", { cx: 22, cy: 22, r: R, fill: "none", stroke: "rgba(148,163,184,.2)", "stroke-width": 4 }),
    h("circle", {
      cx: 22, cy: 22, r: R, fill: "none", stroke: "currentColor", "stroke-width": 4,
      "stroke-linecap": "round", "stroke-dasharray": C, "stroke-dashoffset": off,
      transform: "rotate(-90 22 22)",
    }),
    h("text", { x: 22, y: 26, "text-anchor": "middle" }, String(Math.round(p.pct)) + "%"),
  ]);
};
</script>

<style scoped>
.info-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.info-hero {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--surface-2);
  border: 1px solid var(--border);
}
.hero-meta {
  min-width: 0;
  flex: 1;
}
.hero-model {
  font-size: 14px;
  font-weight: 700;
  color: var(--text-strong);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.hero-sub {
  font-size: 11.5px;
  color: var(--muted);
  font-family: ui-monospace, Consolas, monospace;
  margin-top: 2px;
}
.hero-acts {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: 0 0 auto;
}
.info-loading {
  font-size: 12px;
  color: var(--muted);
  margin: 4px 2px;
}

.metric-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.metric-card {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 10px;
  border-radius: 10px;
  background: var(--surface-2);
  border: 1px solid var(--border);
}
.metric-meta {
  min-width: 0;
}
.mm-label {
  font-size: 11px;
  color: var(--muted);
}
.mm-value {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-strong);
  font-variant-numeric: tabular-nums;
  margin-top: 1px;
}
.bolt {
  margin-left: 2px;
}

.spec-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--surface-2);
  border: 1px solid var(--border);
}
.spec-group-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-strong);
  padding-bottom: 4px;
  border-bottom: 1px solid var(--border);
}
.spec-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.spec-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 4px 5px;
  border-radius: 6px;
  font-size: 12px;
}
.spec-row.copyable {
  cursor: pointer;
  transition: background 0.12s ease;
}
.spec-row.copyable:hover {
  background: var(--panel);
}
.spec-k {
  color: var(--muted);
  flex: 0 0 auto;
  font-size: 11.5px;
}
.spec-v {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  color: var(--text-strong);
  font-weight: 500;
  text-align: right;
}
.spec-v.mono {
  font-family: ui-monospace, Consolas, monospace;
  font-size: 11px;
}
.spec-val-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.copy-ic {
  flex: 0 0 auto;
  opacity: 0.35;
  transition: opacity 0.12s ease, color 0.12s ease;
}
.spec-row.copyable:hover .copy-ic {
  opacity: 1;
  color: var(--primary);
}
</style>
