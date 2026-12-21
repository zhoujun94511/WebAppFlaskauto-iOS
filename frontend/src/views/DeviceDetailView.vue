<template>
  <div class="detail-shell">
    <!-- Top 46px Device Action & Reservation Bar -->
    <div class="detail-bar">
      <div class="detail-bar-left">
        <span class="detail-name">{{ device?.marketing || device?.name || udid }}</span>
        <span v-if="device?.ios_version" class="detail-os">iOS {{ device.ios_version }}</span>
        <NTag v-if="device" size="small" round :bordered="false" :type="backendRunning ? 'success' : 'default'">
          {{ backendRunning ? `${backendLabel} ${t("detail.wdaRunning")}` : t("detail.disconnected") }}
        </NTag>
      </div>

      <div class="detail-bar-right">
        <ReservationCard :udid="udid" compact />

        <span class="bar-sep" />

        <NTag v-if="!canCtl" size="small" round :bordered="false" type="error">
          {{ t("reservation.reserveToControl") }}
        </NTag>
        <NButton
          v-else-if="!device?.connected"
          size="small"
          type="primary"
          :loading="connecting"
          @click="connectDevice"
        >
          <template #icon><Plug :size="14" /></template>
          {{ connecting ? t("detail.connecting") : t("detail.connect") }}
        </NButton>
        <NButton
          v-if="device?.connected"
          size="small"
          type="error"
          secondary
          :loading="disconnecting"
          @click="disconnectDevice"
        >
          <template #icon><Unplug :size="14" /></template>
          {{ disconnecting ? t("detail.disconnecting") : t("detail.disconnect") }}
        </NButton>

        <NTooltip trigger="hover">
          <template #trigger>
            <NButton size="small" quaternary @click="showPanels = !showPanels">
              <template #icon>
                <PanelRightClose v-if="showPanels" :size="15" />
                <PanelRightOpen v-else :size="15" />
              </template>
            </NButton>
          </template>
          {{ showPanels ? t("info.collapsePanel") : t("info.expandPanel") }}
        </NTooltip>
      </div>
    </div>

    <NAlert v-if="connecting" type="warning" :bordered="false" style="margin: 8px 14px 0; padding: 6px 12px">
      {{ t("detail.connectingBanner") }}
    </NAlert>
    <NAlert v-if="err" type="error" :bordered="false" closable style="margin: 8px 14px 0; padding: 6px 12px" @close="err = ''">
      {{ err }}
    </NAlert>

    <!-- Main Sonic-Cloud / BrowserStack Split: Center Studio Bench | Right Docked Workspace -->
    <div class="detail-split" :class="{ 'with-panel': showPanels }">
      <div class="stage-canvas">
        <DeviceStage
          :udid="udid"
          :connected="!!device?.connected"
          :more-open="showPanels"
          @toggle-more="showPanels = !showPanels"
        />
      </div>

      <aside v-show="showPanels" class="workspace-pane" role="region">
        <NTabs v-model:value="tab" type="line" size="small" justify-content="space-evenly" animated class="workspace-tabs">
          <NTabPane name="control">
            <template #tab>
              <span class="tab-ic"><SlidersHorizontal :size="13" />{{ t("control.title") }}</span>
            </template>
            <div class="pane-scroll">
              <ControlPanel :udid="udid" />
              <QuickActionsCard :udid="udid" style="margin-top: 10px" />
            </div>
          </NTabPane>

          <NTabPane name="apps">
            <template #tab>
              <span class="tab-ic"><AppWindow :size="13" />{{ t("apps.title") }}</span>
            </template>
            <div class="pane-fill">
              <AppsPanel :udid="udid" />
            </div>
          </NTabPane>

          <NTabPane name="files">
            <template #tab>
              <span class="tab-ic"><FolderOpen :size="13" />{{ t("files.title") }}</span>
            </template>
            <div class="pane-fill">
              <FilesPanel :udid="udid" />
            </div>
          </NTabPane>

          <NTabPane name="logs">
            <template #tab>
              <span class="tab-ic"><Terminal :size="13" />{{ t("logs.title") }}</span>
            </template>
            <div class="pane-fill">
              <LogPanel :udid="udid" :connected="!!device?.connected" />
            </div>
          </NTabPane>

          <NTabPane name="info">
            <template #tab>
              <span class="tab-ic"><Info :size="13" />{{ t("info.title") }}</span>
            </template>
            <div class="pane-scroll">
              <DeviceInfoCard :udid="udid" />
            </div>
          </NTabPane>

          <NTabPane v-if="automationEnabled" name="automation">
            <template #tab>
              <span class="tab-ic"><Crosshair :size="13" />{{ t("automation.title") }}</span>
            </template>
            <div class="pane-scroll">
              <AutomationPanel :udid="udid" />
            </div>
          </NTabPane>
        </NTabs>
      </aside>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { NAlert, NButton, NTabPane, NTabs, NTag, NTooltip } from "naive-ui";
