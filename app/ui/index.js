/**
 * index.js
 * 
 * Application entry point for the AI Data Analyst frontend.
 * 
 * Bootstraps the application by:
 *   1. Initializing state hooks (use-view-state, use-query-state, use-progress-state)
 *   2. Setting up event listeners for the existing UI
 *   3. Loading trace list on initial page load
 *   4. Handling investigation submission via the API client
 * 
 * The modular architecture uses:
 *   - hooks/ - State management hooks
 *   - api/client.js - Centralized API calls with normalized response shapes
 *   - utils/dom.js - DOM helper functions
 *   - components/ - Organism/molecule/atom components
 *   - styles/ - CSS with CSS custom properties (design tokens)
 *   - index.html - Existing HTML document (preserved)
 */

/**
 * Guards against duplicate submissions.
 * Set to true when a submission is in progress, false when the submission
 * cycle (success, failure, or exception) completes.
 * Distinct from apiInFlight — this is a synchronous guard that prevents
 * a second submission from being started while one is already in progress.
 */
let submissionInProgress = false;
let currentView = 'workbench';
// The in-flight run: its client id and the fetch controller that aborts the
// SSE reader. Null when nothing is running.
let activeRun = null;

/** Show or hide the Stop button while a run is in flight. */
function setStopVisible(visible) {
  const stopBtn = $('#stop-btn');
  if (stopBtn) stopBtn.style.display = visible ? '' : 'none';
}

/**
 * Stop the current run.
 *
 * Two things happen: the server is asked to cancel the run (cooperative, so it
 * stops at its next model call), and the SSE reader is aborted so the UI stops
 * waiting immediately. `handleInvestigate` owns the cleanup and treats the
 * abort as a normal "stopped" outcome, not a failure.
 */
async function handleStop() {
  if (!activeRun) return;
  const { runId, controller } = activeRun;
  setStopVisible(false);
  try {
    await cancelRun(runId);
  } catch (err) {
    // Best effort: the local abort below still ends the wait.
  }
  try {
    controller.abort();
  } catch (err) {
    // AbortController.abort is idempotent; nothing to recover.
  }
}

/* eslint-disable no-unused-vars */
import { subscribe, init as initViewState } from './hooks/use-view-state.js';
import { subscribe as subscribeQuery, setQuestion, getState as getQueryState, setConversation, appendTurn, setActiveTurn, resetConversation } from './hooks/use-query-state.js';
import { subscribe as subscribeProgress, setRunning, pause as pauseProgress, finish as finishProgress, reset as resetProgress, completeStep as completeProgressStep, failStep as failProgressStep, getState as getProgressState, STEP_INDEX } from './hooks/use-progress-state.js';
import { submitQuestion, answerStream, cancelRun, incrementApiInFlight, decrementApiInFlight, listConversations, getConversation } from './api/client.js';
import { initWorkbenchPage, switchView, resetWorkbench, switchWorkbenchTab, switchToTraces, renderAnswerFromResponse, renderClarification, showEmptyState, showAnswerBody } from './components/pages/workbench.v2.js';
import { initTracesPage, loadTraceList as loadTracesPage, toggleStepCard, toggleRawJson, filterTraces, selectTrace, refreshTraceList } from './components/pages/traces.js';
import { initNavigation } from './components/pages/navigation.js';
import { initTheme, toggleTheme, subscribeTheme } from './hooks/use-theme.js';
import { $, escapeHtml } from './utils/dom.js';
import { showToast } from './utils/toast.js';

// Expose functions required by modular HTML onclick handlers (evidence links, etc.)
import { scrollToSql as sts, toggleSqlCard as tscSql } from './components/organisms/sql-tab.js';
window.switchWorkbenchTab = switchWorkbenchTab;
window.scrollToSql = sts;
window.toggleSqlCard = tscSql;
window.switchView = switchView;
window.switchToTraces = switchToTraces;
window.handleInvestigate = handleInvestigate;
window.selectTrace = selectTrace;
window.resetWorkbench = resetWorkbench;

