<template>
  <aside class="dev-sidebar" aria-label="devices">
    <div class="dev-sidebar-head">
      <div class="dev-sidebar-title">
        <Smartphone :size="15" />
        <span>{{ t("nav.devices") }}</span>
        <NTag size="tiny" round :bordered="false" type="info">{{ devices.length }}</NTag>
      </div>
      <div class="dev-sidebar-acts">
        <NTooltip trigger="hover">
          <template #trigger>
            <NButton size="tiny" quaternary circle :loading="wifiScanning" @click="scanWifi">
              <template #icon><Wifi :size="13" /></template>
            </NButton>
          </template>
          {{ t("info.wifiScan") }}
        </NTooltip>
        <NTooltip trigger="hover">
          <template #trigger>
            <NButton size="tiny" quaternary circle :loading="loading" @click="$emit('refresh')">
              <template #icon><RefreshCw :size="13" /></template>
            </NButton>
          </template>
          {{ t("devices.refresh") }}
        </NTooltip>
      </div>
    </div>

    <div v-if="devices.length > 3" class="dev-sidebar-search">
      <NInput v-model:value="query" size="small" clearable :placeholder="t('info.searchDevice')">
        <template #prefix><Search :size="13" /></template>
      </NInput>
    </div>

    <div class="dev-sidebar-list">
      <button
        v-for="d in filtered"
        :key="d.udid"
        type="button"
        class="dev-row"
        :class="{ active: d.udid === current }"
        @click="$emit('select', d.udid)"
      >
        <div class="dev-row-top">
          <span class="dev-dot" :class="dotClass(d)" />
          <span class="dev-name">{{ d.marketing || d.name || d.udid.slice(0, 12) }}</span>
          <NTag
            size="tiny"
            :bordered="false"
            :type="engineType(d)"
            round
          >
            {{ engineText(d) }}
          </NTag>
        </div>
        <div class="dev-row-meta">
          <span class="dev-os">
            iOS {{ d.ios_version || "?" }}
            <span v-if="d.connection_type === 'wifi'" class="conn-badge">Wi-Fi</span>
          </span>
          <span class="dev-res" :class="resClass(d.udid)">{{ resLabel(d.udid) }}</span>
        </div>
      </button>

      <div v-if="!filtered.length" class="dev-empty">
        <NEmpty size="small" :description="t('devices.none')" />
      </div>
    </div>
  </aside>
</template>

<script setup>
import { computed, ref } from "vue";
import { NButton, NEmpty, NInput, NTag, NTooltip } from "naive-ui";
import { RefreshCw, Search, Smartphone, Wifi } from "lucide-vue-next";
import { devicesApi } from "../api/devices";
import { useReservations } from "../composables/useReservations";
import { useToast } from "../composables/useToast";
import { useUiI18n } from "../composables/useUiI18n";

const props = defineProps({
  devices: { type: Array, default: () => [] },
  current: { type: String, default: "" },
  loading: { type: Boolean, default: false },
});
const emit = defineEmits(["select", "refresh"]);

const { t } = useUiI18n();
const { push: toast } = useToast();
const { get: getRes } = useReservations();
const query = ref("");
const wifiScanning = ref(false);

async function scanWifi() {
  wifiScanning.value = true;
  try {
    const res = await devicesApi.discoverWifi();
    const n = (res?.wifi_devices || []).length;
    if (n > 0) {
      toast(t("info.wifiFound", { n }));
    } else {
      toast(t("info.wifiNone"), "err");
    }
    emit("refresh");
  } catch (e) {
    toast(e?.message || t("info.wifiFailed"), "err");
  } finally {
    wifiScanning.value = false;
  }
}

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase();
  if (!q) return props.devices;
  return props.devices.filter((d) =>
    `${d.marketing || ""} ${d.name || ""} ${d.udid || ""} ${d.ios_version || ""}`
      .toLowerCase()
      .includes(q),
  );
});

function dotClass(d) {
  if (d.streaming || d.connected) return "live";
  return "idle";
}

function engineText(d) {
  if (d.connected && d.control_backend === "coredevice") return "CoreDevice";
  if (d.wda_running) return "WDA";
  return t("detail.disconnected");
}

function engineType(d) {
  if (d.connected && d.control_backend === "coredevice") return "success";
  if (d.wda_running) return "success";
  return "default";
}

function resLabel(udid) {
  const r = getRes(udid);
  if (!r) return t("reservation.free");
  if (r.is_mine) return t("reservation.yours");
  return r.username;
}

function resClass(udid) {
  const r = getRes(udid);
  if (!r) return "free";
  if (r.is_mine) return "mine";
  return "busy";
}
</script>

<style scoped>
.dev-sidebar {
  width: 248px;
  flex: 0 0 248px;
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--panel-solid);
  border-right: 1px solid var(--border);
  overflow: hidden;
}
.dev-sidebar-head {
  height: 44px;
  padding: 0 12px 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--border);
  flex: 0 0 auto;
}
.dev-sidebar-title {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-strong);
}
.dev-sidebar-acts {
  display: flex;
  align-items: center;
  gap: 2px;
}
.conn-badge {
  margin-left: 4px;
  padding: 0 5px;
  border-radius: 4px;
  font-size: 10px;
  line-height: 15px;
  background: rgba(24, 160, 88, 0.14);
  color: #18a058;
  font-weight: 600;
}
.dev-sidebar-search {
  padding: 8px 10px 4px;
  flex: 0 0 auto;
}
.dev-sidebar-list {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.dev-row {
  width: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 5px;
  padding: 9px 10px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background .14s, border-color .14s;
}
.dev-row:hover {
  background: var(--surface-2);
  border-color: var(--border);
}
.dev-row.active {
  background: var(--primary-soft);
  border-color: rgba(47, 129, 247, 0.38);
}
.dev-row-top {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.dev-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex: 0 0 auto;
  background: var(--muted);
}
.dev-dot.live {
  background: #22c55e;
  box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.2);
}
.dev-dot.idle {
  background: #94a3b8;
}
.dev-name {
  flex: 1;
  min-width: 0;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-strong);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dev-row-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-left: 14px;
  font-size: 11px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.dev-res.mine { color: var(--primary); font-weight: 600; }
.dev-res.busy { color: var(--warn); font-weight: 600; }
.dev-empty {
  padding: 28px 8px;
}
@media (max-width: 1024px) {
  .dev-sidebar {
    width: 100%;
    flex: none;
    height: auto;
    border-right: none;
    border-bottom: 1px solid var(--border);
  }
  .dev-sidebar-list {
    flex-direction: row;
    overflow-x: auto;
    overflow-y: hidden;
  }
  .dev-row { width: 200px; flex: 0 0 auto; }
}
</style>
