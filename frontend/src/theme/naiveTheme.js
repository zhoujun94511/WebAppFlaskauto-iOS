import { darkTheme } from "naive-ui";

export const lightThemeOverrides = {
  common: {
    fontFamily: '"Inter", "PingFang SC", "Microsoft YaHei UI", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    fontFamilyMono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
    fontSize: "13px",
    primaryColor: "#0969da",
    primaryColorHover: "#1f7ae0",
    primaryColorPressed: "#0757b5",
    primaryColorSuppl: "#1f7ae0",
    borderRadius: "7px",
    borderRadiusSmall: "5px",
    bodyColor: "#f1f4f8",
    cardColor: "#ffffff",
    modalColor: "#ffffff",
    popoverColor: "#ffffff",
    borderColor: "rgba(15, 23, 42, 0.10)",
  },
  Button: {
    heightSmall: "28px",
    heightMedium: "32px",
    fontSizeSmall: "12px",
    fontSizeMedium: "12.5px",
  },
  Input: {
    heightSmall: "28px",
    heightMedium: "32px",
    fontSizeSmall: "12px",
    fontSizeMedium: "13px",
  },
  Tabs: {
    tabFontSizeSmall: "12px",
    tabFontSizeMedium: "13px",
    tabGapSmallLine: "8px",
    tabGapSmallBar: "8px",
    tabPaddingSmallLine: "9px 4px",
    tabPaddingSmallBar: "9px 4px",
  },
};

export const darkThemeOverrides = {
  common: {
    fontFamily: '"Inter", "PingFang SC", "Microsoft YaHei UI", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    fontFamilyMono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
    fontSize: "13px",
    primaryColor: "#2f81f7",
    primaryColorHover: "#4493f8",
    primaryColorPressed: "#1f6feb",
    primaryColorSuppl: "#4493f8",
    borderRadius: "7px",
    borderRadiusSmall: "5px",
    bodyColor: "#090b10",
    cardColor: "#0f131b",
    modalColor: "#141923",
    popoverColor: "#161b26",
    borderColor: "rgba(255, 255, 255, 0.09)",
  },
  Button: {
    heightSmall: "28px",
    heightMedium: "32px",
    fontSizeSmall: "12px",
    fontSizeMedium: "12.5px",
  },
  Input: {
    heightSmall: "28px",
    heightMedium: "32px",
    fontSizeSmall: "12px",
    fontSizeMedium: "13px",
  },
  Tabs: {
    tabFontSizeSmall: "12px",
    tabFontSizeMedium: "13px",
    tabGapSmallLine: "8px",
    tabGapSmallBar: "8px",
    tabPaddingSmallLine: "9px 4px",
    tabPaddingSmallBar: "9px 4px",
  },
};

export function getNaiveTheme(mode) {
  return mode === "dark" ? darkTheme : null;
}

export function getNaiveOverrides(mode) {
  return mode === "dark" ? darkThemeOverrides : lightThemeOverrides;
}
