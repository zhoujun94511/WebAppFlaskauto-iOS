<template>
  <section class="qa-group">
    <div class="qa-head">
      <Accessibility :size="14" />
      <span>{{ t("quick.accessibility") }}</span>
    </div>
    <div class="qa-grid">
      <NButton size="small" secondary @click="toggleA11y('assistivetouch')">{{ t("quick.assistiveTouch") }}</NButton>
      <NButton size="small" secondary @click="toggleA11y('voiceover')">{{ t("quick.voiceOver") }}</NButton>
      <NButton size="small" secondary @click="toggleA11y('zoom')">{{ t("quick.zoom") }}</NButton>
    </div>
  </section>
</template>

<script setup>
import { NButton } from "naive-ui";
import { Accessibility } from "lucide-vue-next";
import { useControl } from "../composables/useControl";
import { useUiI18n } from "../composables/useUiI18n";
import { useToast } from "../composables/useToast";

const props = defineProps({ udid: { type: String, required: true } });
const { t } = useUiI18n();
const ctrl = useControl(props.udid);
const { push: toast } = useToast();

const A11Y_LABEL = {
  assistivetouch: "quick.assistiveTouch",
  voiceover: "quick.voiceOver",
  zoom: "quick.zoom",
};
async function toggleA11y(feature) {
  const r = await ctrl.accessibility(feature, "toggle");
  if (r) toast(`${t(A11Y_LABEL[feature])} · ${r.enabled ? t("quick.on") : t("quick.off")}`);
}
</script>

<style scoped>
.qa-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 11px 12px;
  border-radius: 10px;
  background: var(--surface-2);
  border: 1px solid var(--border);
}
.qa-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-strong);
}
.qa-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 6px;
}
</style>
