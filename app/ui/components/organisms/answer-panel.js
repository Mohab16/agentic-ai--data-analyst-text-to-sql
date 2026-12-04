/**
 * components/organisms/answer-panel.js
 * 
 * Answer panel organism - the left column in the workbench results area.
 * 
 * Composed of atoms:
 *   - tag: evidence-chip, preset-chip
 *   - input: (for caveat-related inputs if needed)
 * 
 * Responsibilities:
 *   - Executive summary display (confidence badge + answer prose)
 *   - Evidence citations (findings with query references)
 *   - Caveats/assumptions and limitations section
 *   - Empty state when no investigation has been run
 *   - Show/hide controls for each section
 */

import { tagVariants } from '../atoms/tag.js';
import { inputVariants } from '../atoms/input.js';
import { $, addClass, removeClass, toggleClass, show, hide, setHtml, setText, escapeHtml, hasClass } from '../../utils/dom.js';
import { trackFetch } from '../../api/client.js';

/**
 * Render the answer panel organism
 * 
 * @param {Object} data - Panel data from API response
 *   - taskId: string - Current task ID
 *   - confidence: string - 'low' | 'medium' | 'high'
 *   - answer: string - The prose answer
 *   - findings: Array - Investigation findings
 *   - investigation: Object - Investigation data (queries, etc.)
 *   - assumptions: Array - Assumptions strings
 *   - limitations: Array - Limitations strings
 *   - isLoading: boolean - Whether investigation is in progress
 *   - showEmptyState: boolean - Whether to show "ready to investigate" state
 * @returns {string} HTML string for the answer panel
 */
function renderAnswerPanel({
  taskId = '—',
  confidence = 'medium',
  answer = 'No answer',
  findings = [],
  investigation = {},
  assumptions = [],
  limitations = [],
  isLoading = false,
  showEmptyState = true
}) {
  // Confidence badge HTML
  const confidenceClasses = {
    low: 'wb-confidence low',
    medium: 'wb-confidence medium',
    high: 'wb-confidence high'
  };
  const confClass = confidenceClasses[confidence] || 'wb-confidence medium';
  const confDotClass = 'confidence-dot';
  const confText = confidence.charAt(0).toUpperCase() + confidence.slice(1);

  let findingsHtml = '';
  if (findings && findings.length) {
    // Render evidence citations
    const queryMap = {};
    if (investigation && investigation.queries) {
      investigation.queries.forEach(q => {
        queryMap[q.id] = q;
      });
    }

    findings.forEach(f => {
      const qids = f.evidence_query_ids || [];
      let qidHtml = qids.map(qid => {
        const q = queryMap[qid];
        if (q) {
          return `<a class="wb-evidence-link" href="#" data-query-id="${escapeHtml(qid)}" onclick="event.preventDefault(); switchWorkbenchTab('sql'); scrollToSql(this.dataset.queryId)">${escapeHtml(qid)}</a>`;
        }
        return `<span class="wb-evidence-id">${escapeHtml(qid)}</span>`;
      }).join(' ');

      let numbersHtml = '';
      if (f.numbers && Object.keys(f.numbers).length) {
        numbersHtml = Object.entries(f.numbers).map(([k, v]) =>
          `<span class="wb-evidence-number">${escapeHtml(k)}: ${escapeHtml(v)}</span>`
        ).join('');
      }

      findingsHtml += `
        <div class="wb-evidence-item">
          <div class="wb-evidence-header">
            <span class="wb-evidence-id">${escapeHtml(f.id)}</span>
          </div>
          <p class="wb-evidence-claim">${escapeHtml(f.claim)}</p>
          ${numbersHtml ? `<div class="wb-evidence-numbers">${numbersHtml}</div>` : ''}
          <div class="wb-evidence-header" style="margin-top:0.5rem;">
            <span>Sources:</span>
            <span>${qidHtml}</span>
          </div>
        </div>
      `;
    });
  } else {
    findingsHtml = '<p class="wb-empty-state" style="padding:1rem;">No findings cited</p>';
  }

  // Caveats/assumptions + limitations HTML
  let caveatsHtml = '';
  if (!limitations.length && !assumptions.length) {
    caveatsHtml = '<!-- hidden -->';
  } else {
    let assumptionsHtml = '';
    if (assumptions && assumptions.length) {
      assumptionsHtml = assumptions.map(a => `<div class="wb-caveat-item"><svg class="wb-caveat-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg><span>${escapeHtml(a)}</span></div>`).join('');
    }

    let limitationsHtml = '';
    if (limitations && limitations.length) {
      limitationsHtml = limitations.map(l => `<div class="wb-caveat-item"><svg class="wb-caveat-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg><span>${escapeHtml(l)}</span></div>`).join('');
    }

    caveatsHtml = `
      <section class="wb-caveats-section" aria-label="Limitations and assumptions">
        <header class="wb-section-header">
          <h3>Limitations & Assumptions</h3>
        </header>
        <div class="wb-caveats-list">
          ${assumptionsHtml}
          ${limitationsHtml}
        </div>
      </section>
    `;
  }

  // Main panel HTML
  const panelHtml = `
    <aside class="wb-panel wb-answer-panel">
      <header class="wb-panel-header">
        <h2>Executive Summary</h2>
        <div class="wb-confidence ${confClass}" id="confidence-badge">
          <span class="${confDotClass}" id="confidence-dot"></span>
          <span class="confidence-text" id="confidence-text">${confText}</span>
        </div>
      </header>

      <article class="wb-answer-content" id="answer-body">
        ${showEmptyState ? `
          <div class="wb-empty-state" id="empty-state">
            <svg class="wb-empty-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
              <path d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"/>
            </svg>
            <h3>Ready to investigate</h3>
            <p>Enter a business question above to start an investigation.</p>
          </div>
          <div class="wb-answer-body" style="display:none;">
        ` : `
          <div class="wb-answer-body">
        `}

        ${answer ? `<div class="wb-prose" id="answer-prose">${escapeHtml(answer)}</div>` : '<p>No answer</p>'}

        ${findingsHtml}

        ${caveatsHtml}
      </div>
    </aside>
  `;

  return panelHtml;
}

