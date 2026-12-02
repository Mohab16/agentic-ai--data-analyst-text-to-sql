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
import { buildEvidenceChart, parsePreviewTable } from '../../utils/charts.js';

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

function renderQueryCard(query) {
  const isError = query.status === 'error';
  const statusClass = isError ? 'error' : 'ok';
  const statusText = isError ? 'Error' : 'Success';
  const durationMs = query.duration_ms || 0;
  const rowCount = typeof query.row_count === 'number' ? query.row_count : null;
  const columns = Array.isArray(query.columns) ? query.columns : [];
  const hasPreview = typeof query.preview === 'string' && query.preview.trim() !== '';

  const chart = !isError && hasPreview ? buildEvidenceChart(columns, query.preview) : null;
  const chartHtml = chart
    ? `
      <figure class="wb-sql-chart">
        <figcaption class="wb-chart-caption">${escapeHtml(chart.caption)}</figcaption>
        ${chart.svg}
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
function renderSqlTab(investigationData, onScrollToSql) {
  const list = $('#sql-list');
  const count = $('#sql-count');
  const queries = investigationData && investigationData.queries ? investigationData.queries : [];

  if (!queries.length) {
    if (count) setText(count, '0 queries');
    if (list) list.innerHTML = emptyStateHtml();
    return '';
  }

  if (count) {
    setText(count, `${queries.length} ${queries.length === 1 ? 'query' : 'queries'}`);
  }

  const html = queries.map(renderQueryCard).join('');
  if (list) list.innerHTML = html;
  return html;
}

/**
 * Initialize the SQL tab.
 */
function initSqlTab() {
  // Interactivity is delegated through the inline handlers on each card header.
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
function updateSqlTab(investigationData, onScrollToSql) {
  return renderSqlTab(investigationData, onScrollToSql);
}

export { renderSqlTab, initSqlTab, toggleSqlCard, scrollToSql, updateSqlTab };
