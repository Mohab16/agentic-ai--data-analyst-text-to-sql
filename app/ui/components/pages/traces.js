/**
 * components/pages/traces.js
 *
 * Traces view — a two-pane execution-trace browser:
 *   - left: searchable list of traces (newest first);
 *   - right: the selected trace's summary and collapsible step timeline.
 *
 * DOM contract (kept stable for index.js and inline handlers):
 *   #trace-list, #trace-search, #refresh-trace-btn, #trace-title,
 *   #trace-details, .trace-card, .step-card, .step-card-header,
 *   .step-raw-toggle, #step-body-N, #raw-step-N, .step-collapsed, .visible.
 *
 * Trace-derived text is always escaped before it reaches the DOM.
 */

import { $, on, setText, hasClass, debounce, nodelistToArray, escapeHtml } from '../../utils/dom.js';
import { listTraces, getTrace } from '../../api/client.js';

// ---------------------------------------------------------------------------
// Formatting helpers
// ---------------------------------------------------------------------------

function formatDateTime(epochSeconds) {
  const ms = Number(epochSeconds) * 1000;
  if (!Number.isFinite(ms)) return 'Unknown time';
  return new Date(ms).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function formatDuration(ms) {
  const value = Number(ms) || 0;
  return value >= 1000 ? `${(value / 1000).toFixed(2)}s` : `${Math.round(value)}ms`;
}

function formatNumber(value) {
  return (Number(value) || 0).toLocaleString();
}

// ---------------------------------------------------------------------------
// Loading skeletons
// ---------------------------------------------------------------------------

function traceListSkeleton(count = 5) {
  return Array.from({ length: count })
    .map(
      () => `
      <div class="tr-skeleton-card" aria-hidden="true">
        <div class="skeleton sk-line" style="width: 68%"></div>
        <div class="skeleton sk-line sk-sm" style="width: 42%; margin-top: 8px"></div>
      </div>`
    )
    .join('');
}

function traceDetailSkeleton() {
  const stats = Array.from({ length: 5 })
    .map(
      () => `
      <div class="tr-stat">
        <div class="skeleton sk-line sk-sm" style="width: 55%"></div>
        <div class="skeleton sk-line sk-lg" style="width: 42%; margin-top: 8px"></div>
      </div>`
    )
    .join('');
  const steps = Array.from({ length: 3 })
    .map(
      () => `
      <div class="step-card" aria-hidden="true">
        <div class="step-card-header">
          <div class="skeleton sk-dot"></div>
          <div class="sk-grow">
            <div class="skeleton sk-line" style="width: 34%"></div>
            <div class="skeleton sk-line sk-sm" style="width: 24%; margin-top: 6px"></div>
          </div>
          <div class="skeleton sk-line sk-sm" style="width: 64px"></div>
        </div>
        <div class="step-card-body">
          <div class="skeleton sk-line" style="width: 78%"></div>
          <div class="skeleton sk-line" style="width: 56%; margin-top: 10px"></div>
        </div>
      </div>`
    )
    .join('');
  return `<div class="tr-summary">${stats}</div><div class="tr-steps">${steps}</div>`;
}

// ---------------------------------------------------------------------------
// Static page skeleton
// ---------------------------------------------------------------------------

function renderTracesPage() {
  return `
    <aside class="tr-sidebar">
      <div class="tr-sidebar-head">
        <div class="tr-sidebar-title">
          <h3>Traces</h3>
          <span class="tr-count" id="trace-count">—</span>
        </div>
        <button id="refresh-trace-btn" class="btn btn-ghost btn-sm" type="button">
          <svg class="icon icon-sm" aria-hidden="true"><use href="#i-refresh"></use></svg>
          Refresh
        </button>
        <div class="tr-search">
          <svg class="icon icon-sm tr-search-icon" aria-hidden="true"><use href="#i-search"></use></svg>
          <input id="trace-search" class="input tr-search-input" type="text" placeholder="Filter by task id…" autocomplete="off" aria-label="Filter traces by task id">
        </div>
      </div>
      <div id="trace-list" class="tr-list">Loading traces…</div>
    </aside>

    <main class="tr-main">
      <header class="tr-detail-head">
        <div class="tr-detail-title">
          <span class="tr-detail-eyebrow">Trace</span>
          <h3 id="trace-title">Select a trace</h3>
        </div>
      </header>
      <div id="trace-details" class="tr-details">
        <div class="tr-empty">
          <svg class="icon icon-lg" aria-hidden="true"><use href="#i-timeline"></use></svg>
          <p>Select a trace from the list to view its execution steps.</p>
        </div>
      </div>
    </main>
  `;
}

// ---------------------------------------------------------------------------
// Initialization
// ---------------------------------------------------------------------------

let initTracesPagePromise = null;
let initTracesPageInitialized = false;

async function initTracesPage({ onTraceSelect }) {
  if (initTracesPageInitialized) return Promise.resolve();
  if (initTracesPagePromise) return initTracesPagePromise;

  initTracesPagePromise = (async () => {
    try {
      $('#view-traces').innerHTML = renderTracesPage();

      const traceSearch = $('#trace-search');
      if (traceSearch) {
        const debouncedFilter = debounce(filterTraces, 250);
        on(traceSearch, 'input', () => debouncedFilter());
      }

      const traceList = $('#trace-list');
      if (traceList) {
        on(traceList, 'click', (e) => {
          const card = e.target.closest('.trace-card');
          if (card && traceList.contains(card)) {
            const taskId = card.dataset.taskId;
            if (taskId && onTraceSelect) {
              e.preventDefault();
              onTraceSelect(taskId, card);
            }
          }
        });
      }

      const traceDetails = $('#trace-details');
      if (traceDetails) {
        on(traceDetails, 'click', (e) => {
          const rawToggle = e.target.closest('.step-raw-toggle');
          if (rawToggle) {
            e.stopPropagation();
            toggleRawJson(rawToggle.dataset.rawId);
            return;
          }
          const header = e.target.closest('.step-card-header');
          if (header) {
            const card = header.closest('.step-card');
            const idx = card ? parseInt(card.dataset.step, 10) : NaN;
            if (!Number.isNaN(idx)) toggleStepCard(idx);
          }
        });
        on(traceDetails, 'keydown', (e) => {
          if (e.key !== 'Enter' && e.key !== ' ') return;
          const header = e.target.closest('.step-card-header');
          if (!header) return;
          e.preventDefault();
          const card = header.closest('.step-card');
          const idx = card ? parseInt(card.dataset.step, 10) : NaN;
          if (!Number.isNaN(idx)) toggleStepCard(idx);
        });
      }

      const refreshBtn = $('#refresh-trace-btn');
      if (refreshBtn) on(refreshBtn, 'click', loadTraceList);

      await loadTraceList();
      initTracesPageInitialized = true;
    } catch (err) {
      initTracesPagePromise = null;
      initTracesPageInitialized = false;
      console.error('[traces] initTracesPage failed:', err);
      throw err;
    }
  })();

  return initTracesPagePromise;
}

// ---------------------------------------------------------------------------
// Trace list
// ---------------------------------------------------------------------------

function setTraceCount(text) {
  const count = $('#trace-count');
  if (count) setText(count, text);
}

async function loadTraceList() {
  const list = $('#trace-list');
  if (list) {
    list.setAttribute('aria-busy', 'true');
    list.innerHTML = traceListSkeleton();
  }
  try {
    const result = await listTraces();
    if (result.success && result.traces) {
      renderTraceListDOM(result.traces, list);
    } else {
      setTraceCount('0');
      if (list) {
        list.innerHTML = `<div class="tr-empty tr-empty-sm"><p>Could not load traces.</p></div>`;
      }
    }
  } catch (err) {
    console.error('Failed to load traces:', err);
    setTraceCount('—');
    if (list) {
      list.innerHTML = `<div class="tr-empty tr-empty-sm tr-error"><p>Failed to load traces.</p></div>`;
    }
  } finally {
    if (list) list.removeAttribute('aria-busy');
  }
}

function renderTraceListDOM(traces, container) {
  if (!container) return;

  if (!traces || !traces.length) {
    setTraceCount('0');
    container.innerHTML = `<div class="tr-empty tr-empty-sm"><p>No traces yet.</p></div>`;
    return;
  }

  setTraceCount(`${traces.length}`);
  container.innerHTML = traces
    .map(
      (trace) => `
      <button class="trace-card" type="button" data-task-id="${escapeHtml(trace.task_id)}">
        <span class="trace-card-id">${escapeHtml(trace.task_id)}</span>
        <span class="trace-card-time">${escapeHtml(formatDateTime(trace.created_at))}</span>
      </button>`
    )
    .join('');
}

function filterTraces() {
  const search = $('#trace-search');
  const container = $('#trace-list');
  if (!search || !container) return;

  const query = search.value.trim().toLowerCase();
  const cards = nodelistToArray(container.querySelectorAll('.trace-card'));
  let visible = 0;
  cards.forEach((card) => {
    const match = (card.dataset.taskId || '').toLowerCase().includes(query);
    card.style.display = match ? '' : 'none';
    if (match) visible += 1;
  });

  let empty = container.querySelector('.tr-filter-empty');
  if (!visible && cards.length) {
    if (!empty) {
      empty = document.createElement('div');
      empty.className = 'tr-empty tr-empty-sm tr-filter-empty';
      empty.innerHTML = '<p>No traces match your filter.</p>';
      container.appendChild(empty);
    }
  } else if (empty) {
    empty.remove();
  }
}

// ---------------------------------------------------------------------------
// Trace detail
// ---------------------------------------------------------------------------

function stepStatus(step) {
  const isError = step.outcome === 'error' || Boolean(step.error);
  return isError ? { isError, cls: 'error', label: 'Error' } : { isError, cls: 'ok', label: 'Success' };
}

function renderTraceDetails(steps) {
  const container = $('#trace-details');
  if (!container) return;

  if (!steps || steps.length === 0) {
    container.innerHTML = `<div class="tr-empty"><p>No steps found for this trace.</p></div>`;
    return;
  }

  let totalTokensIn = 0;
  let totalTokensOut = 0;
  let totalMs = 0;
  let errors = 0;
  steps.forEach((s) => {
    totalTokensIn += s.tokens_in || 0;
    totalTokensOut += s.tokens_out || 0;
    totalMs += s.duration_ms || 0;
    if (stepStatus(s).isError) errors += 1;
  });

  const cancelled = steps.some((step) => step.step_id === 'cancel');
  const statusLabel = cancelled
    ? 'Stopped'
    : errors
      ? `Completed · ${errors} error${errors === 1 ? '' : 's'}`
      : 'Completed';

  const summary = `
    <div class="tr-summary">
      <div class="tr-stat">
        <span class="tr-stat-label">Steps</span>
        <span class="tr-stat-value">${steps.length}</span>
      </div>
      <div class="tr-stat">
        <span class="tr-stat-label">Duration</span>
        <span class="tr-stat-value">${escapeHtml(formatDuration(totalMs))}</span>
      </div>
      <div class="tr-stat">
        <span class="tr-stat-label">Prompt tokens</span>
        <span class="tr-stat-value">${escapeHtml(formatNumber(totalTokensIn))}</span>
      </div>
      <div class="tr-stat">
        <span class="tr-stat-label">Completion tokens</span>
        <span class="tr-stat-value">${escapeHtml(formatNumber(totalTokensOut))}</span>
      </div>
      <div class="tr-stat">
        <span class="tr-stat-label">Status</span>
        <span class="tr-status-pill ${cancelled || errors ? 'error' : 'ok'}">${escapeHtml(statusLabel)}</span>
      </div>
    </div>
  `;

  const cards = steps.map((step, idx) => renderStepCard(step, idx)).join('');
  container.innerHTML = `${summary}<ol class="tr-steps">${cards}</ol>`;
}

function renderArtifact(step) {
  const artifact = step && step.artifact;
  if (!artifact || typeof artifact !== 'object') return '';

  const rows = [];
  const push = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    rows.push(
      `<div class="step-detail-item"><dt class="step-detail-label">${escapeHtml(label)}</dt>` +
        `<dd class="step-detail-value">${escapeHtml(String(value))}</dd></div>`
    );
  };

  if (step.step_id === 'plan') {
    push('Metric', artifact.metric_definition);
    if (artifact.timeframe) {
      push('Timeframe', `${artifact.timeframe.start || '?'} → ${artifact.timeframe.end || '?'}`);
    }
    push('Metric type', artifact.metric_type);
    if (Array.isArray(artifact.checks)) push('Checks', artifact.checks.length);
  } else if (step.step_id === 'investigate') {
    push('Stop reason', artifact.stop_reason);
    if (Array.isArray(artifact.findings)) push('Findings', artifact.findings.length);
    if (Array.isArray(artifact.queries)) push('Queries', artifact.queries.length);
  } else if (step.step_id === 'answer') {
    push('Headline', artifact.headline);
    push(
      'Confidence',
      typeof artifact.confidence_score === 'number'
        ? `${artifact.confidence} (${artifact.confidence_score}/100)`
        : artifact.confidence
    );
  }

  const summary = rows.length
    ? `<dl class="step-details-grid">${rows.join('')}</dl>`
    : '';
  const problems = renderQueryProblems(artifact);

  if (!summary && !problems) return '';
  return `<div class="step-artifact">
      <div class="step-detail-label">Artifact</div>
      ${summary}
      ${problems}
    </div>`;
}

