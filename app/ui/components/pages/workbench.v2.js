/**
 * components/pages/workbench.v2.js
 * 
 * Workbench page organism - the main workbench view container.
 * 
 * Composes the following molecules/organisms:
 *   - Molecules: query-panel, progress-bar
 *   - Organisms: answer-panel, plan-tab, sql-tab, checks-tab
 *   - Atoms: button, input, tag
 * 
 * Layout structure:
 *   - Header: navbar (shared across views) + query panel + progress bar
 *   - Main content area: two-column layout
 *     - Left column: answer panel
 *     - Right column: plan tab / SQL tab / checks tab (tabbed interface)
 * 
 * State management:
 *   - Uses use-view-state hook for view mode + active task ID
 *   - Uses use-progress-state hook for step indicators
 *   - Uses use-query-state hook for question input state
 *   - API client for /answer endpoint calls
 *   - Global state for traces (when in traces view)
 */

import { getState, subscribe, setView } from '../../hooks/use-view-state.js';
import { getState as getQueryState, subscribe as subscribeQuery } from '../../hooks/use-query-state.js';
import { getState as getProgressState } from '../../hooks/use-progress-state.js';
import { getApiInFlight } from '../../api/client.js';
import { renderQueryPanel, initQueryPanel, resetQueryPanel } from '../molecules/query-panel.v2.js';
import { renderProgressBar } from '../molecules/progress-bar.js';
import { reset as resetProgress } from '../../hooks/use-progress-state.js';
import { renderAnswerPanel, initAnswerPanel, updateConfidenceBadge, setConfidenceText, showEmptyState, showAnswerBody, renderEvidenceSection, updateCaveats } from '../organisms/answer-panel.js';
import { renderPlanTab, initPlanTab, updatePlanField, updateAnswerableStatus, updateChecksCount, updateAssumptions, updateBlockingGap } from '../organisms/plan-tab.js';
import { renderSqlTab, initSqlTab, toggleSqlCard, scrollToSql, updateSqlTab } from '../organisms/sql-tab.js';
import { renderChecksTab, initChecksTab, updateChecksTab, renderCheckItem } from '../organisms/checks-tab.js';
import { $, on, off, setHtml, setText, hasClass, nodelistToArray, debounce, escapeHtml } from '../../utils/dom.js';
import { exportAnswerMarkdown, exportAnswerPdf } from '../../utils/export.js';
import { fetchHealth, listTraces, submitQuestion, planQuestion, investigateQuestion } from '../../api/client.js';

// Module-level storage for navigation callback
let onNavigateToTracesCallback = null;
let onViewChangeCallback = null;

// The last answer rendered, so the Markdown/PDF buttons export what is on screen.
let lastAnswer = null;

// Store active navigation promise to prevent duplicate operations
let activeNavPromise = null;

// Cache bust: 2026-11-30

/**
 * Render the workbench page organism
 * 
 * @param {Object} options - Render options
 *   - onInvestigate: (question: string) => void - called when user submits a question
 *   - onPresetSelect: (presetId: string) => void - called when a preset chip is clicked
 *   - initialQuestion: string - initial question input value
 *   - presets: Array<{ id: string, question: string }> - preset configurations
 * @returns {string} HTML string for the workbench page
 */
