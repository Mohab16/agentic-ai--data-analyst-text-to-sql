/**
 * components/organisms/sql-tab.js
 *
 * SQL Queries tab — the executed SQL statements with their result previews.
 * Each query is a collapsible card: status, row count, duration, the SQL, an
 * optional inline-SVG evidence chart, and the result table.
 *
 * Model/SQL-derived text is always escaped before it reaches the DOM.
 */

import { $, setText, escapeHtml } from '../../utils/dom.js';
import { buildChart, parsePreviewTable, pickChartType } from '../../utils/charts.js';
import { downloadText, safeFilename, svgToPng, toCsv } from '../../utils/export.js';

// The queries currently rendered, so a delegated control can find its data.
let currentQueries = [];

function emptyStateHtml() {
  return `
    <div class="wb-empty-state">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
        <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/>
        <polyline points="14 2 14 8 20 8"/>
      </svg>
      <p>No queries executed yet</p>
    </div>
  `;
}

function renderResultTable(columns, preview) {
  const parsed = parsePreviewTable(columns, preview);
  if (!parsed) return '';
  const { header, rows } = parsed;

  return `
    <div class="wb-sql-result">
      <div class="wb-sql-result-label">
        Sample rows
        <span class="wb-sql-result-count">${rows.length}</span>
        <button type="button" class="wb-mini-btn" data-export-csv title="Download these rows as CSV">CSV</button>
      </div>
      <div class="wb-sql-table-wrap">
        <table class="wb-sql-table">
          <thead><tr>${header.map((h) => `<th>${escapeHtml(h)}</th>`).join('')}</tr></thead>
          <tbody>${rows.map((row) => `<tr>${row.map((cell) => `<td>${escapeHtml(cell)}</td>`).join('')}</tr>`).join('')}</tbody>
        </table>
      </div>
    </div>
  `;
}

function renderQueryCard(query, cited = false) {
  const isError = query.status === 'error';
  const statusClass = isError ? 'error' : 'ok';
  const statusText = isError ? 'Error' : 'Success';
  const durationMs = query.duration_ms || 0;
  const rowCount = typeof query.row_count === 'number' ? query.row_count : null;
  const columns = Array.isArray(query.columns) ? query.columns : [];
  const hasPreview = typeof query.preview === 'string' && query.preview.trim() !== '';

  // A chart is drawn only for a query the answer cites: an intermediate query
  // can be chartable and still have nothing to do with the question.
  const chartType = !isError && hasPreview && cited ? pickChartType(columns, query.preview) : null;
  const chart = chartType ? buildChart(columns, query.preview, chartType) : null;
  const chartHtml = chart
    ? `
      <figure class="wb-sql-chart" data-chart>
        <div class="wb-chart-toolbar">
          <figcaption class="wb-chart-caption">${escapeHtml(chart.caption)}</figcaption>
          <div class="wb-chart-actions" role="group" aria-label="Chart controls">
            <button type="button" class="wb-mini-btn wb-chart-type${chartType === 'bar' ? ' is-active' : ''}" data-chart-type="bar" aria-pressed="${chartType === 'bar'}">Bar</button>
            <button type="button" class="wb-mini-btn wb-chart-type${chartType === 'line' ? ' is-active' : ''}" data-chart-type="line" aria-pressed="${chartType === 'line'}">Line</button>
            <button type="button" class="wb-mini-btn" data-export-png title="Download this chart as a PNG">PNG</button>
          </div>
        </div>
        <div class="wb-chart-svg" data-chart-svg>${chart.svg}</div>
      </figure>`
    : '';
  const tableHtml = !isError && hasPreview ? renderResultTable(columns, query.preview) : '';

  return `
    <article class="wb-sql-card" id="sql-card-${escapeHtml(query.id)}" data-query-id="${escapeHtml(query.id)}">
      <header class="wb-sql-card-header" role="button" tabindex="0" aria-expanded="false"
        onclick="event.stopPropagation(); toggleSqlCard(this.closest('.wb-sql-card').dataset.queryId)"
        onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();toggleSqlCard(this.closest('.wb-sql-card').dataset.queryId);}">
        <span class="wb-sql-id">${escapeHtml(query.id)}</span>
        <div class="wb-sql-meta">
          <span class="wb-sql-status ${statusClass}">${statusText}</span>
          ${rowCount !== null ? `<span class="wb-sql-stat">${escapeHtml(String(rowCount))} ${rowCount === 1 ? 'row' : 'rows'}</span>` : ''}
          ${query.truncated ? '<span class="wb-sql-stat wb-sql-warn">truncated</span>' : ''}
          <span class="wb-sql-stat">${escapeHtml(String(durationMs))} ms</span>
          <svg class="icon icon-sm wb-sql-toggle" aria-hidden="true"><use href="#i-chevron-down"></use></svg>
        </div>
      </header>
      <div class="wb-sql-body">
        <pre class="wb-sql-query"><code>${escapeHtml(query.sql)}</code></pre>
        ${chartHtml}
        ${tableHtml}
        ${query.error_message ? `<div class="wb-sql-error">${escapeHtml(query.error_message)}</div>` : ''}
      </div>
    </article>
  `;
}

