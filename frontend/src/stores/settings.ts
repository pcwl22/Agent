import { defineStore } from "pinia";
import { ref } from "vue";
import type { ReviewPerspective, ThemeMode } from "@/types";
import { normalizeReviewPerspective } from "@/utils/labels";

const API_BASE_KEY = "contract-agent-api-base";
const PERSPECTIVE_KEY = "contract-agent-review-perspective";
const THEME_KEY = "contract-agent-theme-mode";
const SIDEBAR_KEY = "contract-agent-sidebar-collapsed";

function safeStorageGet(key: string): string | null {
  if (typeof localStorage === "undefined") return null;
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function safeStorageSet(key: string, value: string): void {
  if (typeof localStorage === "undefined") return;
  try {
    localStorage.setItem(key, value);
  } catch {
    // Ignore quota or restricted storage environments.
  }
}

export const useSettingsStore = defineStore("settings", () => {
  const apiBase = ref<string>(safeStorageGet(API_BASE_KEY) || import.meta.env.VITE_API_BASE || "/api");
  const themeMode = ref<ThemeMode>(safeStorageGet(THEME_KEY) === "dark" ? "dark" : "light");
  const reviewPerspective = ref<ReviewPerspective>(
    normalizeReviewPerspective(safeStorageGet(PERSPECTIVE_KEY)),
  );
  const sidebarCollapsed = ref<boolean>(safeStorageGet(SIDEBAR_KEY) === "true");

  function applyTheme(mode: ThemeMode = themeMode.value): void {
    if (typeof document === "undefined") return;
    if (mode === "dark") {
      document.documentElement.setAttribute("theme-mode", "dark");
    } else {
      document.documentElement.removeAttribute("theme-mode");
    }
  }

  function setThemeMode(mode: ThemeMode): void {
    themeMode.value = mode;
    safeStorageSet(THEME_KEY, mode);
    applyTheme(mode);
  }

  function toggleTheme(): ThemeMode {
    const next: ThemeMode = themeMode.value === "dark" ? "light" : "dark";
    setThemeMode(next);
    return next;
  }

  function setApiBase(nextBase: string): void {
    apiBase.value = nextBase.trim() || "/api";
  }

  function setReviewPerspective(next: ReviewPerspective): void {
    reviewPerspective.value = normalizeReviewPerspective(next);
    safeStorageSet(PERSPECTIVE_KEY, reviewPerspective.value);
  }

  function toggleSidebar(): void {
    sidebarCollapsed.value = !sidebarCollapsed.value;
    safeStorageSet(SIDEBAR_KEY, String(sidebarCollapsed.value));
  }

  function persistAll(): void {
    safeStorageSet(API_BASE_KEY, apiBase.value);
    safeStorageSet(PERSPECTIVE_KEY, reviewPerspective.value);
    safeStorageSet(THEME_KEY, themeMode.value);
  }

  return {
    apiBase,
    themeMode,
    reviewPerspective,
    sidebarCollapsed,
    applyTheme,
    setThemeMode,
    toggleTheme,
    setApiBase,
    setReviewPerspective,
    toggleSidebar,
    persistAll,
  };
});