function renderWorkbenchPage({ onInvestigate, onPresetSelect, initialQuestion = '', presets = [] }) {
  // Get current state from hooks
  const viewState = getState();
  const queryState = getQueryState();
  const progressState = getProgressState();

  // Build progress bar HTML
  const progressHtml = renderProgressBar({ containerId: 'progress-steps', showProgress: true });

  // Query panel with preset chips
  const queryPanelHtml = renderQueryPanel({
    onSubmit: onInvestigate,
    onPresetSelect: onPresetSelect ? (id) => onPresetSelect(id) : undefined,
    initialQuestion,
    isSubmitting: getApiInFlight() > 0,
    presets
  });

  // Answer panel with current state
  const answerPanelHtml = renderAnswerPanel({
    taskId: queryState.taskId || '—',
    confidence: 'medium',
    answer: 'No answer',
    findings: [],
    investigation: {},
    assumptions: [],
    limitations: [],
    isLoading: getApiInFlight() > 0,
    showEmptyState: queryState.taskId === null
  });

  // Plan tab (empty until investigation starts)
  const planTabHtml = renderPlanTab(/* plan data would come from API */);

  // SQL tab (hidden by default, rendered when needed)
  const sqlTabHtml = `
    <section class="wb-tab-panel" id="tab-sql" role="tabpanel" aria-labelledby="tab-sql" style="display:none;">
      <div class="wb-sql-header">
        <h3>Executed Queries</h3>
        <span class="wb-sql-count" id="sql-count">0 queries</span>
      </div>
      <div class="wb-sql-list" id="sql-list">
        <!-- Queries rendered by renderSqlTab() -->
      </div>
    </section>
  `;

  // Checks tab (hidden by default)
  const checksTabHtml = `
    <section class="wb-tab-panel" id="tab-plan-checks" role="tabpanel" aria-labelledby="tab-plan-checks" style="display:none;">
      <div class="wb-checks-list" id="plan-checks-list">
        <!-- Checks rendered by renderChecksTab() -->
      </div>
    </section>
  `;

  return `
    <section id="view-workbench" class="view active">
      <div class="main-content">
        ${progressHtml}
        
        <div class="wb-grid">
          <!-- Left Column: Answer & Evidence -->
          <aside class="wb-panel wb-answer-panel">
            ${answerPanelHtml}
          </aside>

          <!-- Right Column: Plan & SQL Evidence -->
          <aside class="wb-panel wb-evidence-panel">
            <!-- Tab Navigation -->
            <nav class="wb-panel-tabs" role="tablist" aria-label="Investigation details">
              <button class="wb-tab active" role="tab" aria-selected="true" aria-controls="tab-plan" onclick="switchWorkbenchTab('plan')">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <path d="M9 11l3 3L22 4"/>
                  <path d="M21 12v7a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2h11"/>
                </svg>
                Plan
              </button>
              <button class="wb-tab" role="tab" aria-selected="false" aria-controls="tab-sql" onclick="switchWorkbenchTab('sql')">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/>
                  <polyline points="14 2 14 8 20 8"/>
                  <line x1="16" y1="13" x2="8" y2="13"/>
                  <line x1="16" y1="17" x2="8" y2="17"/>
                  <line x1="10" y1="9" x2="8" y2="9"/>
                </svg>
                SQL Queries
              </button>
              <button class="wb-tab" role="tab" aria-selected="false" aria-controls="tab-plan-checks" onclick="switchWorkbenchTab('checks')">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <polyline points="9 11 12 14 22 4"/>
                  <path d="M21 12v7a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2h11"/>
                </svg>
                Checks
              </button>
            </nav>

            <!-- Tab Panels -->
            <div class="wb-tab-panels">
              <section class="wb-tab-panel active" id="tab-plan" role="tabpanel" aria-labelledby="tab-plan">
                ${planTabHtml}
              </section>

              ${sqlTabHtml}

              ${checksTabHtml}
            </div>
          </aside>
        </div>
      </div>
    </section>
  `;
}

/**
 * Initialize the workbench page with event listeners
 * 
 * @param {Object} config - Configuration object
 *   - onInvestigate: (question: string) => void - called when user submits question
 *   - onPresetSelect: (presetId: string) => void - called when preset chip clicked
 *   - onViewChange: (view: 'workbench'|'traces') => void - called when view switches (workbench only)
 *   - onNavigateToTraces: () => Promise<void> - called when navigating to traces
 *   - presets: Array<{ id: string, question: string }> - preset configurations
 */
