<template>
  <NConfigProvider :theme="naiveTheme" :theme-overrides="naiveOverrides">
    <LoginView v-if="auth.state.ready && !auth.state.user" />

    <div v-else-if="auth.state.ready && auth.state.user" class="cloud-shell">
      <!-- Unified 52px Cloud Device Farm Topbar -->
      <header class="cloud-topbar">
        <div class="cloud-topbar-left">
          <div class="cloud-brand" @click="activeNav = 'devices'">
            <img src="/logo.svg" alt="" width="24" height="24" />
            <span class="cloud-brand-name">{{ t("app.name") }}</span>
          </div>

          <span class="topbar-sep" />

          <nav class="cloud-nav" aria-label="primary">
            <button
              type="button"
              class="cloud-nav-btn"
              :class="{ active: activeNav === 'devices' && viewMode === 'single' }"
              @click="activeNav = 'devices'; viewMode = 'single'"
            >
              <Smartphone :size="14" />
              <span>{{ t("viewMode.single") }}</span>
            </button>
            <button
              type="button"
              class="cloud-nav-btn"
              :class="{ active: activeNav === 'devices' && viewMode === 'grid' }"
              @click="activeNav = 'devices'; viewMode = 'grid'"
            >
              <LayoutGrid :size="14" />
              <span>{{ t("viewMode.grid") }}</span>
            </button>
            <button
              v-if="auth.isAdmin.value"
              type="button"
              class="cloud-nav-btn"
              :class="{ active: activeNav === 'admin' }"
              @click="activeNav = 'admin'"
            >
              <ShieldCheck :size="14" />
              <span>{{ t("app.admin") }}</span>
            </button>
            <button
              type="button"
              class="cloud-nav-btn"
              :class="{ active: activeNav === 'settings' }"
              @click="activeNav = 'settings'"
            >
              <Settings :size="14" />
              <span>{{ t("nav.settings") }}</span>
            </button>
          </nav>
        </div>

        <div class="cloud-topbar-right">
          <NButton
            v-if="activeNav === 'devices' && viewMode === 'grid'"
            size="small"
            quaternary
            :loading="devicesLoading"
            @click="refreshDevices(true)"
          >
            <template #icon><RefreshCw :size="14" /></template>
            {{ t("devices.refresh") }}
          </NButton>

          <NTag
            size="small"
            round
            :bordered="false"
            :type="auth.isAdmin.value ? 'warning' : 'success'"
            :title="auth.state.user.username"
          >
            {{ auth.state.user.username }} · {{ roleLabel }}
          </NTag>

          <LanguageSwitcher />
          <ThemeToggle />

          <NTooltip trigger="hover">
            <template #trigger>
              <NButton size="small" quaternary circle :aria-label="t('app.logout')" @click="doLogout">
                <template #icon><LogOut :size="15" /></template>
              </NButton>
            </template>
            {{ t("app.logout") }}
          </NTooltip>
        </div>
      </header>

      <!-- Main Workspace Area -->
      <main class="cloud-body">
        <div v-if="activeNav === 'admin' && auth.isAdmin.value" class="cloud-page">
          <AdminPanel @close="activeNav = 'devices'" />
        </div>

        <div v-else-if="activeNav === 'settings'" class="cloud-page">
          <SettingsView @logout="doLogout" />
        </div>

        <template v-else>
          <div v-if="viewMode === 'single'" class="cloud-workbench">
            <DeviceSidebar
              :devices="devices"
              :current="stageUdid"
              :loading="devicesLoading"
              @select="focusDevice"
              @refresh="refreshDevices(true)"
            />
            <div class="cloud-workbench-main">
              <DeviceDetailView
                v-if="stageUdid"
                :key="stageUdid"
                :udid="stageUdid"
                :auto-connect="!!selectedUdid"
                @back="viewMode = 'grid'"
                @select="focusDevice"
              />
              <div v-else class="cloud-empty">
                <NEmpty :description="t('devices.none')">
                  <template #extra>
                    <NButton size="small" type="primary" :loading="devicesLoading" @click="refreshDevices(true)">
                      {{ t("devices.refresh") }}
                    </NButton>
                  </template>
                </NEmpty>
              </div>
            </div>
          </div>

          <div v-else class="cloud-page">
            <DeviceMatrix :devices="devices" @open="openDevice" />
          </div>
        </template>
      </main>
    </div>

    <Toasts />
    <ConfirmDialog />
  </NConfigProvider>
</template>

