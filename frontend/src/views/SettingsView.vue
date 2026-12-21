<template>
  <div class="settings-page">
    <div class="settings-header">
      <h2 class="settings-title">{{ t("settings.title") }}</h2>
      <NButton size="small" secondary :loading="healthLoading" @click="loadHealth">
        <template #icon><RefreshCw :size="13" /></template>
        {{ t("settings.refresh") }}
      </NButton>
    </div>

    <div class="settings-grid">
      <!-- 1. Preferences & Account -->
      <NCard size="small">
        <template #header>
          <span class="card-head"><Sliders :size="14" />{{ t("settings.prefs") }}</span>
        </template>

        <div class="s-row">
          <span class="s-k">{{ t("settings.theme") }}</span>
          <ThemeToggle :labeled="true" />
        </div>

        <div class="s-row">
          <span class="s-k">{{ t("settings.language") }}</span>
          <LanguageSwitcher />
        </div>

        <div class="s-row">
          <span class="s-k">{{ t("settings.defaultPanel") }}</span>
          <NSwitch v-model:value="defaultPanelOpen" size="small" />
        </div>

        <div class="s-row">
          <span class="s-k">{{ t("settings.account") }}</span>
          <div class="s-tags">
            <span class="s-mono">{{ auth.state.user?.username || "-" }}</span>
            <NTag size="small" :bordered="false" round :type="auth.isAdmin.value ? 'warning' : 'success'">
              {{ auth.isAdmin.value ? t("roles.admin") : t("roles.user") }}
            </NTag>
          </div>
        </div>

        <div class="s-row last">
          <NButton size="small" secondary type="warning" @click="resetLocalPrefs">
            <template #icon><RotateCcw :size="13" /></template>
            {{ t("settings.resetPrefs") }}
          </NButton>
          <NButton size="small" secondary type="error" @click="$emit('logout')">
            <template #icon><LogOut :size="13" /></template>
            {{ t("app.logout") }}
          </NButton>
        </div>
      </NCard>

      <!-- 2. Runtime & Browser Status -->
      <NCard size="small">
        <template #header>
          <span class="card-head"><Server :size="14" />{{ t("settings.runtime") }}</span>
        </template>

        <NAlert v-if="healthErr" type="error" :bordered="false" style="margin-bottom: 8px; padding: 6px 10px">
          {{ healthErr }}
        </NAlert>

        <div class="s-row">
          <span class="s-k">{{ t("settings.env") }}</span>
          <span class="s-mono">{{ health ? `${health.host_os} · Python ${health.python}` : "-" }}</span>
        </div>

        <div class="s-row">
          <span class="s-k">{{ t("settings.controlMode") }}</span>
          <NTag size="small" :bordered="false" round type="info">{{ health?.control_mode || "auto" }}</NTag>
        </div>

        <div class="s-row">
          <span class="s-k">{{ t("settings.secureContext") }}</span>
          <NTag size="small" :bordered="false" round :type="isSecure ? 'success' : 'warning'">
            {{ isSecure ? t("settings.secure") : t("settings.insecure") }}
          </NTag>
        </div>

        <div class="s-row">
          <span class="s-k">{{ t("settings.hevc") }}</span>
          <NTag size="small" :bordered="false" round :type="hevcReady ? 'success' : 'warning'">
            {{ hevcReady ? t("settings.supported") : t("settings.unsupported") }}
          </NTag>
        </div>

        <div class="s-row">
          <span class="s-k">{{ t("settings.webrtc") }} / {{ t("settings.audio") }}</span>
          <div class="s-tags">
            <NTag size="small" :bordered="false" round :type="health?.webrtc_enabled ? 'success' : 'default'">
              WebRTC {{ health?.webrtc_enabled ? t("settings.on") : t("settings.off") }}
            </NTag>
            <NTag size="small" :bordered="false" round :type="health?.audio_enabled ? 'success' : 'default'">
              {{ t("settings.audio") }} {{ health?.audio_enabled ? t("settings.on") : t("settings.off") }}
            </NTag>
          </div>
        </div>

        <div class="s-row last">
          <span class="s-k">{{ t("settings.about") }}</span>
          <span class="s-mono">{{ t("app.name") }} · MIT</span>
        </div>
      </NCard>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { NAlert, NButton, NCard, NSwitch, NTag } from "naive-ui";
import { LogOut, RefreshCw, RotateCcw, Server, Sliders } from "lucide-vue-next";
import ThemeToggle from "../components/ThemeToggle.vue";
import LanguageSwitcher from "../components/LanguageSwitcher.vue";
import { http } from "../api/http";
import { useAuth } from "../composables/useAuth";
import { useToast } from "../composables/useToast";
import { useUiI18n } from "../composables/useUiI18n";

defineEmits(["logout"]);

const { t } = useUiI18n();
const auth = useAuth();
const { push: toast } = useToast();

const PANEL_PREF_KEY = "ios-remote-default-panel";
const defaultPanelOpen = ref(localStorage.getItem(PANEL_PREF_KEY) !== "0");
watch(defaultPanelOpen, (val) => {
  try {
    localStorage.setItem(PANEL_PREF_KEY, val ? "1" : "0");
  } catch { /* ignore */ }
});

function resetLocalPrefs() {
  try {
    localStorage.removeItem("ios-remote-log-prefs");
    localStorage.removeItem(PANEL_PREF_KEY);
  } catch { /* ignore */ }
  defaultPanelOpen.value = true;
  toast(t("settings.prefsReset"));
}

const health = ref(null);
const healthLoading = ref(false);
const healthErr = ref("");
const isSecure = !!window.isSecureContext;
const hevcSupported = ref(false);

const hevcReady = computed(() => !!health.value?.hevc_available && hevcSupported.value);

async function loadHealth() {
  healthLoading.value = true;
  healthErr.value = "";
  try {
    health.value = await http.get("/api/health");
  } catch (e) {
    healthErr.value = e.message || t("errors.network");
  } finally {
    healthLoading.value = false;
  }
}

async function probeHevc() {
  if (typeof window.VideoDecoder === "undefined") {
    hevcSupported.value = false;
    return;
  }
  try {
    const res = await window.VideoDecoder.isConfigSupported({ codec: "hvc1.1.6.L93.B0" });
    hevcSupported.value = !!res?.supported;
  } catch {
    hevcSupported.value = false;
  }
}

onMounted(() => {
  loadHealth();
  probeHevc();
});
</script>

<style scoped>
.settings-page {
  max-width: 820px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.settings-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.settings-title {
  margin: 0;
  font-size: 17px;
  font-weight: 700;
  color: var(--text-strong);
}
.settings-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 14px;
}
.card-head {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
}
.s-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 0;
  border-bottom: 1px solid var(--border);
}
.s-row.last {
  border-bottom: none;
  padding-bottom: 2px;
}
.s-k {
  font-size: 12.5px;
  color: var(--muted);
}
.s-mono {
  font-size: 12px;
  font-family: ui-monospace, Consolas, monospace;
  color: var(--text-strong);
}
.s-tags {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
</style>