/**
 * Render the SQL tab.
 *
 * @param {Object} investigationData - `{ queries: QueryRecord[] }`
 * @param {Function} [onScrollToSql] - accepted for API compatibility
 * @returns {string} the rendered HTML
 */
function renderSqlTab(investigationData, onScrollToSql, citedIds) {
  const list = $('#sql-list');
  const count = $('#sql-count');
  const queries = investigationData && investigationData.queries ? investigationData.queries : [];
  const cited = citedIds instanceof Set ? citedIds : new Set(citedIds || []);
  currentQueries = queries;

  if (!queries.length) {
    if (count) setText(count, '0 queries');
    if (list) list.innerHTML = emptyStateHtml();
    return '';
  }

  if (count) {
    setText(count, `${queries.length} ${queries.length === 1 ? 'query' : 'queries'}`);
  }

  const html = queries
    .map((query) => renderQueryCard(query, cited.has(query.id)))
    .join('');
  if (list) list.innerHTML = html;
  return html;
}

function findQuery(queryId) {
  return currentQueries.find((query) => query.id === queryId) || null;
}

/** Re-render a card's chart as bar or line, and move the pressed state. */
function applyChartType(card, query, type) {
  const chart = buildChart(query.columns || [], query.preview || '', type);
  if (!chart) return;
  const holder = card.querySelector('[data-chart-svg]');
  if (holder) holder.innerHTML = chart.svg;
  const caption = card.querySelector('.wb-chart-caption');
  if (caption) caption.textContent = chart.caption;
  card.querySelectorAll('[data-chart-type]').forEach((button) => {
    const active = button.dataset.chartType === type;
    button.classList.toggle('is-active', active);
    button.setAttribute('aria-pressed', String(active));
  });
}

/** Download one query's sample rows as CSV. */
function exportQueryCsv(query) {
  const parsed = parsePreviewTable(query.columns || [], query.preview || '');
  if (!parsed) return false;
  downloadText(
    toCsv(parsed.header, parsed.rows),
    `${safeFilename(query.id)}.csv`,
    'text/csv;charset=utf-8'
  );
  return true;
}

/** Download one card's chart as a PNG. */
function exportChartPng(card, query) {
  const svg = card.querySelector('[data-chart-svg] svg');
  if (!svg) return false;
  return svgToPng(svg, `${safeFilename(query.id)}-chart.png`);
}

function onSqlListClick(event) {
  const card = event.target.closest('.wb-sql-card');
  if (!card) return;
  const query = findQuery(card.dataset.queryId);
  if (!query) return;

  const typeButton = event.target.closest('[data-chart-type]');
  if (typeButton) {
    event.preventDefault();
    event.stopPropagation();
    applyChartType(card, query, typeButton.dataset.chartType);
    return;
  }
  if (event.target.closest('[data-export-csv]')) {
    event.preventDefault();
    event.stopPropagation();
    exportQueryCsv(query);
    return;
  }
  if (event.target.closest('[data-export-png]')) {
    event.preventDefault();
    event.stopPropagation();
    exportChartPng(card, query);
  }
}

/**
 * Initialize the SQL tab.
 *
 * The controls live inside each card, so one delegated listener covers every
 * card and survives a re-render of the list.
 */
function initSqlTab() {
  const list = $('#sql-list');
  if (list && !list.dataset.exportWired) {
    list.dataset.exportWired = '1';
    list.addEventListener('click', onSqlListClick);
  }
}

function findSqlCard(queryId) {
  return (
    Array.from(document.querySelectorAll('#sql-list .wb-sql-card')).find(
      (card) => card.dataset.queryId === queryId
    ) || null
  );
}

/**
 * Toggle a SQL card open/closed.
 *
 * @param {string} queryId
 */
function toggleSqlCard(queryId) {
  const card = findSqlCard(queryId);
  if (!card) return;
  const open = card.classList.toggle('open');
  const header = card.querySelector('.wb-sql-card-header');
  if (header) header.setAttribute('aria-expanded', String(open));
}

/**
 * Scroll to a SQL card and open it.
 *
 * @param {string} queryId
 */
function scrollToSql(queryId) {
  const card = findSqlCard(queryId);
  if (!card) return;
  card.scrollIntoView({ behavior: 'smooth', block: 'center' });
  card.classList.add('open');
  const header = card.querySelector('.wb-sql-card-header');
  if (header) header.setAttribute('aria-expanded', 'true');
}

/**
 * Update the SQL tab with new investigation data.
 */
function updateSqlTab(investigationData, onScrollToSql, citedIds) {
  return renderSqlTab(investigationData, onScrollToSql, citedIds);
}

export { renderSqlTab, initSqlTab, toggleSqlCard, scrollToSql, updateSqlTab };