function initWorkbenchPage({ onInvestigate, onPresetSelect, onViewChange, onNavigateToTraces, presets = [] }) {
  // Store navigation callback for switchView
  onNavigateToTracesCallback = onNavigateToTraces;
  onViewChangeCallback = onViewChange;
  // Initialize query panel (handles preset chips, ask button, enter key, char limit)
  initQueryPanel({
    onSubmit: onInvestigate,
    onPresetSelect: onPresetSelect,
    presets
  });

  // Progress bar is initialized in renderProgressBar()

  // Initialize answer panel
  initAnswerPanel({});

  // Export the answer currently on screen. `lastAnswer` is set by the render.
  const exportMarkdown = $('#export-md-btn');
  if (exportMarkdown) {
    exportMarkdown.addEventListener('click', () => {
      if (lastAnswer) exportAnswerMarkdown(lastAnswer);
    });
  }
  const exportPdf = $('#export-pdf-btn');
  if (exportPdf) {
    exportPdf.addEventListener('click', () => {
      if (lastAnswer) exportAnswerPdf(lastAnswer);
    });
  }

  // Initialize SQL tab
  initSqlTab({ onToggleSqlCard: toggleSqlCard, onScrollToSqlCard: scrollToSql });

  // Arrow-key navigation across the evidence tabs (Plan / SQL / Checks).
  const tabList = document.querySelector('.wb-panel-tabs');
  if (tabList && !tabList.dataset.keynav) {
    tabList.dataset.keynav = '1';
    tabList.addEventListener('keydown', (event) => {
      const tabs = Array.from(tabList.querySelectorAll('.wb-tab'));
      const current = event.target.closest('.wb-tab');
      if (!current) return;
      const index = tabs.indexOf(current);
      let next = null;
      if (event.key === 'ArrowRight') next = tabs[(index + 1) % tabs.length];
      else if (event.key === 'ArrowLeft') next = tabs[(index - 1 + tabs.length) % tabs.length];
      else if (event.key === 'Home') next = tabs[0];
      else if (event.key === 'End') next = tabs[tabs.length - 1];
      if (next) {
        event.preventDefault();
        next.focus();
        next.click();
      }
    });
  }

  // Subscribe to view state changes
  subscribe((state) => {
    // Update UI based on view state changes
    if (state.view === 'traces') {
      // Switch to traces view - visibility only, NO trace list loading here
      $('#view-workbench').classList.remove('active');
      $('#view-traces').classList.add('active');
      // DO NOT call onNavigateToTraces here - switchView() already calls it
    } else if (state.view === 'workbench') {
      // Switch to workbench view
      $('#view-traces').classList.remove('active');
      $('#view-workbench').classList.add('active');
      if (onViewChangeCallback) onViewChangeCallback('workbench');
    }
  });

  // Subscribe to query state changes
  subscribeQuery((state) => {
    // Update question input from state — normalize to 200-char limit
    const input = $('#question-input');
    if (input && state.question !== undefined) {
      // normalizeQuestion is available from the shared implementation;
      // we inline the truncation here to avoid circular dependencies
      const q = state.question ? String(state.question) : '';
      const next = q.length > 200 ? q.substring(0, 200) : q;
      if (input.value !== next) input.value = next;
      const counter = document.getElementById('question-count');
      if (counter) counter.textContent = `${input.value.length} / 200`;
    }
    // Show/hide empty state based on whether there's a task ID
    const emptyState = $('#empty-state');
    const answerBody = $('#answer-body');
    const taskIdEl = $('#task-id');
    if (taskIdEl) {
      if (taskIdEl.textContent !== 'No active task') {
        // Show the answer body
        showAnswerBody(emptyState, answerBody);
      } else {
        // Show the empty state
        showEmptyState(emptyState, answerBody);
      }
    }
  });

  // Progress rendering is owned by `index.js`'s `subscribeProgress` handler.
  // This used to call the view-state `subscribe` by mistake, which wiped the
  // active/done classes on every view change.

  // NOTE: Ask button and preset chip handlers are now in initQueryPanel()
  // to avoid duplicate listeners and ensure consistent behavior.
}

