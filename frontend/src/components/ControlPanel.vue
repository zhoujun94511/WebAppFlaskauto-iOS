<template>
  <div class="ctrl-panel">
    <!-- 1. Text Input & Keys -->
    <section class="ctrl-group">
      <div class="ctrl-group-head">
        <Keyboard :size="14" />
        <span>{{ t("control.textInput") }}</span>
      </div>
      <NInputGroup>
        <NInput
          v-model:value="text"
          size="small"
          clearable
          :placeholder="t('control.typePlaceholder')"
          @keyup.enter="sendText"
        />
        <NButton size="small" type="primary" @click="sendText">
          <template #icon><Send :size="13" /></template>
          {{ t("control.send") }}
        </NButton>
      </NInputGroup>
      <div class="ctrl-grid-3">
        <NButton size="small" secondary @click="ctrl.sendKey('backspace')">
          <template #icon><Delete :size="13" /></template>
          {{ t("control.backspace") }}
        </NButton>
        <NButton size="small" secondary @click="ctrl.sendKey('enter')">
          <template #icon><CornerDownLeft :size="13" /></template>
          {{ t("control.enter") }}
        </NButton>
        <NButton size="small" secondary @click="ctrl.sendKey('space')">
          {{ t("control.space") }}
        </NButton>
      </div>
    </section>

    <!-- 2. Clipboard Sync -->
    <section class="ctrl-group">
      <div class="ctrl-group-head">
        <Clipboard :size="14" />
        <span>{{ t("control.clipboard") }}</span>
      </div>
      <NInputGroup>
        <NInput
          v-model:value="clip"
          size="small"
          clearable
          :placeholder="t('control.clipPlaceholder')"
          @keyup.enter="pushClip"
        />
        <NButton size="small" type="primary" secondary @click="pushClip">{{ t("control.push") }}</NButton>
        <NButton size="small" secondary @click="pullClip">{{ t("control.pull") }}</NButton>
      </NInputGroup>
      <span class="ctrl-hint">{{ clipHintText }}</span>
    </section>

    <!-- 3. Quick App Launch / Terminate -->
    <section class="ctrl-group">
      <div class="ctrl-group-head">
        <AppWindow :size="14" />
        <span>{{ t("control.app") }}</span>
      </div>
      <div class="ctrl-row">
        <NSelect
          v-model:value="bundleId"
          size="small"
          filterable
          :loading="appsLoading"
          :options="appOptions"
          :placeholder="appsLoading ? t('apps.loading') : t('control.noApps')"
          style="flex: 1; min-width: 0"
        />
        <NButton size="small" secondary :loading="appsLoading" :title="t('apps.refresh')" @click="loadApps">
          <template #icon><RefreshCw :size="13" /></template>
        </NButton>
      </div>
      <div class="ctrl-grid-2">
        <NButton size="small" type="primary" secondary :disabled="!bundleId" @click="doLaunch">
          <template #icon><Play :size="13" /></template>
          {{ t("control.launch") }}
        </NButton>
        <NButton size="small" type="error" secondary :disabled="!bundleId" @click="doTerminate">
          <template #icon><Square :size="12" /></template>
          {{ t("control.terminate") }}
        </NButton>
      </div>
    </section>

    <!-- 4. Screenshot & System Alert -->
    <section class="ctrl-group">
      <div class="ctrl-group-head">
        <Camera :size="14" />
        <span>{{ t("control.screenshot") }} · {{ t("control.systemAlert") }}</span>
      </div>
      <div class="ctrl-grid-2">
        <NButton size="small" secondary @click="doScreenshot">
          <template #icon><Camera :size="13" /></template>
          {{ t("control.screenshot") }}
        </NButton>
        <NButton size="small" secondary @click="checkAlert">
          <template #icon><Bell :size="13" /></template>
          {{ t("control.check") }}
        </NButton>
      </div>
      <div v-if="alert.present" class="ctrl-row" style="margin-top: 2px">
        <NButton size="small" type="primary" style="flex: 1" @click="doAlert('accept')">{{ t("control.accept") }}</NButton>
        <NButton size="small" secondary style="flex: 1" @click="doAlert('dismiss')">{{ t("control.dismiss") }}</NButton>
      </div>
      <span v-if="alert.present" class="ctrl-hint">{{ alert.text }}</span>
      <span v-else-if="alertChecked" class="ctrl-hint">{{ t("control.noAlert") }}</span>
      <div v-if="ctrl.lastScreenshot.value" class="shot-wrap">
        <img :src="ctrl.lastScreenshot.value" class="shot" />
        <NButton size="tiny" type="primary" secondary block @click="downloadShot">
          <template #icon><Download :size="12" /></template>
          {{ t("control.download") }}
        </NButton>
      </div>
    </section>

    <NAlert v-if="ctrl.error.value" type="error" :bordered="false" style="padding: 6px 10px">
      {{ ctrl.error.value }}
    </NAlert>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { NAlert, NButton, NInput, NInputGroup, NSelect } from "naive-ui";
