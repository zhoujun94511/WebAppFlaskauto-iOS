<template>
  <NDropdown
    trigger="click"
    :options="options"
    :value="locale"
    @select="setLocale"
  >
    <NButton size="small" quaternary :title="t('preferences.language')">
      <template #icon>
        <Globe :size="15" />
      </template>
      <span>{{ currentLabel }}</span>
      <ChevronDown :size="13" style="margin-left: 2px; opacity: 0.7" />
    </NButton>
  </NDropdown>
</template>

<script setup>
import { computed } from "vue";
import { NButton, NDropdown } from "naive-ui";
import { ChevronDown, Globe } from "lucide-vue-next";
import { useUiI18n } from "../composables/useUiI18n";

const { locale, availableLocales, setLocale, t } = useUiI18n();
const NATIVE = { en: "English", "zh-CN": "简体中文", "zh-TW": "繁體中文" };
const currentLabel = computed(() => NATIVE[locale.value] || locale.value);
const options = computed(() =>
  availableLocales.map((code) => ({
    key: code,
    label: NATIVE[code] || code,
  })),
);
</script>