/**
 * Switch between workbench and traces views
 * 
 * @param {string} view - 'workbench' or 'traces'
 * @returns {Promise<void>} - Resolves when navigation and any initialization is complete
 */
async function switchView(view) {
  const viewState = getState();
  
  // Early exit if already on the target view
  if (viewState.view === view) return Promise.resolve();
  
  // If there's an active navigation to the same view, return its promise
  if (activeNavPromise && activeNavPromise.targetView === view) {
    return activeNavPromise.promise;
  }
  
  // Update global view state
  setView(view);

  // Update nav tab active states from the explicit data-view attribute.
  document.querySelectorAll('.nav-tab').forEach((tab) => {
    const active = tab.dataset.view === view;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', String(active));
  });

  if (view === 'workbench') {
    // Show workbench, hide traces
    $('#view-workbench').classList.add('active');
    $('#view-traces').classList.remove('active');
    
    // Reset workbench state
    resetWorkbench();
    
    // Notify callback if provided
    if (onViewChangeCallback) onViewChangeCallback('workbench');
    
    return Promise.resolve();
  } else if (view === 'traces') {
    // Show traces, hide workbench
    $('#view-traces').classList.add('active');
    $('#view-workbench').classList.remove('active');
    
    // Call navigation lifecycle callback, return its promise
    if (onNavigateToTracesCallback) {
      const navPromise = onNavigateToTracesCallback();
      activeNavPromise = { targetView: 'traces', promise: navPromise };
      
      try {
        await navPromise;
      } finally {
        if (activeNavPromise && activeNavPromise.targetView === 'traces') {
          activeNavPromise = null;
        }
      }
      return navPromise;
    }
    return Promise.resolve();
  }
}

/**
 * Reset the workbench state (called when switching from traces back to workbench)
 */
function resetWorkbench() {
  lastAnswer = null;
  // Hide results, show empty state
  const resultsArea = $('#results-area');
  if (resultsArea) {
    resultsArea.classList.remove('wb-loading');
    resultsArea.removeAttribute('aria-busy');
    resultsArea.style.display = 'none';
  }
  showEmptyState($('#empty-state'), $('#answer-body'));

  // Reset progress to Plan-active and let the progress subscriber redraw it.
  resetProgress();

  // Reset button state
  const btn = $('#ask-btn');
  if (btn) {
    btn.disabled = false;
    btn.classList.remove('loading');
  }

  // Reset the answer panel to its pristine state.
  const headline = $('#answer-headline');
  if (headline) setText(headline, 'Executive summary');
  const answerProse = $('#answer-prose');
  if (answerProse) setText(answerProse, '');
  const evidenceList = $('#evidence-list');
  if (evidenceList) setHtml(evidenceList, '');
  const evidenceCount = $('#evidence-count');
  if (evidenceCount) setText(evidenceCount, '0 findings');
  const evidenceSection = $('#evidence-section');
  if (evidenceSection) evidenceSection.style.display = 'none';
  const caveatsSection = $('#caveats-section');
  if (caveatsSection) caveatsSection.style.display = 'none';
  const caveatsList = $('#caveats-list');
  if (caveatsList) setHtml(caveatsList, '');

  // Reset confidence badge
  const confidenceBadge = $('#confidence-badge');
  if (confidenceBadge) updateConfidenceBadge('none', confidenceBadge);
  const confidenceText = $('#confidence-text');
  if (confidenceText) setConfidenceText('none', confidenceText);
  const confidenceDot = $('#confidence-dot');
  if (confidenceDot) confidenceDot.className = 'confidence-dot';

  // Reset run metadata
  const runModel = $('#run-model');
  if (runModel) setText(runModel, '—');
  const runTokens = $('#run-tokens');
  if (runTokens) setText(runTokens, '0 tokens');

  // Reset task ID
  const taskIdEl = $('#task-id');
  if (taskIdEl) setText(taskIdEl, 'No active task');
  const inspectBtn = $('#inspect-trace-btn');
  if (inspectBtn) inspectBtn.style.display = 'none';

  // Hide any pending clarification card and clear its answer.
  const clarifyCard = $('#clarify-card');
  if (clarifyCard) clarifyCard.style.display = 'none';
  const clarifyInput = $('#clarify-input');
  if (clarifyInput) clarifyInput.value = '';
  const clarifyAmbiguities = $('#clarify-ambiguities');
  if (clarifyAmbiguities) setHtml(clarifyAmbiguities, '');

  // Reset workbench tabs to Plan
  switchWorkbenchTab('plan');

  // Reset query panel initialization flag to allow re-registration of listeners
  resetQueryPanel();
}

