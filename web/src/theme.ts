// Light, dark or follow the system. An explicit choice is stored and set as data-theme on <html>;
// "system" removes both, so the prefers-color-scheme block in hearthly.css decides.
export type Theme = "light" | "dark" | "system";

const KEY = "spot-on-theme";

export function getTheme(): Theme {
  try {
    const stored = localStorage.getItem(KEY);
    return stored === "light" || stored === "dark" ? stored : "system";
  } catch {
    return "system"; // storage blocked (private mode, sandboxed frame)
  }
}

export function setTheme(theme: Theme): void {
  const root = document.documentElement;
  if (theme === "system") delete root.dataset.theme;
  else root.dataset.theme = theme;
  try {
    if (theme === "system") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, theme);
  } catch {
    // storage blocked: the choice still applies to this page
  }
}
