/**
 * toast.js
 *
 * Non-blocking notifications. All user/model text is inserted with
 * `textContent`, never as HTML.
 */

const ICONS = {
  error: "#i-alert",
  warning: "#i-alert",
  success: "#i-check",
  info: "#i-info",
};

function ensureHost() {
  let host = document.getElementById("toast-host");
  if (!host) {
    host = document.createElement("div");
    host.id = "toast-host";
    host.className = "toast-host";
    host.setAttribute("aria-live", "polite");
    host.setAttribute("aria-atomic", "false");
    document.body.appendChild(host);
  }
  return host;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon icon-sm");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", name);
  svg.appendChild(use);
  return svg;
}

/**
 * Show a toast.
 *
 * @param {string} message
 * @param {{ type?: "info"|"success"|"warning"|"error", title?: string, timeout?: number }} options
 */
export function showToast(message, options = {}) {
  const { type = "info", title = "", timeout = 6000 } = options;
  const kind = ICONS[type] ? type : "info";

  const toast = document.createElement("div");
  toast.className = `toast toast-${kind}`;
  toast.setAttribute("role", kind === "error" ? "alert" : "status");

  const iconWrap = document.createElement("span");
  iconWrap.className = "toast-icon";
  iconWrap.appendChild(icon(ICONS[kind]));

  const body = document.createElement("div");
  body.className = "toast-body";
  if (title) {
    const heading = document.createElement("div");
    heading.className = "toast-title";
    heading.textContent = title;
    body.appendChild(heading);
  }
  const text = document.createElement("div");
  text.className = "toast-message";
  text.textContent = String(message ?? "");
  body.appendChild(text);

  const close = document.createElement("button");
  close.type = "button";
  close.className = "toast-close";
  close.setAttribute("aria-label", "Dismiss notification");
  close.appendChild(icon("#i-x"));

  toast.append(iconWrap, body, close);
  ensureHost().appendChild(toast);
  requestAnimationFrame(() => toast.classList.add("visible"));

  let removed = false;
  const remove = () => {
    if (removed) return;
    removed = true;
    toast.classList.remove("visible");
    window.setTimeout(() => toast.remove(), 220);
  };

  close.addEventListener("click", remove);
  if (timeout > 0) window.setTimeout(remove, timeout);
  return remove;
}