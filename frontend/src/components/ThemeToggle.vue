<template>
  <NTooltip trigger="hover">
    <template #trigger>
      <NButton
        size="small"
        quaternary
        :circle="!labeled"
        :aria-label="label"
        @click="toggleTheme"
      >
        <template #icon>
          <Sun v-if="theme === 'dark'" :size="15" />
          <Moon v-else :size="15" />
        </template>
        <span v-if="labeled">{{ label }}</span>
      </NButton>
    </template>
    {{ label }}
  </NTooltip>
</template>

<script setup>
import { computed } from "vue";
import { NButton, NTooltip } from "naive-ui";
import { Moon, Sun } from "lucide-vue-next";
import { useTheme } from "../composables/useTheme";
import { useUiI18n } from "../composables/useUiI18n";

defineProps({ labeled: { type: Boolean, default: false } });
const { theme, toggleTheme } = useTheme();
const { t } = useUiI18n();
const label = computed(() => (theme.value === "dark" ? t("preferences.light") : t("preferences.dark")));
</script>