/**
 * Switch workbench tab (Plan/SQL/checks)
 * 
 * @param {string} tabName - Tab name: 'plan', 'sql', 'checks'
 */
function switchWorkbenchTab(tabName) {
  // The checks panel's id/aria-controls is "tab-plan-checks", not
  // "tab-checks", so normalize the public tab name to the DOM id.
  const panelId = tabName === 'checks' ? 'tab-plan-checks' : `tab-${tabName}`;

  // Update tab buttons
  document.querySelectorAll('.wb-tab').forEach(btn => {
    const isActive = btn.getAttribute('aria-controls') === panelId;
    btn.classList.toggle('active', isActive);
    btn.setAttribute('aria-selected', String(isActive));
  });

  // Update panels
  document.querySelectorAll('.wb-tab-panel').forEach(panel => {
    panel.style.display = panel.id === panelId ? 'block' : 'none';
  });
}

/**
 * Navigate to traces view and select a trace
 */
function switchToTraces() {
  switchView('traces');
  // Note: actual trace selection happens in renderAnswerFromResponse
  // which calls selectTrace after navigation completes
}

/**
 * Fill the Plan tab (and the Checks tab) from a plan payload.
 * Shared by a finished answer and a run that stopped for clarification.
 */
function renderPlanDetails(plan) {
  if (!plan) return;
  updatePlanField('plan-metric', plan.metric_definition || '—');
  const tf = plan.timeframe || {};
  updatePlanField('plan-timeframe', tf.start && tf.end ? `${tf.start} to ${tf.end} (${tf.comparison || 'vs previous period'})` : '—');
  updatePlanField('plan-granularity', tf.granularity || '—');
  updatePlanField('plan-metric-type', plan.metric_type || '—');
  updateAnswerableStatus(plan.answerable);
  updateChecksCount(plan.checks ? plan.checks.length : 0);
  updateAssumptions(plan.assumptions || []);
  updateBlockingGap(plan.blocking_gap);
}

/**
 * Render a run that stopped for clarification.
 *
 * The backend returns status "needs_clarification" with the plan step already
 * finished and one question for the user. Show that question in place of the
 * empty state; submitting the form re-runs the workflow with the answer, which
 * `index.js` appends to the original question.
 *
 * @param {Object} data - AnswerResponse with status "needs_clarification"
 */
