/**
 * use-theme.js
 *
 * Dark/light theme state. The initial `data-theme` is set by the boot script
 * in index.html; this module owns changes and persistence.
 */

const STORAGE_KEY = "ai-analyst-theme";
const themes = new Set(["dark", "light"]);
const subscribers = new Set();

function current() {
  const value = document.documentElement.getAttribute("data-theme");
  return themes.has(value) ? value : "dark";
}

function systemTheme() {
  if (typeof window.matchMedia !== "function") return "dark";
  return window.matchMedia("(prefers-color-scheme: light)").matches
    ? "light"
    : "dark";
}

function storedTheme() {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    return themes.has(value) ? value : null;
  } catch {
    return null;
  }
}

function apply(theme, persist = true) {
  const next = themes.has(theme) ? theme : "dark";
  document.documentElement.setAttribute("data-theme", next);
  if (persist) {
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      /* storage can be unavailable (private mode) */
    }
  }
  subscribers.forEach((callback) => callback(next));
  return next;
}

export function getTheme() {
  return current();
}

export function setTheme(theme) {
  return apply(theme);
}

export function toggleTheme() {
  return apply(current() === "dark" ? "light" : "dark");
}

export function subscribeTheme(callback) {
  subscribers.add(callback);
  callback(current());
  return () => subscribers.delete(callback);
}

export function initTheme() {
  // If the boot script ran, `data-theme` is already correct. Otherwise fall
  // back to the stored value or the OS preference.
  if (!document.documentElement.getAttribute("data-theme")) {
    apply(storedTheme() || systemTheme(), false);
  }

  const media = window.matchMedia
    ? window.matchMedia("(prefers-color-scheme: light)")
    : null;
  if (media) {
    const onChange = (event) => {
      if (!storedTheme()) {
        apply(event.matches ? "light" : "dark", false);
      }
    };
    if (typeof media.addEventListener === "function") {
      media.addEventListener("change", onChange);
    } else if (typeof media.addListener === "function") {
      media.addListener(onChange);
    }
  }

  return current();
}