<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { NButton, NConfigProvider, NEmpty, NTag, NTooltip } from "naive-ui";
import { LayoutGrid, LogOut, RefreshCw, Settings, ShieldCheck, Smartphone } from "lucide-vue-next";
import DeviceDetailView from "./views/DeviceDetailView.vue";
import SettingsView from "./views/SettingsView.vue";
import DeviceSidebar from "./components/DeviceSidebar.vue";
import LoginView from "./components/LoginView.vue";
import AdminPanel from "./components/AdminPanel.vue";
import DeviceMatrix from "./components/DeviceMatrix.vue";
import ThemeToggle from "./components/ThemeToggle.vue";
import LanguageSwitcher from "./components/LanguageSwitcher.vue";
import Toasts from "./components/Toasts.vue";
import ConfirmDialog from "./components/ConfirmDialog.vue";
import { useAuth } from "./composables/useAuth";
import { useReservations } from "./composables/useReservations";
import { useDevices } from "./composables/useDevices";
import { useTheme } from "./composables/useTheme";
import { useUiI18n } from "./composables/useUiI18n";
import { getNaiveOverrides, getNaiveTheme } from "./theme/naiveTheme";

const auth = useAuth();
const { t } = useUiI18n();
const { theme } = useTheme();
const naiveTheme = computed(() => getNaiveTheme(theme.value));
const naiveOverrides = computed(() => getNaiveOverrides(theme.value));

const { fetchReservations } = useReservations();
const { devices, loading: devicesLoading, refresh: refreshDevices, checkHealth } = useDevices();

const VIEW_MODES = ["single", "grid"];
const VIEW_KEY = "ios-remote-viewmode";
const _savedView = (() => { try { return localStorage.getItem(VIEW_KEY); } catch { return null; } })();
const _migrated = _savedView === "matrix" ? "grid" : _savedView;
const viewMode = ref(VIEW_MODES.includes(_migrated) ? _migrated : "single");
watch(viewMode, (v) => { try { localStorage.setItem(VIEW_KEY, v); } catch { /* ignore */ } });

const selectedUdid = ref("");
const stageUdid = computed(() => {
  if (selectedUdid.value && devices.value.some((d) => d.udid === selectedUdid.value)) {
    return selectedUdid.value;
  }
  return devices.value[0]?.udid || "";
});
const activeNav = ref("devices");

const ROLE_KEY = { user: "user", admin: "admin", super_admin: "superAdmin" };
const roleLabel = computed(() => t("roles." + (ROLE_KEY[auth.state.user?.role] || "user")));

function openDevice(udid) {
  selectedUdid.value = udid;
  viewMode.value = "single";
}
function focusDevice(udid) {
  selectedUdid.value = udid;
}

async function doLogout() {
  await auth.logout();
  selectedUdid.value = "";
  activeNav.value = "devices";
}

function loadAppData() {
  checkHealth();
  refreshDevices(true);
  fetchReservations();
}

onMounted(async () => {
  await auth.checkAuth();
  if (auth.state.user) loadAppData();
});
watch(() => auth.state.user, (u) => { if (u) loadAppData(); });
</script>

<style scoped>
.cloud-shell {
  display: flex;
  flex-direction: column;
  height: 100vh;
  overflow: hidden;
  background: var(--bg);
}
.cloud-topbar {
  height: 50px;
  flex: 0 0 50px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 0 16px;
  background: var(--panel-solid);
  border-bottom: 1px solid var(--border);
  z-index: 30;
}
.cloud-topbar-left,
.cloud-topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.cloud-brand {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  user-select: none;
}
.cloud-brand img { border-radius: 6px; }
.cloud-brand-name {
  font-size: 13.5px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-strong);
  white-space: nowrap;
}
.cloud-nav {
  display: flex;
  align-items: center;
  gap: 3px;
}
.cloud-nav-btn {
  min-height: 30px;
  padding: 4px 11px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--muted);
  font-size: 12.5px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.cloud-nav-btn:hover {
  color: var(--text-strong);
  background: var(--surface-2);
  border-color: transparent;
}
.cloud-nav-btn.active {
  color: var(--primary);
  background: var(--primary-soft);
  border-color: transparent;
  font-weight: 600;
}
.cloud-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.cloud-workbench {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}
.cloud-workbench-main {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.cloud-page {
  flex: 1;
  overflow-y: auto;
  padding: 20px 24px 36px;
}
.cloud-empty {
  flex: 1;
  display: grid;
  place-items: center;
}
.settings-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 0;
  border-bottom: 1px solid var(--border);
}
.settings-row:last-child { border-bottom: none; }

@media (max-width: 1024px) {
  .cloud-shell { height: auto; min-height: 100vh; overflow: visible; }
  .cloud-body, .cloud-workbench { overflow: visible; flex-direction: column; }
}
@media (max-width: 720px) {
  .cloud-topbar { height: auto; flex-wrap: wrap; padding: 8px 12px; }
  .cloud-brand-name { display: none; }
}
</style>