function renderQueryProblems(artifact) {
  if (!artifact || !Array.isArray(artifact.queries)) return '';
  const failed = artifact.queries.filter((query) => query && query.status === 'error');
  if (!failed.length) return '';

  return failed
    .map((query) => {
      const reason = [query.error_kind, query.error_message].filter(Boolean).join(': ');
      const sql = query.sql
        ? `<pre class="step-raw-json visible">${escapeHtml(String(query.sql).slice(0, 400))}</pre>`
        : '';
      return `<div class="step-error-detail"><strong>${escapeHtml(String(query.id || 'query'))}</strong> ${escapeHtml(reason || 'failed')}${sql}</div>`;
    })
    .join('');
}

function renderStepCard(step, idx) {
  const status = stepStatus(step);
  const rawId = `raw-step-${idx}`;
  const toolCalls = Array.isArray(step.tool_calls) ? step.tool_calls : [];

  const toolsHtml = toolCalls.length
    ? `<div class="step-tools">
         <span class="step-detail-label">Tools</span>
         <div class="step-tool-list">${toolCalls.map((tc) => `<span class="tool-chip">${escapeHtml(tc)}</span>`).join('')}</div>
       </div>`
    : '';

  const errorHtml = step.error
    ? `<div class="step-error-detail">${escapeHtml(step.error)}</div>`
    : '';

  const artifactHtml = renderArtifact(step);

  const startedAt = step.started_at ? new Date(step.started_at).toLocaleString() : '—';

  return `
    <li class="step-card step-${status.cls}" data-step="${idx}">
      <div class="step-card-header" role="button" tabindex="0" aria-expanded="true">
        <span class="step-index">${idx + 1}</span>
        <div class="step-card-title">
          <span class="step-agent">${escapeHtml(step.agent || 'Unknown')}</span>
          <span class="step-id">${escapeHtml(step.step_id || 'unknown')}</span>
        </div>
        <div class="step-card-meta">
          <span class="step-status ${status.cls}">${status.label}</span>
          <span class="step-duration">${escapeHtml(formatDuration(step.duration_ms))}</span>
          <svg class="icon icon-sm step-toggle" aria-hidden="true"><use href="#i-chevron-down"></use></svg>
        </div>
      </div>
      <div class="step-card-body" id="step-body-${idx}">
        <dl class="step-details-grid">
          <div class="step-detail-item">
            <dt class="step-detail-label">Model</dt>
            <dd class="step-detail-value">${escapeHtml(step.model || '—')}</dd>
          </div>
          <div class="step-detail-item">
            <dt class="step-detail-label">Started</dt>
            <dd class="step-detail-value">${escapeHtml(startedAt)}</dd>
          </div>
          <div class="step-detail-item">
            <dt class="step-detail-label">Tokens in / out</dt>
            <dd class="step-detail-value tabular">${escapeHtml(formatNumber(step.tokens_in))} / ${escapeHtml(formatNumber(step.tokens_out))}</dd>
          </div>
          <div class="step-detail-item">
            <dt class="step-detail-label">Prompt hash</dt>
            <dd class="step-detail-value step-hash">${escapeHtml(step.prompt_hash || '—')}</dd>
          </div>
        </dl>
        ${toolsHtml}
        ${errorHtml}
        ${artifactHtml}
        <button class="step-raw-toggle" type="button" data-raw-id="${rawId}" aria-expanded="false">
          <svg class="icon icon-sm" aria-hidden="true"><use href="#i-code"></use></svg>
          <span>Raw JSON</span>
          <svg class="icon icon-sm raw-toggle-icon" aria-hidden="true"><use href="#i-chevron-down"></use></svg>
        </button>
        <pre class="step-raw-json" id="${rawId}">${escapeHtml(JSON.stringify(step, null, 2))}</pre>
      </div>
    </li>
  `;
}

