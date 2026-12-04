/**
 * utils/export.js
 *
 * Client-side export, with no third-party dependencies:
 *   - the answer as Markdown (a real download);
 *   - the answer as PDF (a print-styled page, saved with the browser's
 *     "Save as PDF" — the only dependency-free way to produce a PDF);
 *   - a query's sample rows as CSV;
 *   - an SVG chart as PNG (rasterized on a canvas).
 *
 * Model/SQL-derived text is escaped before it reaches any document.
 */

import { escapeHtml } from './dom.js';

/** A filesystem-friendly stem for a download name. */
export function safeFilename(text, fallback = 'answer') {
  const slug = String(text || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 60);
  return slug || fallback;
}

/** Download a Blob under a filename, then free the object URL. */
export function downloadBlob(blob, filename) {
  if (!blob) return;
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.style.display = 'none';
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/** Download text under a filename. */
export function downloadText(text, filename, mime = 'text/plain;charset=utf-8') {
  downloadBlob(new Blob([text], { type: mime }), filename);
}

/** RFC 4180 CSV from a header and rows. */
export function toCsv(header, rows) {
  const cell = (value) => {
    const text = value === null || value === undefined ? '' : String(value);
    return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  return [header, ...(rows || [])]
    .map((row) => (row || []).map(cell).join(','))
    .join('\r\n');
}

/** A monospaced-safe copy of text for a printable document. */
function plain(text) {
  return String(text || '')
    .replace(/[—–]/g, '-')
    .replace(/[·•]/g, '-')
    .replace(/…/g, '...');
}

function numberPair(numbers) {
  return Object.entries(numbers || {})
    .map(([key, value]) => `${key}=${value}`)
    .join(', ');
}

function confidenceLine(answer) {
  if (!answer) return '';
  const level = answer.confidence || 'unknown';
  const score =
    typeof answer.confidence_score === 'number'
      ? ` (${answer.confidence_score}/100)`
      : '';
  const reasons = (answer.confidence_reasons || [])
    .map((reason) => `  - ${reason}`)
    .join('\n');
  return `**Confidence:** ${level}${score}${reasons ? `\n${reasons}` : ''}`;
}

/**
 * The answer as Markdown: headline, prose, confidence, findings, plan, SQL,
 * assumptions and limitations, and the run facts.
 */
export function answerToMarkdown(data = {}) {
  const { question, plan, investigation, answer, task_id, settings } = data;
  const lines = [];
  const headline = (answer && answer.headline) || question || 'Answer';
  lines.push(`# ${plain(headline)}`, '');
  if (question && question !== headline) lines.push(`> ${plain(question)}`, '');
  if (answer && answer.answer) lines.push(plain(answer.answer), '');

  const conf = confidenceLine(answer);
  if (conf) lines.push(conf, '');

  const findings = (answer && answer.findings) || [];
  if (findings.length) {
    lines.push('## Findings', '');
    findings.forEach((finding, index) => {
      const numbers = numberPair(finding.numbers);
      const sources = (finding.evidence_query_ids || []).join(', ');
      const tail = [numbers && `numbers: ${numbers}`, sources && `sources: ${sources}`]
        .filter(Boolean)
        .join(' | ');
      lines.push(`${index + 1}. ${plain(finding.claim)}${tail ? ` — ${tail}` : ''}`);
    });
    lines.push('');
  }

  if (plan) {
    lines.push('## Plan', '');
    if (plan.metric_definition) lines.push(`- **Metric:** ${plain(plan.metric_definition)}`);
    const tf = plan.timeframe || {};
    if (tf.start && tf.end) {
      lines.push(`- **Timeframe:** ${tf.start} to ${tf.end} (${tf.comparison || 'none'})`);
    }
    if (tf.granularity) lines.push(`- **Granularity:** ${tf.granularity}`);
    if (plan.metric_type) lines.push(`- **Metric type:** ${plan.metric_type}`);
    (plan.checks || []).forEach((check) =>
      lines.push(`- **Check ${check.id}:** ${plain(check.question)} — ${plain(check.method)}`)
    );
    lines.push('');
  }

  const queries = (investigation && investigation.queries) || [];
  if (queries.length) {
    lines.push('## SQL', '');
    queries.forEach((query) => {
      const status = query.status === 'ok' ? `${query.row_count} rows` : query.error_kind || 'error';
      lines.push(`### ${query.id} (${status})`, '', '```sql', plain(query.sql), '```', '');
    });
  }

  const assumptions = (answer && answer.assumptions) || [];
  if (assumptions.length) {
    lines.push('## Assumptions', '');
    assumptions.forEach((item) => lines.push(`- ${plain(item)}`));
    lines.push('');
  }
  const limitations = (answer && answer.limitations) || [];
  if (limitations.length) {
    lines.push('## Limitations', '');
    limitations.forEach((item) => lines.push(`- ${plain(item)}`));
    lines.push('');
  }

  const facts = [
    task_id && `Run: ${task_id}`,
    settings && settings.llm_model && `Model: ${settings.llm_model}`,
  ].filter(Boolean);
  if (facts.length) lines.push('---', '', `_${facts.join(' · ')}_`);
  return lines.join('\n');
}

function section(title, items) {
  if (!items.length) return '';
  return `<h2>${escapeHtml(title)}</h2><ul>${items
    .map((item) => `<li>${escapeHtml(item)}</li>`)
    .join('')}</ul>`;
}

/** A self-contained, print-styled HTML document for the answer. */
export function answerPrintHtml(data = {}) {
  const { question, plan, investigation, answer, task_id, settings } = data;
  const headline = (answer && answer.headline) || question || 'Answer';
  const confidence = answer
    ? `${answer.confidence || 'unknown'}${
        typeof answer.confidence_score === 'number'
          ? ` (${answer.confidence_score}/100)`
          : ''
      }`
    : '';

  const findings = ((answer && answer.findings) || [])
    .map((finding) => {
      const numbers = numberPair(finding.numbers);
      const sources = (finding.evidence_query_ids || []).join(', ');
      const meta = [numbers && `numbers: ${numbers}`, sources && `sources: ${sources}`]
        .filter(Boolean)
        .join(' · ');
      return `<li><strong>${escapeHtml(finding.claim)}</strong>${
        meta ? `<br><span class="meta">${escapeHtml(meta)}</span>` : ''
      }</li>`;
    })
    .join('');

  const reasons = ((answer && answer.confidence_reasons) || [])
    .map((reason) => `<li>${escapeHtml(reason)}</li>`)
    .join('');

  const checks = ((plan && plan.checks) || [])
    .map(
      (check) =>
        `<li><strong>${escapeHtml(check.id)}</strong> ${escapeHtml(check.question)} — ${escapeHtml(check.method)}</li>`
    )
    .join('');

  const queries = ((investigation && investigation.queries) || [])
    .map((query) => {
      const status =
        query.status === 'ok' ? `${query.row_count} rows` : query.error_kind || 'error';
      return `<h3>${escapeHtml(query.id)} <span class="meta">(${escapeHtml(status)})</span></h3><pre>${escapeHtml(query.sql)}</pre>`;
    })
    .join('');

  const tf = (plan && plan.timeframe) || {};
  const planMeta = plan
    ? `<h2>Plan</h2><p><strong>Metric:</strong> ${escapeHtml(plan.metric_definition || '-')}<br>
       <strong>Timeframe:</strong> ${escapeHtml(tf.start || '?')} to ${escapeHtml(tf.end || '?')} (${escapeHtml(tf.comparison || 'none')})<br>
       <strong>Granularity:</strong> ${escapeHtml(tf.granularity || '-')}</p>${
        checks ? `<ul>${checks}</ul>` : ''
      }`
    : '';

  const facts = [task_id && `Run: ${task_id}`, settings && settings.llm_model && `Model: ${settings.llm_model}`]
    .filter(Boolean)
    .map(escapeHtml)
    .join(' · ');

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>${escapeHtml(headline)}</title>
<style>
  :root { color-scheme: light; }
  body { margin: 40px auto; max-width: 760px; padding: 0 20px; color: #111;
    font: 14px/1.6 -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }
  h1 { font-size: 22px; margin: 0 0 4px; }
  h2 { font-size: 13px; text-transform: uppercase; letter-spacing: 0.08em;
    color: #555; margin: 26px 0 8px; border-bottom: 1px solid #ddd; padding-bottom: 4px; }
  h3 { font-size: 13px; margin: 14px 0 4px; }
  .lede { color: #333; font-size: 15px; }
  .question { color: #666; font-style: italic; margin: 0 0 16px; }
  .confidence { display: inline-block; padding: 3px 10px; border-radius: 999px;
    background: #eef; color: #334; font-size: 12px; font-weight: 600; }
  .meta { color: #666; font-size: 12px; }
  ul { padding-left: 20px; }
  pre { background: #f6f7f9; border: 1px solid #e3e5ea; border-radius: 6px;
    padding: 10px; overflow-x: auto; font-size: 12px; }
  footer { margin-top: 28px; color: #888; font-size: 11px; }
  .print-bar { position: sticky; top: 0; display: flex; align-items: center;
    justify-content: flex-end; gap: 10px; margin: 0 -20px 20px; padding: 10px 20px;
    background: #f6f7f9; border-bottom: 1px solid #e3e5ea; }
  .print-bar button { padding: 6px 14px; border: 1px solid #334; border-radius: 6px;
    background: #334; color: #fff; font: inherit; font-weight: 600; cursor: pointer; }
  @media print { .print-bar { display: none; } body { margin: 0; } a { color: inherit; } }
</style>
</head>
<body>
<div class="print-bar"><button type="button" id="print-now" onclick="window.print()">Print / Save as PDF</button></div>
<h1>${escapeHtml(headline)}</h1>
${question && question !== headline ? `<p class="question">${escapeHtml(question)}</p>` : ''}
${confidence ? `<p><span class="confidence">Confidence: ${escapeHtml(confidence)}</span></p>` : ''}
${answer && answer.answer ? `<p class="lede">${escapeHtml(answer.answer)}</p>` : ''}
${reasons ? `<h2>Why this confidence</h2><ul>${reasons}</ul>` : ''}
${findings ? `<h2>Findings</h2><ul>${findings}</ul>` : ''}
${planMeta}
${queries ? `<h2>SQL</h2>${queries}` : ''}
${section('Assumptions', (answer && answer.assumptions) || [])}
${section('Limitations', (answer && answer.limitations) || [])}
<footer>${facts}</footer>
</body>
</html>`;
}

/**
 * Open a print-styled page; its "Print / Save as PDF" button (or Ctrl+P) writes
 * the file. A print window rather than a generated PDF keeps the build free of a
 * PDF library while producing a real file the browser renders.
 */
export function exportAnswerPdf(data = {}, { open } = {}) {
  const html = answerPrintHtml(data);
  const opener = open || window.open;
  const win = opener('', '_blank');
  if (!win) return false;
  win.document.open();
  win.document.write(html);
  win.document.close();
  try {
    win.focus();
  } catch (error) {
    /* some browsers refuse focus; the tab is still open */
  }
  return true;
}

/** Download the answer as Markdown. */
export function exportAnswerMarkdown(data = {}) {
  const name = `${safeFilename((data.answer && data.answer.headline) || data.question)}.md`;
  downloadText(answerToMarkdown(data), name, 'text/markdown;charset=utf-8');
}

function readVar(name) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name);
  return value ? value.trim() : '';
}

const _COPIED_STYLE = [
  'fill',
  'fill-opacity',
  'stroke',
  'stroke-width',
  'stroke-linejoin',
  'stroke-linecap',
  'opacity',
  'font-family',
  'font-size',
  'font-weight',
  'text-anchor',
  'dominant-baseline',
];

/** Copy the live, computed styles onto a detached clone so a raster matches. */
function inlineComputedStyles(source, clone) {
  const sourceNodes = [source, ...source.querySelectorAll('*')];
  const cloneNodes = [clone, ...clone.querySelectorAll('*')];
  sourceNodes.forEach((node, index) => {
    const target = cloneNodes[index];
    if (!target || !node.getBoundingClientRect) return;
    const computed = getComputedStyle(node);
    const declarations = _COPIED_STYLE.map((prop) => {
      const value = computed.getPropertyValue(prop);
      return value ? `${prop}:${value}` : '';
    })
      .filter(Boolean)
      .join(';');
    if (declarations) target.setAttribute('style', declarations);
  });
}

/** Rasterize one inline SVG chart to a PNG download. */
export function svgToPng(svg, filename, { scale = 2 } = {}) {
  if (!svg) return false;
  const clone = svg.cloneNode(true);
  inlineComputedStyles(svg, clone);
  const viewBox = (svg.getAttribute('viewBox') || '0 0 340 200')
    .trim()
    .split(/\s+/)
    .map(Number);
  const width = viewBox[2] || svg.clientWidth || 340;
  const height = viewBox[3] || svg.clientHeight || 200;
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  clone.setAttribute('width', String(width));
  clone.setAttribute('height', String(height));

  const source = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(
    new XMLSerializer().serializeToString(clone)
  )}`;
  const image = new Image();
  image.onload = () => {
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    const context = canvas.getContext('2d');
    context.fillStyle = readVar('--surface') || '#ffffff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.setTransform(scale, 0, 0, scale, 0, 0);
    context.drawImage(image, 0, 0, width, height);
    canvas.toBlob((blob) => {
      if (blob) downloadBlob(blob, filename);
    }, 'image/png');
  };
  image.src = source;
  return true;
}