// Expose trace functions for inline HTML handlers
window.filterTraces = filterTraces;
window.refreshTraceList = refreshTraceList;
window.toggleStepCard = toggleStepCard;
window.toggleRawJson = toggleRawJson;

// Module-scoped navigation lifecycle callback
let tracesInitPromise = null;

async function onNavigateToTraces() {
  if (!tracesInitPromise) {
    tracesInitPromise = initTracesPage({ onTraceSelect: selectTrace });
    return tracesInitPromise;
  }
  // If initialization already completed, just reload the list
  return loadTracesPage();
}

/** Format a step duration for the stepper ("820ms", "12.4s"). */
function formatStepDuration(ms) {
  if (!Number.isFinite(ms) || ms <= 0) return '';
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

/** Compact token count ("0", "900", "4.1k"). */
function formatStepTokens(value) {
  const n = Number(value) || 0;
  if (n < 1000) return String(n);
  return `${(n / 1000).toFixed(1)}k`;
}

/** The small line under a step label, built from the real trace event. */
function stepMetaText(status, meta) {
  if (status === 'running') return 'running…';
  if (status === 'failed') return 'failed';
  if (status === 'skipped') return 'skipped';
  if (status !== 'done' || !meta) return '';
  const parts = [];
  const duration = formatStepDuration(meta.duration_ms);
  if (duration) parts.push(duration);
  const tokensIn = Number(meta.tokens_in) || 0;
  const tokensOut = Number(meta.tokens_out) || 0;
  if (tokensIn || tokensOut) {
    parts.push(`${formatStepTokens(tokensIn)}→${formatStepTokens(tokensOut)} tok`);
  }
  return parts.join(' · ');
}

/**
 * Render the visible conversation thread under the composer.
 *
 * It appears once the first turn is answered, so the reader can see the context
 * a follow-up will be answered against and can start a new conversation.
 */
function renderThread(state) {
  const bar = $('#conversation-thread');
  const list = $('#conversation-thread-list');
  if (!bar || !list) return;
  const turns = (state && state.turns) || [];
  if (!turns.length) {
    bar.style.display = 'none';
    list.innerHTML = '';
    return;
  }
  const active =
    typeof state.activeTurn === 'number' && state.activeTurn >= 0
      ? state.activeTurn
      : turns.length - 1;
  bar.style.display = '';
  list.innerHTML = turns
    .map((turn, index) => {
      const isActive = index === active;
      const label = escapeHtml(turn.question || `Turn ${index + 1}`);
      return (
        `<li class="wb-thread-item${isActive ? ' is-current' : ''}">` +
        `<span class="wb-thread-num">${index + 1}</span>` +
        `<button type="button" class="wb-thread-q" data-turn-index="${index}" ` +
        `title="Show this answer" aria-current="${isActive}">${label}</button>` +
        `</li>`
      );
    })
    .join('');
  const input = $('#question-input');
  if (input) input.placeholder = 'Ask a follow-up, e.g. "and in October?"';
}

/** Remember an answered turn (with its response) and the thread it belongs to. */
function recordTurn(question, data) {
  if (data && data.conversation_id) setConversation(data.conversation_id);
  appendTurn({
    question,
    taskId: (data && data.task_id) || '',
    conversationId: (data && data.conversation_id) || '',
    data: data || null,
  });
}

/** Parse the stored "start .. end (comparison)" timeframe back into a plan. */
function parseTimeframe(text) {
  const match = /^(\S+) \.\. (\S+?)(?:\s*\((.*)\))?$/.exec(String(text || '').trim());
  if (!match) return {};
  return { start: match[1], end: match[2], comparison: match[3] || '', granularity: '' };
}

/**
 * Build the answer-panel shape from a stored turn.
 *
 * The turn is the compact copy the server keeps; the full investigation stays in
 * the trace, reachable with View trace. This is enough to read the earlier answer
 * and the findings it rested on.
 */
function turnToResponse(turn, conversationId) {
  const findings = (turn.findings || []).map((claim, index) => ({
    id: `h${index + 1}`,
    claim,
    evidence_query_ids: [],
    numbers: {},
  }));
  return {
    task_id: turn.task_id || '',
    question: turn.question || '',
    status: 'done',
    conversation_id: conversationId,
    plan:
      turn.metric || turn.timeframe
        ? {
            metric_definition: turn.metric || '',
            timeframe: parseTimeframe(turn.timeframe),
            checks: [],
            answerable: true,
            assumptions: [],
            blocking_gap: null,
          }
        : null,
    investigation: { findings, queries: [] },
    answer: {
      headline: turn.headline || '',
      answer: turn.answer || '',
      findings,
      assumptions: [],
      limitations: [],
      confidence: turn.confidence || 'medium',
    },
    tokens_in: 0,
    tokens_out: 0,
    settings: {},
    restored: true,
  };
}

/**
 * Restore the most recent conversation on load, so earlier responses survive a
 * reload. The stored turns are compact; View trace still reaches the full run.
 */
async function restoreConversation() {
  const listed = await listConversations();
  if (!listed.success || !Array.isArray(listed.data) || !listed.data.length) return;
  const fetched = await getConversation(listed.data[0].conversation_id);
  if (!fetched.success || !fetched.data || !Array.isArray(fetched.data.turns)) return;
  const conversationId = fetched.data.conversation_id;
  if (!fetched.data.turns.length) return;

  setConversation(conversationId);
  fetched.data.turns.forEach((turn) => {
    appendTurn({
      question: turn.question,
      taskId: turn.task_id,
      conversationId,
      data: turnToResponse(turn, conversationId),
      restored: true,
    });
  });
  const last = fetched.data.turns[fetched.data.turns.length - 1];
  renderAnswerFromResponse(turnToResponse(last, conversationId));
}

/**
 * Initialize state hooks.
 * Only called once on page load.
 */
function initAppState() {
  // Initialize view state hook
  initViewState();
  
  // View state management
  const viewUnsubscribe = subscribe((state) => {
    currentView = state.view;
    // Update global state as needed
  });

  // Query state management
  subscribeQuery((state) => {
    // Update question input from state
    const input = $('#question-input');
    if (input && state.question !== undefined) {
      input.value = state.question || '';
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
    renderThread(state);
  });

  // Progress state management. `stepStatus` and `stepMeta` come from the real
  // per-step trace events, so the stepper reflects the run instead of guessing.
  subscribeProgress((state) => {
    const steps = document.querySelectorAll('.wb-progress-step');
    const statuses = state.stepStatus || [];
    const metas = state.stepMeta || [];

    steps.forEach((step, index) => {
      const status = statuses[index] || 'pending';
      step.classList.remove('active', 'running', 'done', 'failed', 'skipped');
      if (status === 'running' || status === 'active') step.classList.add('active');
      if (status === 'running') step.classList.add('running');
      if (status === 'done' || status === 'failed' || status === 'skipped') {
        step.classList.add(status);
      }

      const num = step.querySelector('.wb-step-num');
      if (num) {
        if (status === 'done') {
          num.textContent = '✓';
          num.style.fontSize = '0.72rem';
        } else if (status === 'failed') {
          num.textContent = '!';
          num.style.fontSize = '0.8rem';
        } else if (status === 'skipped') {
          num.textContent = '–';
          num.style.fontSize = '0.8rem';
        } else {
          num.textContent = String(index + 1);
          num.style.fontSize = '';
        }
      }

      let metaEl = step.querySelector('.wb-step-meta');
      if (!metaEl) {
        metaEl = document.createElement('span');
        metaEl.className = 'wb-step-meta';
        const copy = step.querySelector('.wb-step-copy') || step;
        copy.appendChild(metaEl);
      }
      metaEl.textContent = stepMetaText(status, metas[index]);

      step.setAttribute(
        'aria-current',
        status === 'running' || status === 'active' ? 'step' : 'false',
      );
    });

    const progressBar = $('#progress-steps');
    if (progressBar) {
      const done = statuses.filter((value) => value === 'done').length;
      progressBar.classList.toggle('is-running', Boolean(state.isRunning));
      progressBar.setAttribute('aria-valuenow', String(done));
    }

    const status = document.getElementById('progress-status');
    if (status) {
      const labels = ['Plan', 'Execute', 'Answer'];
      const done = statuses.filter((value) => value === 'done').length;
      const failedAt = statuses.indexOf('failed');
      const runningAt = statuses.indexOf('running');
      if (failedAt !== -1) {
        status.textContent = 'Failed';
        status.dataset.state = 'failed';
      } else if (done === 3) {
        status.textContent = 'Complete';
        status.dataset.state = 'complete';
      } else if (state.isRunning) {
        status.textContent = `Running · ${labels[runningAt === -1 ? state.currentStep : runningAt] || 'Plan'}`;
        status.dataset.state = 'running';
      } else {
        status.textContent = 'Ready';
        status.dataset.state = 'ready';
      }
    }
  });

  const stopBtn = $('#stop-btn');
  if (stopBtn) stopBtn.addEventListener('click', handleStop);

  // The clarification card re-runs the same workflow with the user's answer.
  const clarifyForm = $('#clarify-form');
  if (clarifyForm) {
    clarifyForm.addEventListener('submit', (event) => {
      event.preventDefault();
      const input = $('#clarify-input');
      const answer = input ? input.value.trim() : '';
      if (!answer) {
        showToast('Answer the question to continue.', {
          type: 'warning',
          title: 'Clarification required',
        });
        if (input) input.focus();
        return;
      }
      handleInvestigate(null, { clarification: answer });
    });
  }

  // "New conversation" clears the thread so the next question starts fresh.
  const newConversationBtn = $('#new-conversation-btn');
  if (newConversationBtn) {
    newConversationBtn.addEventListener('click', () => {
      resetConversation();
      resetWorkbench();
      setQuestion('');
      const input = $('#question-input');
      if (input) {
        input.placeholder = 'e.g. Why did our revenue drop this month?';
        input.focus();
      }
      showToast('Started a new conversation.', {
        type: 'info',
        title: 'New conversation',
        timeout: 4000,
      });
    });
  }

  // Clicking a question in the thread shows that turn's answer again. The
  // listener is delegated, so it survives the thread re-rendering.
  const threadList = $('#conversation-thread-list');
  if (threadList && !threadList.dataset.turnWired) {
    threadList.dataset.turnWired = '1';
    threadList.addEventListener('click', (event) => {
      const button = event.target.closest('[data-turn-index]');
      if (!button) return;
      const index = Number(button.dataset.turnIndex);
      const turn = getQueryState().turns[index];
      if (!turn || !turn.data) return;
      setActiveTurn(index);
      renderAnswerFromResponse(turn.data);
      const resultsArea = $('#results-area');
      if (resultsArea) {
        const reduce =
          window.matchMedia &&
          window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        resultsArea.scrollIntoView({
          behavior: reduce ? 'auto' : 'smooth',
          block: 'start',
        });
      }
    });
  }
}

/**
 * Handle investigation submission.
 * Uses the API client submitQuestion function and adapts the response.
 * 
 * @param {Event} event - The click event from the investigate button
 */
async function handleInvestigate(event, options = {}) {
  if (event) event.preventDefault();
  const clarification =
    options && typeof options.clarification === 'string'
      ? options.clarification.trim()
      : '';

  const questionInput = $('#question-input');
  const question = questionInput ? questionInput.value.trim().slice(0, 200) : '';

  if (!question) {
    showToast('Enter a question to start an investigation.', {
      type: 'warning',
      title: 'Question required',
    });
    return;
  }

  // Synchronous guard — prevents duplicate submissions.
  // Check before any asynchronous work begins.
  if (submissionInProgress) return;
  submissionInProgress = true;

  // Clear the previous investigation and reveal the results area before the
  // first step runs. Without this, the answer is rendered into a container
  // that is still display:none from resetWorkbench().
  resetWorkbench();
  const resultsArea = $('#results-area');
  if (resultsArea) {
    resultsArea.classList.add('wb-loading');
    resultsArea.setAttribute('aria-busy', 'true');
    resultsArea.style.display = 'flex';
    const reduceMotion =
      window.matchMedia &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    resultsArea.scrollIntoView({
      behavior: reduceMotion ? 'auto' : 'smooth',
      block: 'start',
    });
  }

  // Show loading state
  const askBtn = $('#ask-btn');
  if (askBtn) {
    askBtn.disabled = true;
    askBtn.classList.add('loading');
  }
  incrementApiInFlight();

  // A client-chosen id lets the Stop button cancel this exact run, and an
  // AbortController ends the stream wait immediately.
  const runId =
    globalThis.crypto && typeof globalThis.crypto.randomUUID === 'function'
      ? globalThis.crypto.randomUUID()
      : `run_${Date.now()}_${Math.random().toString(36).slice(2)}`;
  const controller = new AbortController();
  activeRun = { runId, controller };
  setStopVisible(true);

  try {
    // Initialize progress via hook
    resetProgress();
    setRunning(true);

    let finalData = null;
    let streamError = null;
    let runTaskId = null;

    // Stream the run so the stepper advances when each step truly finishes.
    // Falls back to the blocking endpoint if streaming is unavailable.
    const stream = await answerStream(question, {
      runId,
      signal: controller.signal,
      clarification: clarification || undefined,
      conversationId: getQueryState().conversationId || undefined,
      onProgress: (event) => {
        if (!runTaskId && event.task_id) runTaskId = event.task_id;
        const index = STEP_INDEX[event.step_id];
        if (index === undefined) return;
        completeProgressStep(index, {
          duration_ms: event.duration_ms,
          tokens_in: event.tokens_in,
          tokens_out: event.tokens_out,
          outcome: event.outcome,
          tool_calls: event.tool_calls,
          error: event.error,
        });
      },
      onResult: (data) => {
        finalData = data;
      },
      onError: (message) => {
        streamError = message;
      },
    });

    if (stream.cancelled) {
      // The user pressed Stop: a clean idle state, not a red failure.
      resetWorkbench();
      resetProgress();
      setRunning(false);
      showToast(
        runTaskId
          ? `Investigation stopped. Trace: ${runTaskId}`
          : 'Investigation stopped.',
        { type: 'info', title: 'Stopped', timeout: 10000 },
      );
    } else if (stream.streamed) {
      if (stream.success && finalData) {
        if (finalData.status === 'needs_clarification') {
          // The plan step finished but the analyst will not guess: show the
          // question, leave Execute/Answer pending, and wait for the answer.
          pauseProgress();
          if (finalData.conversation_id) setConversation(finalData.conversation_id);
          renderClarification(finalData);
          showToast('The analyst needs one clarification before running SQL.', {
            type: 'info',
            title: 'Clarification needed',
            timeout: 10000,
          });
        } else {
          // The answer step finished: mark every step done and fill the bar.
          finishProgress();
          recordTurn(question, finalData);
          renderAnswerFromResponse(finalData);
        }
      } else {
        // Keep the failure visible on the stepper, reset the results area.
        const statuses = getProgressState().stepStatus;
        let failedIndex = statuses.indexOf('failed');
        if (failedIndex === -1) failedIndex = statuses.indexOf('running');
        if (failedIndex === -1) {
          failedIndex = Math.min(
            statuses.filter((value) => value === 'done').length,
            2,
          );
        }
        const message = streamError || stream.error || '';
        const timedOut = /wall_clock/i.test(message);
        resetWorkbench();
        failProgressStep(failedIndex, message);
        showToast(
          timedOut
            ? 'The run exceeded its wall-clock limit.'
            : message || 'An investigation failed. Please try again.',
          {
            type: 'error',
            title: timedOut ? 'Timed out' : 'Investigation failed',
            timeout: 10000,
          },
        );
      }
    } else {
      // Streaming endpoint unavailable — use the blocking request instead.
      const result = await submitQuestion(question, {
        runId,
        signal: controller.signal,
        clarification: clarification || undefined,
        conversationId: getQueryState().conversationId || undefined,
      });
      if (result.cancelled) {
        resetWorkbench();
        resetProgress();
        setRunning(false);
        showToast(
          runTaskId
            ? `Investigation stopped. Trace: ${runTaskId}`
            : 'Investigation stopped.',
          { type: 'info', title: 'Stopped', timeout: 10000 },
        );
      } else if (result.success) {
        if (result.data.status === 'needs_clarification') {
          // No progress frames on the blocking path: record the finished plan
          // step, then pause before Execute.
          completeProgressStep(0, {});
          pauseProgress();
          if (result.data.conversation_id) setConversation(result.data.conversation_id);
          renderClarification(result.data);
          showToast('The analyst needs one clarification before running SQL.', {
            type: 'info',
            title: 'Clarification needed',
            timeout: 10000,
          });
        } else {
          finishProgress();
          recordTurn(question, result.data);
          renderAnswerFromResponse(result.data);
        }
      } else {
        showToast(result.error || 'An investigation failed. Please try again.', {
          type: 'error',
          title: 'Investigation failed',
          timeout: 10000,
        });
        resetWorkbench();
      }
    }
  } catch (err) {
    console.error('[handleInvestigate] Error:', err);
    showToast('Network error: ' + err.message, {
      type: 'error',
      title: 'Network error',
      timeout: 10000,
    });
    resetProgress();
  } finally {
    activeRun = null;
    setStopVisible(false);
    decrementApiInFlight();
    submissionInProgress = false;
    if (resultsArea) {
      resultsArea.classList.remove('wb-loading');
      resultsArea.removeAttribute('aria-busy');
    }
    if (askBtn) {
      askBtn.disabled = false;
      askBtn.classList.remove('loading');
    }
  }
}

// Expose handleInvestigate globally for inline script compatibility
// (already done above)

/**
 * Wire the theme toggle and keep its icon/label in sync with the theme.
 */
function initThemeToggle() {
  const button = document.getElementById('theme-toggle');
  const icon = document.getElementById('theme-icon');
  if (!button || !icon) return;

  const render = (theme) => {
    const goingTo = theme === 'dark' ? 'light' : 'dark';
    icon.setAttribute('href', theme === 'dark' ? '#i-sun' : '#i-moon');
    button.setAttribute('aria-label', `Switch to ${goingTo} theme`);
    button.setAttribute('title', `Switch to ${goingTo} theme`);
  };

  subscribeTheme(render);
  button.addEventListener('click', () => toggleTheme());
}

// =============================================
// Bootstrap
// =============================================

initTheme();
initThemeToggle();

// Phase 2A: Safe bootstrap - initialize hooks only, preserve inline handlers
initAppState();

// Initialize navigation (navbar, health pulse, first progress step)
initNavigation({
  onViewChange: (view) => {
    if (view === 'workbench') {
      resetWorkbench();
    }
  }
});

// Initialize the workbench page with modular query panel integration.
// This registers initQueryPanel() listeners that handle preset chips and
// the ask button, working alongside (not conflicting with) the existing
// inline script handlers.
initWorkbenchPage({
  onInvestigate: handleInvestigate,
  onPresetSelect: (presetId) => {
    const map = {
      'revenue-drop': 'Why did our revenue drop this month?',
      'top-returns': 'Which product category has the highest return rate?',
      'region-fashion': 'What is the monthly order breakdown by region?',
    };
    const question = map[presetId];
    if (question) {
      setQuestion(question);
    }
  },
  onViewChange: (view) => {
    if (view === 'workbench') {
      resetWorkbench();
    }
  },
  onNavigateToTraces,
  presets: [
    { id: 'revenue-drop', question: 'Why did our revenue drop this month?' },
    { id: 'top-returns', question: 'Which product category has the highest return rate?' },
    { id: 'region-fashion', question: 'What is the monthly order breakdown by region?' },
  ]
});

// Bring back the most recent conversation, so earlier answers survive a reload.
restoreConversation();

// Expose selectTrace globally for Inspect button (inline handler in index.html:2220)
window.selectTrace = selectTrace;

/**
 * Expose switchView for navbar tabs
 */
window.switchView = switchView;