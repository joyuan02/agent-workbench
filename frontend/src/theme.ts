import { useState } from "react";
export type Theme = "dark" | "light";
const storageKey = "workbench-theme";
function initialTheme(): Theme {
  try {
    return localStorage.getItem(storageKey) === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}
export function applyTheme(theme: Theme) {
  document.documentElement.dataset.theme = theme;
}
applyTheme(initialTheme());
export function useTheme() {
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    applyTheme(next);
    setTheme(next);
    try {
      localStorage.setItem(storageKey, next);
    } catch {
      /* Private browsers may disable storage. */
    }
  };
  return { theme, toggleTheme };
}