/**
 * Initialize the answer panel with event listeners
 * 
 * @param {Object} config
 *   - onToggleRawJson: (stepIndex) => void - toggle raw JSON visibility
 *   - updateAnswer: (answerData) => void - update the answer data
 */
function initAnswerPanel(config = {}) {
  // Note: event listeners for this organism are managed at the page level
  // because they depend on the overall workbench state
  // config is optional - may include updateAnswer callback
}

/**
 * Update the confidence badge display
 * 
 * @param {string} confidence - 'low' | 'medium' | 'high'
 * @param {HTMLElement} badgeElement - The confidence badge DOM element
 */
const CONFIDENCE_LEVELS = ['none', 'low', 'medium', 'high'];
const CONFIDENCE_LABELS = {
  none: 'Not started',
  low: 'Low',
  medium: 'Medium',
  high: 'High',
};

function updateConfidenceBadge(confidence, badgeElement, assessment = {}) {
  const value = CONFIDENCE_LEVELS.includes(confidence) ? confidence : 'none';
  const score = assessment.score;
  const reasons = Array.isArray(assessment.reasons) ? assessment.reasons : [];

  if (badgeElement) {
    badgeElement.className = 'wb-confidence';
    badgeElement.dataset.confidence = value;
    if (value !== 'none' && typeof score === 'number') {
      badgeElement.dataset.score = String(score);
    } else {
      delete badgeElement.dataset.score;
    }

    const lines = [];
    if (value === 'none') {
      lines.push(
        "Confidence is computed from the evidence after the investigation runs."
      );
    } else {
      const scoreText = typeof score === 'number' ? ` (${score}/100)` : '';
      lines.push(`Confidence: ${value}${scoreText}, computed from the evidence.`);
      reasons.forEach((reason) => lines.push(`- ${reason}`));
    }
    badgeElement.setAttribute('title', lines.join('\n'));
  }
}

/**
 * Set the confidence text display
 * 
 * @param {string} confidence - 'none' | 'low' | 'medium' | 'high'
 * @param {HTMLElement} textElement - The confidence text DOM element
 */
function setConfidenceText(confidence, textElement, score) {
  if (!textElement) return;
  const label = CONFIDENCE_LABELS[confidence] || CONFIDENCE_LABELS.none;
  const showScore =
    confidence !== 'none' &&
    CONFIDENCE_LEVELS.includes(confidence) &&
    typeof score === 'number';
  textElement.textContent = showScore ? `${label} · ${score}` : label;
}

