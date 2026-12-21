<template>
  <div class="resv-wrap" :class="{ compact }">
    <template v-if="!res">
      <NTag size="small" round :bordered="false" type="success">{{ t("reservation.free") }}</NTag>
      <NSelect
        v-model:value="minutes"
        size="small"
        :options="durationOptions"
        :style="compact ? 'width: 96px' : 'flex: 1; min-width: 96px'"
      />
      <NButton size="small" type="primary" :loading="busy" @click="doClaim">
        {{ t("reservation.reserve") }}
      </NButton>
    </template>

    <template v-else-if="res.is_mine">
      <NTag size="small" round :bordered="false" type="info">
        {{ t("reservation.yours") }} · {{ countdown }}
      </NTag>
      <NSelect
        v-model:value="minutes"
        size="small"
        :options="durationOptions"
        :style="compact ? 'width: 92px' : 'flex: 1; min-width: 92px'"
      />
      <NButton size="small" secondary :loading="busy" @click="doClaim">
        {{ t("reservation.extend") }}
      </NButton>
      <NButton size="small" type="error" secondary :loading="busy" @click="doRelease">
        {{ t("reservation.release") }}
      </NButton>
    </template>

    <template v-else>
      <NTag size="small" round :bordered="false" type="warning">
        {{ res.username }} · {{ countdown }}
      </NTag>
      <NButton v-if="isAdmin" size="small" type="error" secondary :loading="busy" @click="doRelease">
        {{ t("reservation.forceRelease") }}
      </NButton>
    </template>

    <span v-if="error" class="resv-err">{{ error }}</span>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from "vue";
import { NButton, NSelect, NTag } from "naive-ui";
import { useReservations } from "../composables/useReservations";
import { useAuth } from "../composables/useAuth";
import { useUiI18n } from "../composables/useUiI18n";
import { useToast } from "../composables/useToast";

const props = defineProps({
  udid: { type: String, required: true },
  compact: { type: Boolean, default: false },
});
const { state, get, claim, release } = useReservations();
const { isAdmin } = useAuth();
const { t } = useUiI18n();
const { push: toast } = useToast();

const busy = ref(false);
const error = ref("");
const now = ref(Date.now());
let timer = null;

const minutes = ref(state.defaultMinutes || 60);
function fmtDuration(m) {
  return m % 60 === 0 ? `${m / 60} ${t("reservation.hours")}` : `${m} ${t("reservation.minutes")}`;
}
const durationOptions = computed(() => {
  const opts = [15, 30, 60, 120, 240].filter((m) => m <= (state.maxMinutes || 240));
  return (opts.length ? opts : [state.maxMinutes || 240]).map((m) => ({ value: m, label: fmtDuration(m) }));
});

const res = computed(() => get(props.udid));

const countdown = computed(() => {
  if (!res.value) return "";
  const exp = new Date(String(res.value.expires_at).replace(" ", "T")).getTime();
  let s = Math.max(0, Math.floor((exp - now.value) / 1000));
  const m = Math.floor(s / 60);
  s = s % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
});

async function doClaim() {
  busy.value = true;
  error.value = "";
  const wasReserved = !!res.value;
  try {
    await claim(props.udid, minutes.value);
    toast(t(wasReserved ? "toast.extended" : "toast.reserved"));
  } catch (e) {
    error.value = e.message;
  } finally {
    busy.value = false;
  }
}
async function doRelease() {
  busy.value = true;
  error.value = "";
  try {
    await release(props.udid);
    toast(t("toast.released"));
  } catch (e) {
    error.value = e.message;
  } finally {
    busy.value = false;
  }
}

onMounted(() => { timer = setInterval(() => { now.value = Date.now(); }, 1000); });
onUnmounted(() => clearInterval(timer));
</script>

<style scoped>
.resv-wrap {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.resv-wrap.compact {
  flex-wrap: nowrap;
}
.resv-err {
  font-size: 11.5px;
  color: var(--danger);
}
</style>
