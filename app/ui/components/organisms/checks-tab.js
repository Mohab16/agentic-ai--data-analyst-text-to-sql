/**
 * components/organisms/checks-tab.js
 *
 * Checks tab — the planned investigation steps. Each check shows its number,
 * the question it answers, the intended method, and any dimensions.
 *
 * Plan-derived text is escaped before it reaches the DOM.
 */

import { $, escapeHtml } from '../../utils/dom.js';

function emptyStateHtml() {
  return `
    <div class="wb-empty-state">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
        <polyline points="9 11 12 14 22 4"/>
      </svg>
      <p>No checks planned</p>
    </div>
  `;
}

/**
 * Render a single check item.
 *
 * @param {Object} check - `{ id, question, method, dimensions }`
 * @param {number} index - zero-based index
 * @returns {string}
 */
function renderCheckItem(check, index) {
  const dimensions = Array.isArray(check.dimensions) ? check.dimensions : [];
  const dimsHtml = dimensions.length
    ? `<div class="wb-check-dims">${dimensions
        .map((dim) => `<span class="wb-chip">${escapeHtml(dim)}</span>`)
        .join('')}</div>`
    : '';

  return `
    <div class="wb-check-item">
      <span class="wb-check-num">${index + 1}</span>
      <div class="wb-check-content">
        <p class="wb-check-question">${escapeHtml(check.question)}</p>
        <p class="wb-check-method">${escapeHtml(check.method)}</p>
        ${dimsHtml}
      </div>
    </div>
  `;
}

/**
 * Render the Checks tab.
 *
 * @param {Array} planChecks - check objects from the plan
 * @returns {string} the rendered HTML
 */
function renderChecksTab(planChecks) {
  const list = $('#plan-checks-list');

  if (!planChecks || !planChecks.length) {
    if (list) list.innerHTML = emptyStateHtml();
    return '';
  }

  const html = planChecks.map((check, index) => renderCheckItem(check, index)).join('');
  if (list) list.innerHTML = html;
  return html;
}

/**
 * Initialize the Checks tab.
 */
function initChecksTab() {
  // No interactive elements at the organism level.
}

/**
 * Update the Checks tab with new plan data.
 */
function updateChecksTab(planChecks, planData) {
  return renderChecksTab(planChecks, planData);
}

export { renderChecksTab, initChecksTab, updateChecksTab, renderCheckItem };