/**
 * Show the empty state in the answer panel
 * 
 * @param {HTMLElement} emptyStateEl - The empty state container
 * @param {HTMLElement} answerBodyEl - The answer body container
 */
function showEmptyState(emptyStateEl, answerBodyEl) {
  // Empty the inline display so the layout class (flex) applies again.
  if (emptyStateEl) emptyStateEl.style.display = '';
  if (answerBodyEl) answerBodyEl.style.display = 'none';
}

/**
 * Show the answer body in the answer panel
 * 
 * @param {HTMLElement} emptyStateEl - The empty state container
 * @param {HTMLElement} answerBodyEl - The answer body container
 */
function showAnswerBody(emptyStateEl, answerBodyEl) {
  if (emptyStateEl) emptyStateEl.style.display = 'none';
  // Empty the inline display so the layout class (flex column) applies again.
  if (answerBodyEl) answerBodyEl.style.display = '';
}

/**
 * Render the evidence section
 * 
 * @param {Array} findings - Investigation findings
 * @param {Object} investigation - Investigation data
 * @returns {string} HTML string
 */
function renderEvidenceSection(findings, investigation) {
  if (!findings || !findings.length) {
    return '<p class="wb-answer-empty">No findings cited.</p>';
  }

  const queryMap = {};
  if (investigation && investigation.queries) {
    investigation.queries.forEach((q) => {
      queryMap[q.id] = q;
    });
  }

  return findings.map((f) => {
    const qids = f.evidence_query_ids || [];
    const sources = qids.map((qid) => {
      const q = queryMap[qid];
      if (q) {
        return `<a class="wb-evidence-link" href="#" data-query-id="${escapeHtml(qid)}" onclick="event.preventDefault(); switchWorkbenchTab('sql'); scrollToSql(this.dataset.queryId)">${escapeHtml(qid)}</a>`;
      }
      return `<span class="wb-evidence-id">${escapeHtml(qid)}</span>`;
    }).join('');

    const numbers = Object.entries(f.numbers || {}).map(
      ([key, value]) => `<span class="wb-evidence-number"><span class="wb-number-key">${escapeHtml(key)}</span><span class="wb-number-value">${escapeHtml(value)}</span></span>`
    ).join('');

    return `
      <article class="wb-evidence-item">
        <div class="wb-evidence-top">
          <span class="wb-evidence-id">${escapeHtml(f.id)}</span>
          <div class="wb-evidence-sources">
            <span class="wb-sources-label">Sources</span>
            ${sources}
          </div>
        </div>
        <p class="wb-evidence-claim">${escapeHtml(f.claim)}</p>
        ${numbers ? `<div class="wb-evidence-numbers">${numbers}</div>` : ''}
      </article>
    `;
  }).join('');
}

/**
 * Update the caveats section (assumptions + limitations)
 * 
 * @param {Array} assumptions - Array of assumption strings
 * @param {Array} limitations - Array of limitation strings
 */
function updateCaveats(assumptions, limitations) {
  const section = $('#caveats-section');
  const list = $('#caveats-list');

  if (!section || !list) return;

  const groups = [
    { title: 'Assumptions', items: assumptions || [], icon: '#i-info' },
    { title: 'Limitations', items: limitations || [], icon: '#i-alert' },
  ].filter((group) => group.items.length);

  if (!groups.length) {
    section.style.display = 'none';
    list.innerHTML = '';
    return;
  }

  section.style.display = '';
  list.innerHTML = groups.map((group) => `
    <details class="wb-caveat-group" open>
      <summary>
        <span class="wb-caveat-title">
          <svg class="icon" aria-hidden="true"><use href="${group.icon}"></use></svg>
          ${group.title}
          <span class="wb-caveat-count">${group.items.length}</span>
        </span>
        <svg class="icon wb-caveat-chevron" aria-hidden="true"><use href="#i-chevron-down"></use></svg>
      </summary>
      <ul class="wb-caveat-list">
        ${group.items.map((item) => `<li class="wb-caveat-item"><svg class="icon" aria-hidden="true"><use href="${group.icon}"></use></svg><span>${escapeHtml(item)}</span></li>`).join('')}
      </ul>
    </details>
  `).join('');
}

export { renderAnswerPanel, initAnswerPanel, updateConfidenceBadge, setConfidenceText, showEmptyState, showAnswerBody, renderEvidenceSection, updateCaveats };