import {
  AppWindow,
  Crosshair,
  FolderOpen,
  Info,
  PanelRightClose,
  PanelRightOpen,
  Plug,
  SlidersHorizontal,
  Terminal,
  Unplug,
} from "lucide-vue-next";
import DeviceStage from "../components/DeviceStage.vue";
import DeviceInfoCard from "../components/DeviceInfoCard.vue";
import ReservationCard from "../components/ReservationCard.vue";
import QuickActionsCard from "../components/QuickActionsCard.vue";
import ControlPanel from "../components/ControlPanel.vue";
import AutomationPanel from "../components/AutomationPanel.vue";
import AppsPanel from "../components/AppsPanel.vue";
import FilesPanel from "../components/FilesPanel.vue";
import LogPanel from "../components/LogPanel.vue";
import { useDevices } from "../composables/useDevices";
import { useReservations } from "../composables/useReservations";
import { useUiI18n } from "../composables/useUiI18n";

const props = defineProps({
  udid: { type: String, required: true },
  autoConnect: { type: Boolean, default: true },
});
defineEmits(["back", "select"]);

const { t } = useUiI18n();
const { devices, connect, disconnect } = useDevices();
const { canControl } = useReservations();

const canCtl = computed(() => canControl(props.udid));
const err = ref("");
const connecting = ref(false);
const disconnecting = ref(false);

// Right workspace open by default (respects Settings preference)
const showPanels = ref(localStorage.getItem("ios-remote-default-panel") !== "0");
const tab = ref("control");

const device = computed(() => devices.value.find((d) => d.udid === props.udid));
const backendLabel = computed(() => {
  const b = device.value?.control_backend || device.value?.capabilities?.control_backend;
  return b === "coredevice" ? "CoreDevice" : "WDA";
});
const backendRunning = computed(() =>
  Boolean(
    device.value?.wda_running ||
    (device.value?.connected && device.value?.control_backend === "coredevice"),
  ),
);
const automationEnabled = computed(() => !!device.value?.capabilities?.automation_enabled);
watch(automationEnabled, (enabled) => {
  if (!enabled && tab.value === "automation") tab.value = "control";
});

async function connectDevice() {
  if (connecting.value) return;
  if (!canCtl.value) {
    err.value = t("reservation.reserveToControl");
    return;
  }
  connecting.value = true;
  err.value = "";
  try {
    await connect(props.udid);
  } catch (e) {
    err.value = e.message || t("detail.connectFailed");
  } finally {
    connecting.value = false;
  }
}

async function disconnectDevice() {
  if (disconnecting.value) return;
  disconnecting.value = true;
  err.value = "";
  try {
    await disconnect(props.udid);
  } catch (e) {
    err.value = e.message || t("detail.disconnectFailed");
  } finally {
    disconnecting.value = false;
  }
}

onMounted(() => {
  if (props.autoConnect && canCtl.value && !device.value?.connected) connectDevice();
});
</script>

<style scoped>
.detail-shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}
.detail-bar {
  flex: 0 0 auto;
  min-height: 44px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 6px 14px;
  background: var(--panel-solid);
  border-bottom: 1px solid var(--border);
  flex-wrap: wrap;
}
.detail-bar-left,
.detail-bar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.detail-name {
  font-size: 13.5px;
  font-weight: 650;
  color: var(--text-strong);
  letter-spacing: -0.01em;
}
.detail-os {
  font-size: 11.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.bar-sep {
  width: 1px;
  height: 18px;
  background: var(--border);
  margin: 0 2px;
}

.detail-split {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  overflow: hidden;
}
.detail-split.with-panel {
  grid-template-columns: minmax(0, 1fr) 410px;
}

.workspace-pane {
  min-width: 0;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  background: var(--panel-solid);
  border-left: 1px solid var(--border);
  overflow: hidden;
}
.workspace-tabs {
  display: flex;
  flex-direction: column;
  height: 100%;
}
.workspace-tabs :deep(.n-tabs-nav) {
  padding: 0 8px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--border);
}
.workspace-tabs :deep(.n-tabs-pane-wrapper) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.workspace-tabs :deep(.n-tab-pane) {
  flex: 1;
  min-height: 0;
  height: 100%;
  padding: 0 !important;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.tab-ic {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  white-space: nowrap;
}
.pane-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 12px 14px 20px;
}
.pane-fill {
  flex: 1;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  padding: 12px 14px 14px;
  overflow: hidden;
}
.pane-scroll :deep(.card) {
  border: none;
  box-shadow: none;
  padding: 0;
  background: transparent;
}
.pane-divider {
  height: 1px;
  background: var(--border);
  margin: 16px 0;
}

@media (max-width: 1100px) {
  .detail-shell { height: auto; overflow: visible; }
  .detail-split, .detail-split.with-panel { grid-template-columns: 1fr; overflow: visible; }
  .workspace-pane { height: auto; border-left: none; border-top: 1px solid var(--border); }
  .pane-scroll { height: auto; overflow: visible; }
}
</style>