import {
  AppWindow,
  Bell,
  Camera,
  Clipboard,
  CornerDownLeft,
  Delete,
  Download,
  Keyboard,
  Play,
  RefreshCw,
  Send,
  Square,
} from "lucide-vue-next";
import { useControl } from "../composables/useControl";
import { useDevices } from "../composables/useDevices";
import { useUiI18n } from "../composables/useUiI18n";
import { useToast } from "../composables/useToast";
import { appsApi } from "../api/apps";

const props = defineProps({ udid: { type: String, required: true } });
const { t } = useUiI18n();
const { push: toast } = useToast();
const { devices } = useDevices();
const ctrl = useControl(props.udid);

const isCoreDevice = computed(() => {
  const dev = devices.value.find((d) => d.udid === props.udid);
  return (dev?.control_backend || dev?.capabilities?.control_backend) === "coredevice";
});
const clipHintText = computed(() =>
  isCoreDevice.value ? t("control.clipHintCoreDevice") : t("control.clipHintWda"),
);
const text = ref("");
const bundleId = ref(null);

const apps = ref([]);
const appsLoading = ref(false);
const appOptions = computed(() =>
  apps.value.map((a) => ({ value: a.bundle_id, label: `${a.name} · ${a.bundle_id}` })),
);
async function loadApps() {
  appsLoading.value = true;
  try {
    const d = await appsApi.list(props.udid);
    apps.value = (d.apps || []).sort((a, b) => (a.name || "").localeCompare(b.name || ""));
    if (!apps.value.some((a) => a.bundle_id === bundleId.value)) {
      bundleId.value = apps.value[0]?.bundle_id || null;
    }
  } catch {
    /* device not ready */
  } finally {
    appsLoading.value = false;
  }
}
onMounted(loadApps);

const clip = ref("");
const alert = ref({ present: false, text: "", buttons: [] });
const alertChecked = ref(false);

async function checkAlert() {
  alert.value = await ctrl.getAlert();
  alertChecked.value = true;
}
async function doAlert(action) {
  await ctrl.alertAction(action);
  await checkAlert();
}
async function pushClip() {
  let content = clip.value;
  if (!content && navigator.clipboard?.readText) {
    try {
      content = await navigator.clipboard.readText();
      if (content) clip.value = content;
    } catch { /* clipboard read permission denied */ }
  }
  if (!content) {
    toast(t("control.clipEmptyInput"), "err");
    return;
  }
  if (await ctrl.pushClipboard(content)) {
    toast(t("toast.clipPushed"));
  }
}
async function pullClip() {
  const r = await ctrl.pullClipboard();
  if (r?.text) {
    clip.value = r.text;
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(r.text).catch(() => {});
    }
    toast(t("toast.clipPulled"));
  } else {
    toast(t("control.clipEmpty"), "err");
  }
}
async function sendText() {
  if (!text.value) return;
  if (await ctrl.input(text.value)) {
    text.value = "";
  }
}
async function doLaunch() {
  if (!bundleId.value) return;
  if (await ctrl.launch(bundleId.value)) {
    toast(t("toast.launched"));
  }
}
async function doTerminate() {
  if (!bundleId.value) return;
  if (await ctrl.terminate(bundleId.value)) {
    toast(t("toast.terminated"));
  }
}
async function doScreenshot() {
  await ctrl.screenshot();
}
function downloadShot() {
  const a = document.createElement("a");
  a.href = ctrl.lastScreenshot.value;
  a.download = `ios-${props.udid.slice(0, 8)}-${Date.now()}.jpg`;
  a.click();
}
</script>

<style scoped>
.ctrl-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ctrl-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 11px 12px;
  border-radius: 10px;
  background: var(--surface-2);
  border: 1px solid var(--border);
}
.ctrl-group-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-strong);
}
.ctrl-row {
  display: flex;
  align-items: center;
  gap: 6px;
}
.ctrl-grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}
.ctrl-grid-3 {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 6px;
}
.ctrl-hint {
  font-size: 11px;
  color: var(--muted);
  line-height: 1.4;
}
.shot-wrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 2px;
}
.shot {
  width: 100%;
  max-height: 200px;
  object-fit: contain;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: #000;
}
</style>
