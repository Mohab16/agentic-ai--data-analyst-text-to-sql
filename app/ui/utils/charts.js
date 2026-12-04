/**
 * utils/charts.js
 *
 * Deterministic inline-SVG charts built from a query's preview rows.
 *
 * Deliberately conservative rules — a chart is only drawn when the data is
 * unambiguous:
 *   - a header plus at least two usable data rows;
 *   - exactly one numeric column (anything else is skipped);
 *   - a date/time-like label column becomes a line chart, otherwise a
 *     horizontal bar chart (only for non-negative values).
 *
 * All text comes from SQL results, so it is escaped before it reaches the SVG.
 */

import { escapeHtml } from './dom.js';

const MAX_BAR_ROWS = 8;
const MAX_LINE_POINTS = 12;

/** Parse a pipe-delimited preview cell into a number, or null. */
function toNumber(cell) {
  if (cell === null || cell === undefined) return null;
  let s = String(cell).trim();
  if (!s) return null;
  const negative = /^\((.*)\)$/.test(s); // (1,234) accounting style
  s = s.replace(/[(),$€£¥%\s]/g, '');
  if (!/^-?\d*\.?\d+$/.test(s)) return null;
  const n = Number(s);
  if (!Number.isFinite(n)) return null;
  return negative ? -n : n;
}

function looksTemporal(name, values) {
  if (/date|time|month|week|quarter|year|day/i.test(name || '')) return true;
  const present = values.filter((v) => v !== null && String(v).trim() !== '');
  if (!present.length) return false;
  return present.every((v) => /^\d{4}(-\d{2}(-\d{2})?)?$/.test(String(v).trim()));
}

/**
 * Turn a query preview into `{ header, rows }`.
 *
 * @param {string[]} columns - Declared column names (preferred when they line up).
 * @param {string} preview - Header line + ` | `-delimited rows.
 * @returns {{header: string[], rows: string[][]}|null}
 */
export function parsePreviewTable(columns, preview) {
  const lines = String(preview || '')
    .split('\n')
    .map((line) => line.replace(/\r$/, ''))
    .filter((line) => line.trim() !== '');
  if (lines.length < 2) return null;

  // Drop a trailing "(N more rows)" note.
  if (/^\(\d[\d,]* more rows?\)$/i.test(lines[lines.length - 1].trim())) {
    lines.pop();
  }
  if (lines.length < 2) return null;

  const header = lines[0].split(' | ').map((h) => h.trim());
  const rows = lines
    .slice(1)
    .map((line) => line.split(' | ').map((cell) => cell.trim()))
    .filter((cells) => cells.length === header.length);
  if (rows.length < 2) return null;

  if (Array.isArray(columns) && columns.length === header.length) {
    return { header: columns.map(String), rows };
  }
  return { header, rows };
}

