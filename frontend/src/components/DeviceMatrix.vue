<template>
  <div class="matrix">
    <div v-for="d in devices" :key="d.udid" class="matrix-tile">
      <div class="matrix-head">
        <div class="matrix-name">
          <strong>{{ d.marketing || d.name || d.udid.slice(0, 12) }}</strong>
          <span class="muted" style="font-size: 11px">{{ d.product_type }} · iOS {{ d.ios_version }}</span>
        </div>
        <div class="row" style="gap: 6px">
          <NTag
            size="tiny"
            round
            :bordered="false"
            :type="(d.wda_running || (d.connected && d.control_backend === 'coredevice')) ? 'success' : 'default'"
          >
            {{
              d.connected && d.control_backend === "coredevice"
                ? "CoreDevice"
                : d.wda_running
                  ? "WDA"
                  : t("detail.disconnected")
            }}
          </NTag>
          <NTooltip trigger="hover">
            <template #trigger>
              <NButton size="tiny" quaternary circle @click="$emit('open', d.udid)">
                <template #icon><Maximize2 :size="13" /></template>
              </NButton>
            </template>
            {{ t("viewMode.expand") }}
          </NTooltip>
        </div>
      </div>

      <div class="matrix-body">
        <template v-if="canControl(d.udid)">
          <DeviceStage v-if="d.connected" :udid="d.udid" :connected="true" compact />
          <div v-else class="matrix-connect">
            <NButton size="small" type="primary" :loading="!!busy[d.udid]" @click="connectOne(d.udid)">
              <template #icon><Plug :size="14" /></template>
              {{ busy[d.udid] ? t("detail.connecting") : t("detail.connect") }}
            </NButton>
          </div>
        </template>

        <div v-else class="matrix-gate">
          <p class="muted matrix-gate-hint">{{ t("reservation.reserveToControl") }}</p>
          <ReservationCard :udid="d.udid" />
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { reactive, onBeforeUnmount, onMounted } from "vue";
import { NButton, NTag, NTooltip } from "naive-ui";
import { Maximize2, Plug } from "lucide-vue-next";
import DeviceStage from "./DeviceStage.vue";
import ReservationCard from "./ReservationCard.vue";
import { useDevices } from "../composables/useDevices";
import { useReservations } from "../composables/useReservations";
import { useUiI18n } from "../composables/useUiI18n";
import { devicesApi } from "../api/devices";

const props = defineProps({ devices: { type: Array, default: () => [] } });
defineEmits(["open"]);

const { t } = useUiI18n();
const { connect } = useDevices();
const { canControl, fetchReservations } = useReservations();
const busy = reactive({});

onMounted(fetchReservations);

const GRID_SCALING = 70;
const setScaling = (udid, n) => {
  if (canControl(udid)) devicesApi.streamQuality(udid, n).catch(() => {});
};

props.devices.forEach((d) => { if (d.connected) setScaling(d.udid, GRID_SCALING); });

onBeforeUnmount(() => {
  props.devices.forEach((d) => setScaling(d.udid, 100));
});

async function connectOne(udid) {
  if (busy[udid]) return;
  busy[udid] = true;
  try {
    await connect(udid);
    setScaling(udid, GRID_SCALING);
  } catch {
    /* surfaced via toast */
  } finally {
    busy[udid] = false;
  }
}
</script>

<style scoped>
.matrix {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 16px;
  align-items: start;
}
.matrix-tile {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border-radius: 12px;
  background: var(--panel-solid);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-sm);
}
.matrix-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}
.matrix-name {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.matrix-name strong {
  font-size: 13px;
  color: var(--text-strong);
}
.matrix-body {
  border-radius: 10px;
  overflow: hidden;
  background: var(--inset);
  border: 1px solid var(--border);
}
.matrix-connect {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 300px;
}
.matrix-gate {
  display: flex;
  flex-direction: column;
  gap: 10px;
  justify-content: center;
  padding: 16px;
  min-height: 300px;
}
.matrix-gate-hint {
  font-size: 12px;
  text-align: center;
  margin: 0;
}
</style>