function renderClarification(data) {
  lastAnswer = null;
  const { task_id, plan, clarification } = data || {};
  const settings = (data && data.settings) || {};
  const tokensIn = Number(data && data.tokens_in) || 0;
  const tokensOut = Number(data && data.tokens_out) || 0;

  // Reveal the results area even if resetWorkbench() hid it at submit time.
  const resultsArea = $('#results-area');
  if (resultsArea) {
    resultsArea.classList.remove('wb-loading');
    resultsArea.removeAttribute('aria-busy');
    resultsArea.style.display = 'flex';
  }

  const taskIdEl = $('#task-id');
  if (taskIdEl) setText(taskIdEl, task_id || '—');
  const headlineEl = $('#answer-headline');
  if (headlineEl) setText(headlineEl, 'Clarification needed');

  const runModel = $('#run-model');
  if (runModel) setText(runModel, settings.llm_model || '—');
  const runTokens = $('#run-tokens');
  if (runTokens) {
    setText(runTokens, `${(tokensIn + tokensOut).toLocaleString()} tokens`);
  }
  const runCached = $('#run-cached');
  if (runCached) runCached.style.display = 'none';

  // No answer exists yet, so there is no confidence to report.
  const confBadge = $('#confidence-badge');
  if (confBadge) updateConfidenceBadge('none', confBadge);
  const confText = $('#confidence-text');
  if (confText) setConfidenceText('none', confText);

  // The run is not finished, but it is not "Ready" either: it is waiting.
  const progressStatus = $('#progress-status');
  if (progressStatus) {
    progressStatus.textContent = 'Needs clarification';
    progressStatus.dataset.state = 'ready';
  }

  // Swap the panel body for the clarification card.
  const emptyState = $('#empty-state');
  if (emptyState) emptyState.style.display = 'none';
  const answerBody = $('#answer-body');
  if (answerBody) answerBody.style.display = 'none';
  const card = $('#clarify-card');
  if (card) card.style.display = '';

  const questionEl = $('#clarify-question');
  if (questionEl) {
    setText(questionEl, clarification || 'Could you add a little more detail?');
  }

  const ambiguities = plan && Array.isArray(plan.ambiguities) ? plan.ambiguities : [];
  const ambiguityList = $('#clarify-ambiguities');
  if (ambiguityList) {
    if (ambiguities.length) {
      ambiguityList.style.display = '';
      setHtml(
        ambiguityList,
        ambiguities.map((item) => `<li>${escapeHtml(item)}</li>`).join('')
      );
    } else {
      ambiguityList.style.display = 'none';
      setHtml(ambiguityList, '');
    }
  }

  const input = $('#clarify-input');
  if (input) {
    input.value = '';
    // Focus after the browser paints, so the field is visible when it grabs focus.
    setTimeout(() => input.focus(), 0);
  }

  renderPlanDetails(plan);
  if (plan && plan.checks) renderChecksTab(plan.checks, plan);

  // The plan step wrote a trace; let the reader inspect it.
  const inspectBtn = $('#inspect-trace-btn');
  if (inspectBtn) {
    inspectBtn.style.display = 'inline-flex';
    inspectBtn.onclick = async () => {
      await switchView('traces');
      if (task_id && typeof globalThis.selectTrace === 'function') {
        globalThis.selectTrace(task_id);
      }
    };
  }
}

/**
 * Render the answer panel with actual data from an API response
 * 
 * @param {Object} answerResponse - AnswerResponse from /answer endpoint
 *   - task_id, question, plan, investigation, answer, tokens_in, tokens_out, settings
 * @param {Object} queryState - Current query state from use-query-state hook
 */
