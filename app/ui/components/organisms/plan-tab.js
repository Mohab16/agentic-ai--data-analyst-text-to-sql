/**
 * components/organisms/plan-tab.js
 * 
 * Plan tab organism - the Plan tab in the right column of the workbench.
 * 
 * Displays the investigation plan details extracted from the API response:
 *   - Metric definition
 *   - Timeframe (start/end/comparison/granularity)
 *   - Metric type (gross/net/both)
 *   - Answerable (yes/no)
 *   - Planned checks count
 *   - Assumptions list
 *   - Blocking gaps
 * 
 * Composed of atoms:
 *   - tag: evidence-chip (for check IDs)
 *   - (no input atoms needed for this organism)
 */

import { tagVariants } from '../atoms/tag.js';
import { $, addClass, removeClass, toggleClass, show, hide, setHtml, setText, escapeHtml, hasClass } from '../../utils/dom.js';

/**
 * Render the plan tab organism
 * 
 * @param {Object} planData - Plan data from API response
 *   - metricDefinition: string - The metric definition
 *   - timeframe: Object { start, end, comparison, granularity }
 *   - metricType: string - 'gross' | 'net' | 'both'
 *   - answerable: boolean - Whether the question is answerable
 *   - checks: Array - Array of check objects
 *   - assumptions: Array - Assumption strings
 *   - blockingGap: string | null - Blocking gap text
 * @returns {string} HTML string for the plan tab
 */
function renderPlanTab(planData) {
  if (!planData) {
    return `
      <div id="plan-metric">—</div>
      <div id="plan-timeframe">—</div>
      <div id="plan-granularity">—</div>
      <div id="plan-metric-type">—</div>
      <div id="plan-answerable">—</div>
      <div id="plan-checks">—</div>
      <ul id="plan-assumptions-list">
        <li class="wb-list-empty">No assumptions recorded</li>
      </ul>
      <div id="plan-blocking-gap-text">No blocking gaps identified</div>
    `;
  }

  const p = planData;
  const metric = escapeHtml(p.metric_definition || '—');

  // Timeframe formatting
  const tf = p.timeframe || {};
  const timeframe = tf.start && tf.end
    ? `${escapeHtml(tf.start)} to ${escapeHtml(tf.end)} (${escapeHtml(tf.comparison || 'vs previous period')})`
    : '—';
  const granularity = escapeHtml(tf.granularity || '—');
  const metricType = escapeHtml(p.metric_type || '—');

  // Answerable formatting
  const ans = p.answerable ? 'yes' : 'no';
  const answerable = ans.charAt(0).toUpperCase() + ans.slice(1);

  // Checks count
  const checks = p.checks ? p.checks.length : 0;

  // Assumptions list
  let assumptionsList = '';
  if (p.assumptions && p.assumptions.length) {
    assumptionsList = p.assumptions.map(a => `<li>${escapeHtml(a)}</li>`).join('');
  } else {
    assumptionsList = '<li class="wb-list-empty">No assumptions recorded</li>';
  }

  // Blocking gap
  const blockingGap = escapeHtml(p.blocking_gap || 'No blocking gaps identified');

  return `
    <div class="wb-plan-grid">
      <div class="wb-plan-field">
        <label class="wb-field-label">Metric Definition</label>
        <div class="wb-field-value" id="plan-metric">${metric}</div>
      </div>
      <div class="wb-plan-field">
        <label class="wb-field-label">Timeframe</label>
        <div class="wb-field-value" id="plan-timeframe">${timeframe}</div>
      </div>
      <div class="wb-plan-field">
        <label class="wb-field-label">Granularity</label>
        <div class="wb-field-value" id="plan-granularity">${granularity}</div>
      </div>
      <div class="wb-plan-field">
        <label class="wb-field-label">Metric Type</label>
        <div class="wb-field-value" id="plan-metric-type">${metricType}</div>
      </div>
      <div class="wb-plan-field">
        <label class="wb-field-label">Answerable</label>
        <div class="wb-field-value wb-status ${ans === 'yes' ? 'yes' : 'no'}">${answerable}</div>
      </div>
      <div class="wb-plan-field">
        <label class="wb-field-label">Planned Checks</label>
        <div class="wb-field-value" id="plan-checks">${checks}</div>
      </div>
    </div>

    <div class="wb-plan-section">
      <h4>Assumptions</h4>
      <ul class="wb-list" id="plan-assumptions-list">
        ${assumptionsList}
      </ul>
    </div>

    <div class="wb-plan-section">
      <h4>Blocking Gaps</h4>
      <div class="wb-gap" id="plan-blocking-gap-text">${blockingGap}</div>
    </div>
  `;
}

/**
 * Initialize the plan tab with event listeners
 * 
 * @param {Object} config - Configuration (currently no DOM-level listeners needed)
 */
function initPlanTab() {
  // Plan tab has no interactive elements at the organism level;
  // interactions are handled at the workbench page level
}

/**
 * Update a specific plan field
 * 
 * @param {string} field - Field id ('plan-metric', 'plan-timeframe', etc.)
 * @param {string} value - New value
 * @param {string} containerId - Parent container id (optional)
 */
function updatePlanField(field, value, containerId) {
  const el = $(`#${field}`);
  if (el) {
    setText(el, value);
  }
}

/**
 * Update the answerable status
 * 
 * @param {boolean} answerable - Whether the question is answerable
 * @param {string} containerId - Container id containing the answerable field
 */
function updateAnswerableStatus(answerable, containerId) {
  const ans = answerable ? 'yes' : 'no';

  const el = $(`#plan-answerable`);
  if (el) {
    el.textContent = ans.charAt(0).toUpperCase() + ans.slice(1);
    el.className = `wb-status ${ans}`;
  }
}

/**
 * Update the checks count
 * 
 * @param {number} count - Number of checks
 * @param {string} containerId - Container id (optional)
 */
function updateChecksCount(count, containerId) {
  const el = $(`#plan-checks`);
  if (el) {
    setText(el, count);
  }
}

/**
 * Update assumptions list
 * 
 * @param {Array} assumptions - Array of assumption strings
 * @param {string} containerId - Container id (optional)
 */
function updateAssumptions(assumptions, containerId) {
  const el = $(`#plan-assumptions-list`);
  if (el) {
    if (assumptions && assumptions.length) {
      el.innerHTML = assumptions.map(a => `<li>${escapeHtml(a)}</li>`).join('');
    } else {
      el.innerHTML = '<li class="wb-list-empty">No assumptions recorded</li>';
    }
  }
}

/**
 * Update blocking gap text
 * 
 * @param {string} gapText - Blocking gap text
 * @param {string} containerId - Container id (optional)
 */
function updateBlockingGap(gapText, containerId) {
  const el = $(`#plan-blocking-gap-text`);
  if (el) {
    setText(el, gapText || 'No blocking gaps identified');
  }
}

export { renderPlanTab, initPlanTab, updatePlanField, updateAnswerableStatus, updateChecksCount, updateAssumptions, updateBlockingGap };