/**
 * utils/dom.js
 * 
 * DOM utility functions extracted from the monolithic index.html script.
 * Provides centralized DOM helpers for use by all components.
 */

// Safe element selector
function $(selector, root = document) {
  if (typeof selector === 'string') {
    const el = root.querySelector(selector);
    if (!el) {
      console.warn(`DOM element not found: ${selector}`);
    }
    return el;
  }
  return selector;
}

// Create element helper
function ce(tag, cls) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  return e;
}

// Safe multiple selector
function $$(selector, root = document) {
  if (typeof selector === 'string') {
    return Array.from(root.querySelectorAll(selector));
  }
  return [];
}

// Escape text before interpolating it into an HTML string.
function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// Toggle element visibility
function toggleElement(elementId, show) {
  const el = $(elementId);
  if (!el) return;
  if (show === undefined) {
    el.style.display = el.style.display === 'none' ? 'block' : 'none';
  } else {
    el.style.display = show ? 'block' : 'none';
  }
}

// Add class to element if not present
function addClass(elementId, className) {
  const el = $(elementId);
  if (!el) return;
  if (el.classList.contains(className)) return;
  el.classList.add(className);
}

// Remove class from element if present
function removeClass(elementId, className) {
  const el = $(elementId);
  if (!el) return;
  if (!el.classList.contains(className)) return;
  el.classList.remove(className);
}

// Toggle class on element
function toggleClass(elementId, className) {
  const el = $(elementId);
  if (!el) return;
  el.classList.toggle(className);
}

// Set element text content (safe HTML escaping)
function setText(elementId, text) {
  const el = $(elementId);
  if (!el) return;
  el.textContent = text;
}

// Set element innerHTML
function setHtml(elementId, html) {
  const el = $(elementId);
  if (!el) return;
  el.innerHTML = html;
}

// Check if element has class
function hasClass(elementId, className) {
  const el = $(elementId);
  if (!el) return false;
  return el.classList.contains(className);
}

// Show element
function show(elementId) {
  toggleElement(elementId, true);
}

// Hide element
function hide(elementId) {
  toggleElement(elementId, false);
}

// Add event listener (cross-browser friendly)
function on(elementId, event, handler, options) {
  const el = $(elementId);
  if (!el) return;
  el.addEventListener(event, handler, options || false);
}

// Remove event listener
function off(elementId, event, handler) {
  const el = $(elementId);
  if (!el) return;
  el.removeEventListener(event, handler);
}

// Find element by attribute
function findByAttr(attr, value, root = document) {
  return root.querySelector(`[${attr}="${value}"]`);
}

// Get all elements by tag name
function getTags(tagName, root = document) {
  return root.getElementsByTagName(tagName);
}

// Convert NodeList to Array
function nodelistToArray(nodelist) {
  return Array.from(nodelist);
}

// Parse JSON from element data attribute
function parseJsonAttr(elementId, attrName) {
  const el = $(elementId);
  if (!el) return null;
  const data = el.getAttribute(attrName);
  if (!data) return null;
  try {
    return JSON.parse(data);
  } catch (e) {
    console.error(`Failed to parse JSON from ${attrName}:`, e);
    return null;
  }
}

// Debounce function (for search input, window resize, etc.)
function debounce(func, wait, immediate) {
  let timeout;
  return function executedFunction(...args) {
    const later = function () {
      timeout = null;
      if (!immediate) func.apply(this, args);
    };
    const callNow = immediate && !timeout;
    clearTimeout(timeout);
    timeout = setTimeout(later, wait);
    if (callNow) func.apply(this, args);
  };
}

// Wait for DOM content loaded
function onDomReady(callback) {
  if (document.readyState === 'interactive' || document.readyState === 'complete') {
    callback();
  } else {
    document.addEventListener('DOMContentLoaded', callback);
  }
}

export {
  $,
  $$,
  ce,
  escapeHtml,
  toggleElement,
  addClass,
  removeClass,
  toggleClass,
  setText,
  setHtml,
  hasClass,
  show,
  hide,
  on,
  off,
  findByAttr,
  getTags,
  nodelistToArray,
  parseJsonAttr,
  debounce,
  onDomReady,
};