function renderAnswerFromResponse(answerResponse, queryState) {
  lastAnswer = answerResponse;
  const { task_id, question, plan, investigation, answer } = answerResponse;
  const settings = answerResponse.settings || {};
  const tokensIn = Number(answerResponse.tokens_in) || 0;
  const tokensOut = Number(answerResponse.tokens_out) || 0;

  // A completed answer supersedes any clarification prompt.
  const clarifyCard = $('#clarify-card');
  if (clarifyCard) clarifyCard.style.display = 'none';

  // Make sure the results container is visible. resetWorkbench() hides it and
  // the header stays visible while a run is in flight, so the render step is
  // the authoritative place that shows it again.
  const resultsArea = $('#results-area');
  if (resultsArea) {
    resultsArea.classList.remove('wb-loading');
    resultsArea.removeAttribute('aria-busy');
    resultsArea.style.display = 'flex';
  }

  // Update task ID display
  const taskIdEl = $('#task-id');
  if (taskIdEl) {
    taskIdEl.textContent = task_id || '—';
  }

  // Headline: use the question that produced this answer.
  const headlineEl = $('#answer-headline');
  if (headlineEl) {
    setText(headlineEl, question || 'Executive summary');
  }

  // Run metadata: model + token usage.
  const runModel = $('#run-model');
  if (runModel) {
    setText(runModel, settings.llm_model || '—');
  }
  const runTokens = $('#run-tokens');
  if (runTokens) {
    const total = tokensIn + tokensOut;
    setText(runTokens, `${total.toLocaleString()} tokens`);
    runTokens.setAttribute(
      'title',
      `${tokensIn.toLocaleString()} input tokens · ${tokensOut.toLocaleString()} output tokens`
    );
  }
  const runCached = $('#run-cached');
  if (runCached) {
    runCached.style.display = answerResponse.cached ? '' : 'none';
  }

  // Update confidence badge
  const confBadge = $('#confidence-badge');
  const confDot = $('#confidence-dot');
  const confText = $('#confidence-text');
  const confidence = answer ? answer.confidence || 'medium' : 'low';
  const confidenceScore =
    answer && typeof answer.confidence_score === 'number'
      ? answer.confidence_score
      : undefined;
  const confidenceReasons =
    answer && Array.isArray(answer.confidence_reasons)
      ? answer.confidence_reasons
      : [];
  if (confBadge) {
    updateConfidenceBadge(confidence, confBadge, {
      score: confidenceScore,
      reasons: confidenceReasons,
    });
  }
  if (confDot) {
    confDot.className = 'confidence-dot';
  }
  if (confText) {
    setConfidenceText(confidence, confText, confidenceScore);
  }

  // Hide empty state, show answer body
  const emptyState = $('#empty-state');
  const answerBody = $('#answer-body');
  if (emptyState && answerBody) {
    showAnswerBody(emptyState, answerBody);
  }

  // Update answer prose
  const answerProse = $('#answer-prose');
  if (answerProse) {
    // Model-derived prose is untrusted: render it as text, never as HTML.
    setText(
      answerProse,
      answer && answer.answer
        ? answer.answer
        : 'No summary was returned for this run.'
    );
  }

  // Render evidence section
  const findings = investigation ? (investigation.findings || []) : [];
  const evSection = $('#evidence-section');
  if (evSection) {
    setHtml($('#evidence-list'), renderEvidenceSection(findings, investigation));
    const evCount = $('#evidence-count');
    if (evCount) {
      evCount.textContent = `${findings.length} finding${findings.length !== 1 ? 's' : ''}`;
    }
    // Clear the inline display so the flex layout class applies again.
    evSection.style.display = '';
  }

  // Update caveats (assumptions + limitations)
  const assumptions = answer ? (answer.assumptions || []) : [];
  const limitations = answer ? (answer.limitations || []) : [];
  updateCaveats(assumptions, limitations);

  // Render plan tab
  renderPlanDetails(plan);

  // Render SQL tab (owned by the organism; it fills #sql-list + #sql-count).
  // Only queries the answer cites get a chart: an intermediate query can be
  // chartable and still unrelated to the question.
  if (investigation) {
    const citedIds = new Set();
    const collect = (findings) => {
      (findings || []).forEach((finding) => {
        (finding.evidence_query_ids || []).forEach((id) => citedIds.add(id));
      });
    };
    collect(investigation.findings);
    collect(answer && answer.findings);
    renderSqlTab(investigation, scrollToSql, citedIds);
  }

  // Render Checks tab (owned by the organism; it fills #plan-checks-list).
  if (plan && plan.checks) {
    renderChecksTab(plan.checks, plan);
  }

  // Show/hide investigate button
  const inspectBtn = $('#inspect-trace-btn');
  if (inspectBtn) {
    inspectBtn.style.display = 'inline-flex';
    // Modular handler: switch to traces, await navigation, then select trace
    inspectBtn.onclick = async () => {
      await switchView('traces');
      if (task_id) selectTrace(task_id);
    };
  }
}

// Export all functions for use by the entry point
export {
  renderWorkbenchPage,
  initWorkbenchPage,
  switchView,
  resetWorkbench,
  switchWorkbenchTab,
  switchToTraces,
  renderAnswerFromResponse,
  renderClarification,
  showEmptyState,
  showAnswerBody,
  updateCaveats
};