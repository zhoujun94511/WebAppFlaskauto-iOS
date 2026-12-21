<template>
  <div class="apps-pane">
    <!-- Top fixed search & action toolbar -->
    <div class="apps-toolbar">
      <NInput
        v-model:value="query"
        size="small"
        clearable
        :placeholder="t('apps.searchPlaceholder')"
        style="flex: 1; min-width: 0"
      >
        <template #prefix>
          <Search :size="13" style="opacity: 0.55" />
        </template>
      </NInput>
      <NTooltip trigger="hover">
        <template #trigger>
          <NButton size="small" secondary :loading="loading" @click="refresh">
            <template #icon><RefreshCw :size="13" /></template>
          </NButton>
        </template>
        {{ t("apps.refresh") }}
      </NTooltip>
      <NButton size="small" type="primary" secondary :loading="installing" @click="fileInput?.click()">
        <template #icon><Upload :size="13" /></template>
        {{ installing ? t("apps.installing") : t("apps.installIpa") }}
      </NButton>
      <input ref="fileInput" type="file" accept=".ipa" style="display: none" @change="onPick" />
    </div>

    <div v-if="apps.length" class="apps-meta-bar">
      <span>{{ t("apps.title") }}</span>
      <span class="apps-count">
        {{ query.trim() ? `${filteredApps.length} / ${apps.length}` : apps.length }}
      </span>
    </div>

    <NAlert v-if="error" type="error" :bordered="false" closable style="padding: 6px 10px" @close="error = ''">
      {{ error }}
    </NAlert>

    <!-- Full-height scrollable app list -->
    <div class="apps-list">
      <div v-for="a in filteredApps" :key="a.bundle_id" class="app-item">
        <div class="app-meta">
          <div class="app-title-row">
            <span class="app-name" :title="a.name">{{ a.name }}</span>
            <NTag v-if="a.version" size="tiny" :bordered="false" round class="app-ver">{{ a.version }}</NTag>
            <NTag v-if="a.file_sharing" size="tiny" type="info" :bordered="false" round>{{ t("apps.fileSharing") }}</NTag>
          </div>
          <div class="app-bundle" :title="a.bundle_id">{{ a.bundle_id }}</div>
        </div>
        <div class="app-acts">
          <NTooltip trigger="hover">
            <template #trigger>
              <NButton size="tiny" type="primary" secondary @click="launch(a.bundle_id)">
                <template #icon><Play :size="12" /></template>
              </NButton>
            </template>
            {{ t("apps.launch") }}
          </NTooltip>
          <NTooltip trigger="hover">
            <template #trigger>
              <NButton
                size="tiny"
                type="error"
                secondary
                :loading="busy === a.bundle_id"
                @click="uninstall(a)"
              >
                <template #icon><Trash2 :size="12" /></template>
              </NButton>
            </template>
            {{ t("apps.uninstall") }}
          </NTooltip>
        </div>
      </div>

      <div v-if="!filteredApps.length && !loading" class="apps-empty">
        <NEmpty size="small" :description="apps.length ? t('logs.noMatch') : t('apps.none')" />
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { NAlert, NButton, NEmpty, NInput, NTag, NTooltip } from "naive-ui";
import { Play, RefreshCw, Search, Trash2, Upload } from "lucide-vue-next";
import { appsApi } from "../api/apps";
import { useControl } from "../composables/useControl";
import { useUiI18n } from "../composables/useUiI18n";
import { useConfirm } from "../composables/useConfirm";
import { useToast } from "../composables/useToast";

const props = defineProps({ udid: { type: String, required: true } });
const { t } = useUiI18n();
const { ask } = useConfirm();
const { push: toast } = useToast();
const { launch: launchApp, error: ctrlError } = useControl(props.udid);

const apps = ref([]);
const query = ref("");
const loading = ref(false);
const installing = ref(false);
const busy = ref("");
const error = ref("");
const fileInput = ref(null);

const filteredApps = computed(() => {
  const q = query.value.trim().toLowerCase();
  if (!q) return apps.value;
  return apps.value.filter(
    (a) =>
      (a.name || "").toLowerCase().includes(q) ||
      (a.bundle_id || "").toLowerCase().includes(q),
  );
});

async function refresh() {
  loading.value = true;
  error.value = "";
  try {
    const d = await appsApi.list(props.udid);
    apps.value = (d.apps || []).sort((a, b) => (a.name || "").localeCompare(b.name || ""));
  } catch (e) {
    error.value = e.message;
  } finally {
    loading.value = false;
  }
}

async function launch(bundleId) {
  error.value = "";
  if (await launchApp(bundleId)) {
    toast(t("toast.launched"));
  } else if (ctrlError.value) {
    error.value = ctrlError.value;
  }
}

async function uninstall(a) {
  if (!(await ask(t("apps.confirmUninstall", { name: a.name, bundle: a.bundle_id })))) return;
  busy.value = a.bundle_id;
  error.value = "";
  try {
    await appsApi.uninstall(props.udid, a.bundle_id);
    apps.value = apps.value.filter((x) => x.bundle_id !== a.bundle_id);
  } catch (e) {
    error.value = e.message;
  } finally {
    busy.value = "";
  }
}

async function onPick(ev) {
  const file = ev.target.files?.[0];
  ev.target.value = "";
  if (!file) return;
  installing.value = true;
  error.value = "";
  try {
    await appsApi.install(props.udid, file);
    await refresh();
  } catch (e) {
    error.value = e.message;
  } finally {
    installing.value = false;
  }
}

watch(() => props.udid, refresh);
onMounted(refresh);
</script>

<style scoped>
.apps-pane {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.apps-toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
}
.apps-meta-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  color: var(--muted);
  padding: 0 2px;
  flex: 0 0 auto;
}
.apps-count {
  font-family: ui-monospace, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}
.apps-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-right: 2px;
}
.app-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 9px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  transition: border-color 0.15s ease, background 0.15s ease;
}
.app-item:hover {
  border-color: var(--border-strong);
}
.app-meta {
  min-width: 0;
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.app-title-row {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}
.app-name {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-strong);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.app-ver {
  flex: 0 0 auto;
  font-family: ui-monospace, Consolas, monospace;
}
.app-bundle {
  font-size: 11px;
  color: var(--muted);
  font-family: ui-monospace, Consolas, monospace;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.app-acts {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: 0 0 auto;
}
.apps-empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px 0;
}
</style>
