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

const ORDER: Theme[] = ["system", "light", "dark"];
const LABEL: Record<Theme, string> = { system: "System", light: "Light", dark: "Dark" };

/** The footer button: each press moves system → light → dark → system. */
export function themeToggle(): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "theme-toggle";
  button.dataset.testid = "theme-toggle";
  let theme = getTheme();
  const draw = () => {
    button.textContent = `Theme: ${LABEL[theme]}`;
    button.setAttribute("aria-label", `Colour theme: ${LABEL[theme]}. Press to change.`);
  };
  button.addEventListener("click", () => {
    theme = ORDER[(ORDER.indexOf(theme) + 1) % ORDER.length];
    setTheme(theme);
    draw();
  });
  draw();
  return button;
}