function truncate(text, max) {
  const s = String(text);
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

/**
 * A value a reader can tell apart from its neighbours: two decimals are not
 * enough for a rate (0.0645 would read as 0.06), and cents do not matter for a
 * revenue bar.
 */
function formatValue(n) {
  const abs = Math.abs(n);
  if (abs === 0) return '0';
  const digits = abs >= 1000 ? 1 : abs >= 0.01 ? 4 : 5;
  return n.toLocaleString(undefined, { maximumFractionDigits: digits });
}

function horizontalBars(labelHeader, valueHeader, pairs, temporal) {
  // A ranking reads best sorted; a time series must keep its order.
  const ordered = temporal
    ? [...pairs]
    : [...pairs].sort((a, b) => b.value - a.value);
  const shown = ordered.length > MAX_BAR_ROWS ? ordered.slice(0, MAX_BAR_ROWS) : ordered;

  const w = 340;
  const rowH = 26;
  const gap = 8;
  const padL = 104;
  const padR = 66;
  const padT = 6;
  const h = padT + shown.length * (rowH + gap) - gap;
  const trackW = w - padL - padR;
  // Scale to the largest value on screen. A floor of 1 would make every bar in a
  // rate chart (values below 1) an invisible sliver.
  const maxAbs = Math.max(...shown.map((p) => Math.abs(p.value))) || 1;

  const rows = shown
    .map((p, i) => {
      const y = padT + i * (rowH + gap);
      const barW = Math.max(3, (Math.abs(p.value) / maxAbs) * trackW);
      return `
        <g class="chart-row">
          <text class="chart-label" x="${padL - 10}" y="${y + rowH * 0.5}" dominant-baseline="middle" text-anchor="end">${escapeHtml(truncate(p.label, 18))}</text>
          <rect class="chart-track" x="${padL}" y="${y + 4}" width="${trackW}" height="${rowH - 8}" rx="4"></rect>
          <rect class="chart-bar" x="${padL}" y="${y + 4}" width="${barW.toFixed(1)}" height="${rowH - 8}" rx="4"></rect>
          <text class="chart-value" x="${(padL + barW + 8).toFixed(1)}" y="${y + rowH * 0.5}" dominant-baseline="middle">${escapeHtml(formatValue(p.value))}</text>
        </g>`;
    })
    .join('');

  return {
    type: 'bar',
    caption: `${valueHeader} by ${labelHeader}`,
    svg: `<svg class="wb-chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="${escapeHtml(valueHeader)} by ${escapeHtml(labelHeader)}" preserveAspectRatio="xMinYMin meet">${rows}</svg>`,
  };
}

function lineChart(labelHeader, valueHeader, pairs, temporal) {
  const ordered = temporal
    ? [...pairs].sort((a, b) => String(a.label).localeCompare(String(b.label)))
    : pairs;
  const shown = ordered.slice(0, MAX_LINE_POINTS);
  const w = 340;
  const h = 132;
  const padL = 40;
  const padR = 14;
  const padT = 16;
  const padB = 26;
  const vals = shown.map((p) => p.value);
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const range = hi - lo || 1;
  const innerW = w - padL - padR;
  const innerH = h - padT - padB;
  const baseY = padT + innerH;
  const xAt = (i) =>
    padL + (shown.length === 1 ? innerW / 2 : (i * innerW) / (shown.length - 1));
  const yAt = (v) => padT + (1 - (v - lo) / range) * innerH;

  const points = shown.map((p, i) => `${xAt(i).toFixed(1)},${yAt(p.value).toFixed(1)}`);
  const area = `${padL},${baseY.toFixed(1)} ${points.join(' ')} ${(padL + innerW).toFixed(1)},${baseY.toFixed(1)}`;
  const dots = shown
    .map((p, i) => `<circle class="chart-dot" cx="${xAt(i).toFixed(1)}" cy="${yAt(p.value).toFixed(1)}" r="2.6"></circle>`)
    .join('');
  const first = shown[0];
  const last = shown[shown.length - 1];

  return {
    type: 'line',
    caption: `${valueHeader} over ${labelHeader}`,
    svg: `
      <svg class="wb-chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="${escapeHtml(valueHeader)} over ${escapeHtml(labelHeader)}" preserveAspectRatio="xMinYMin meet">
        <line class="chart-axis" x1="${padL}" y1="${baseY.toFixed(1)}" x2="${(padL + innerW).toFixed(1)}" y2="${baseY.toFixed(1)}"></line>
        <polygon class="chart-area" points="${area}"></polygon>
        <polyline class="chart-line" points="${points.join(' ')}"></polyline>
        ${dots}
        <text class="chart-axis-label" x="${padL}" y="${(h - 8).toFixed(0)}" text-anchor="start">${escapeHtml(truncate(first.label, 14))}</text>
        <text class="chart-axis-label" x="${(padL + innerW).toFixed(1)}" y="${(h - 8).toFixed(0)}" text-anchor="end">${escapeHtml(truncate(last.label, 14))}</text>
        <text class="chart-value" x="${padL}" y="${(padT - 3).toFixed(1)}">${escapeHtml(formatValue(hi))}</text>
        <text class="chart-value" x="${padL}" y="${baseY.toFixed(1)}">${escapeHtml(formatValue(lo))}</text>
      </svg>`,
  };
}

/**
 * A chart's data, or null when the preview is not chartable.
 * Exactly one numeric column is required; the first other column is the label.
 */
function chartData(columns, preview) {
  const parsed = parsePreviewTable(columns, preview);
  if (!parsed) return null;
  const { header, rows } = parsed;
  if (header.length < 2 || rows.length < 2) return null;

  // Exactly one numeric column. More than one is a table, not a chart.
  const numericCols = [];
  for (let c = 0; c < header.length; c += 1) {
    if (rows.every((r) => toNumber(r[c]) !== null)) numericCols.push(c);
  }
  if (numericCols.length !== 1) return null;
  const valueCol = numericCols[0];

  // Of the non-numeric columns, exactly one may vary. `period | region | value`
  // varies in two places, so flattening it onto one axis would be misleading.
  const others = header.map((_, c) => c).filter((c) => c !== valueCol);
  const varying = others.filter((c) => new Set(rows.map((r) => r[c])).size > 1);
  if (varying.length > 1) return null;
  const labelCol = varying.length === 1 ? varying[0] : others[0];
  if (labelCol === undefined) return null;

  // A label that repeats cannot identify one value.
  const labels = rows.map((r) => String(r[labelCol] ?? ''));
  if (new Set(labels).size !== labels.length) return null;

  const pairs = rows
    .map((r) => ({ label: r[labelCol] ?? '', value: toNumber(r[valueCol]) }))
    .filter((p) => p.value !== null);
  if (pairs.length < 2) return null;

  return { header, labelCol, valueCol, pairs };
}

/**
 * The type the data implies: a temporal label is a line, a negative value is a
 * line (bars are drawn from zero), everything else is a bar.
 */
export function pickChartType(columns, preview) {
  const data = chartData(columns, preview);
  if (!data) return null;
  const temporal = looksTemporal(
    data.header[data.labelCol],
    data.pairs.map((p) => p.label)
  );
  if (temporal || data.pairs.some((p) => p.value < 0)) return 'line';
  return 'bar';
}

/**
 * Build a chart of a requested type, or null when the data is not chartable.
 *
 * @param {string[]} columns
 * @param {string} preview
 * @param {'bar'|'line'|null} [type] - null uses the data's implied type
 * @returns {{type: 'bar'|'line', caption: string, svg: string}|null}
 */
export function buildChart(columns, preview, type = null) {
  const data = chartData(columns, preview);
  if (!data) return null;
  const labelHeader = data.header[data.labelCol];
  const valueHeader = data.header[data.valueCol];
  const temporal = looksTemporal(labelHeader, data.pairs.map((p) => p.label));
  const chosen = type === 'bar' || type === 'line' ? type : pickChartType(columns, preview);
  if (chosen === 'line') {
    return lineChart(labelHeader, valueHeader, data.pairs, temporal);
  }
  return horizontalBars(labelHeader, valueHeader, data.pairs, temporal);
}

/**
 * Build an evidence chart for a query, or null when the data is ambiguous.
 *
 * @param {string[]} columns
 * @param {string} preview
 * @returns {{type: 'bar'|'line', caption: string, svg: string}|null}
 */
export function buildEvidenceChart(columns, preview) {
  return buildChart(columns, preview, null);
}