function toggleStepCard(idx) {
  const card = $(`.step-card[data-step="${idx}"]`);
  const body = document.getElementById(`step-body-${idx}`);
  if (!card || !body) return;
  const collapsed = hasClass(card, 'step-collapsed');
  card.classList.toggle('step-collapsed', !collapsed);
  body.style.display = collapsed ? '' : 'none';
  const header = card.querySelector('.step-card-header');
  if (header) header.setAttribute('aria-expanded', String(collapsed));
}

function toggleRawJson(rawId) {
  if (!rawId) return;
  const pre = $(`#${rawId}`);
  const toggle = pre ? pre.previousElementSibling : null;
  if (!pre || !toggle) return;
  const visible = !pre.classList.contains('visible');
  pre.classList.toggle('visible', visible);
  toggle.classList.toggle('active', visible);
  toggle.setAttribute('aria-expanded', String(visible));
}

async function selectTrace(taskId, card = null) {
  if (!card) {
    const cards = document.querySelectorAll('#trace-list .trace-card');
    card = [...cards].find((c) => c.dataset.taskId === taskId) || null;
  }

  document.querySelectorAll('#trace-list .trace-card').forEach((c) => c.classList.remove('selected'));
  if (card) card.classList.add('selected');

  const title = $('#trace-title');
  if (title) setText(title, taskId);
  const details = $('#trace-details');
  if (details) {
    details.setAttribute('aria-busy', 'true');
    details.innerHTML = `<div class="tr-skeleton" aria-hidden="true">${traceDetailSkeleton()}</div>`;
  }

  try {
    const { success, data, error } = await getTrace(taskId);
    if (success && data) {
      renderTraceDetails(data);
    } else {
      $('#trace-details').innerHTML = `<div class="tr-empty tr-error"><p>${escapeHtml(error || 'Could not load this trace.')}</p></div>`;
    }
  } catch (e) {
    $('#trace-details').innerHTML = `<div class="tr-empty tr-error"><p>${escapeHtml(e.message || 'Could not load this trace.')}</p></div>`;
  } finally {
    if (details) details.removeAttribute('aria-busy');
  }
}

export {
  renderTracesPage,
  initTracesPage,
  loadTraceList,
  loadTraceList as refreshTraceList,
  renderTraceListDOM,
  renderTraceDetails,
  toggleStepCard,
  toggleRawJson,
  filterTraces,
  selectTrace,
};
