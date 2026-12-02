/**
 * navigation.js
 *
 * Top-bar navigation. One delegated listener on the stable nav container;
 * the view switch itself remains in workbench.v2.js.
 */

let navigationInitialized = false;

export function initNavigation({ onViewChange } = {}) {
  if (navigationInitialized) {
    return () => {};
  }
  navigationInitialized = true;

  const nav = document.querySelector(".topbar .app-nav");
  if (!nav) {
    console.warn("[navigation] navigation container not found");
    return () => {
      navigationInitialized = false;
    };
  }

  nav.addEventListener("click", (event) => {
    const tab = event.target.closest(".nav-tab");
    if (!tab || !nav.contains(tab)) return;

    const view = tab.dataset.view;
    if (!view) return;

    event.preventDefault();
    document.querySelectorAll(".nav-tab").forEach((item) => {
      const active = item.dataset.view === view;
      item.classList.toggle("active", active);
      item.setAttribute("aria-selected", String(active));
    });

    if (typeof window.switchView === "function") {
      window.switchView(view);
    }
  });

  // Arrow-key navigation across the top-bar tabs.
  nav.addEventListener("keydown", (event) => {
    const tabs = Array.from(nav.querySelectorAll(".nav-tab"));
    const current = event.target.closest(".nav-tab");
    if (!current) return;

    const index = tabs.indexOf(current);
    let next = null;
    if (event.key === "ArrowRight") next = tabs[(index + 1) % tabs.length];
    else if (event.key === "ArrowLeft") next = tabs[(index - 1 + tabs.length) % tabs.length];
    else if (event.key === "Home") next = tabs[0];
    else if (event.key === "End") next = tabs[tabs.length - 1];

    if (next) {
      event.preventDefault();
      next.focus();
      next.click();
    }
  });

  // Keep the callback in the signature for compatibility with older callers.
  void onViewChange;

  return () => {
    navigationInitialized = false;
  };
}