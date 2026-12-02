/**
 * components/molecules/query-panel.v2.js
 * 
 * Query panel molecule composed of atoms:
 *   - input: question-input (controlled component)
 *   - atoms: preset-chip buttons, submit button
 * 
 * Responsibilities:
 *   - Render the question input field
 *   - Render preset question chips (revenue-drop, top-returns, region-fashion)
 *   - Render submit investigation button
 *   - Handle preset chip click events
 *   - Handle submit button click events
 *   - Handle Enter key submission
 *   - Enforce 200-character limit
 *   - Sync input value to query state
 *   - Safe re-initialization after view navigation
 */
  
import { trackFetch } from '../../api/client.js';
import { $, toggleElement, setHtml, addClass, removeClass, hasClass } from '../../utils/dom.js';
import { buttonVariants } from '../atoms/button.js';
import { inputVariants } from '../atoms/input.js';
import { tagVariants } from '../atoms/tag.js';
import { setQuestion } from '../../hooks/use-query-state.js';
import { showToast } from '../../utils/toast.js';

/**
 * Local escapeHtml to avoid module import issues
 * @param {string} str - String to escape
 * @returns {string} HTML-escaped string
 */
function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

/**
 * Render the query panel molecule
 * 
 * @param {Object} options
 *   - onSubmit: (question: string) => void - called when user submits
 *   - onPresetSelect: (presetId: string) => void - called when a preset chip is clicked
 *   - initialQuestion: string - initial value for the input
 *   - isSubmitting: boolean - whether the submit button should show loading state
 *   - presets: Array<{ id: string, label: string }> - preset configurations
 * @returns {string} HTML string for the query panel
 */
function renderQueryPanel({ onSubmit, onPresetSelect, initialQuestion = '', isSubmitting = false, presets = [] }) {
  // Build preset chips HTML
  const chipsHtml = presets.map(preset => {
    const { id, label } = preset;
    return `
      <button class="preset-chip" type="button" data-preset-id="${id}" aria-label="${label}">
        ${label}
      </button>
    `;
  }).join('');

  // Button loading state classes
  const buttonClasses = isSubmitting ? 'wb-submit-btn loading' : 'wb-submit-btn';
  const btnText = isSubmitting ? `
    <span class="btn-text">Investigate</span>
    <span class="btn-loader" aria-hidden="true"></span>` :
    `<span class="btn-text">Investigate</span>`;

  return `
    <header class="wb-header">
      <div class="wb-header-content">
        <div class="wb-title-block">
          <h1>Analyst Workbench</h1>
          <p class="wb-subtitle">Investigate the business database with SQL evidence</p>
        </div>
        <div class="preset-chips" role="group" aria-label="Example questions">
          ${chipsHtml}
        </div>
      </div>
    </header>

    <div class="wb-input-row">
      <label for="question-input" class="visually-hidden">Business question</label>
      <input type="text" id="question-input" class="wb-question-input" 
             placeholder="e.g. Why did our revenue drop this month?" 
             aria-label="Business question"
             value="${escapeHtml(initialQuestion)}"
             maxlength="200">
      <button id="ask-btn" class="${buttonClasses}" ${isSubmitting ? 'disabled' : ''} aria-label="Start investigation">
        ${btnText}
        <span class="btn-loader" aria-hidden="true"></span>
      </button>
    </div>
  `;
}

/**
 * Initialize the query panel with event listeners
 * 
 * @param {Object} config
 *   - onSubmit: (question: string) => void
 *   - onPresetSelect: (presetId: string) => void
 *   - presets: Array<{ id: string, question: string }>
 */
function initQueryPanel({ onSubmit, onPresetSelect, presets }) {
  // Track event listener references for proper cleanup on re-init / navigation
  if (initQueryPanel._initialized) {
    return;
  }
  initQueryPanel._initialized = true;

  // Store references to every registered listener for later cleanup
  // (stored on the function object so resetQueryPanel can access it)
  initQueryPanel._registeredListeners = new Map();

  // Shared normalization function used by all query-update paths.
  // Returns the input truncated to 200 characters if longer,
  // otherwise returns the input exactly as provided.
  // Does NOT trim or transform the text — preserves the original exactly.
  function normalizeQuestion(value) {
    const v = String(value);
    return v.length > 200 ? v.substring(0, 200) : v;
  }

  // Helper: enforce 200-char limit on the input element
  // Also synchronizes the query-state value when called from update paths.
  function enforceCharLimit(input, setState) {
    if (input.value.length > 200) {
      input.value = input.value.substring(0, 200);
    }
    if (setState !== false && typeof setState === 'function') {
      setState(normalizeQuestion(input.value));
    }
  }

  // Helper: register a listener and track it
  function addTrackedListener(element, eventType, handler, options) {
    element.addEventListener(eventType, handler, options);
    if (!initQueryPanel._registeredListeners.has(element)) {
      initQueryPanel._registeredListeners.set(element, []);
    }
    initQueryPanel._registeredListeners.get(element).push({ eventType, handler, options });
  }

  // Handle preset chip clicks
  const presetChips = document.querySelectorAll('.preset-chip');
  presetChips.forEach(chip => {
    // Persistent listener (not tracked) to survive navigation cleanup
    chip.addEventListener('click', (e) => {
      const presetId = chip.getAttribute('data-preset-id');
      if (presetId) {
        e.preventDefault();
        if (onPresetSelect) {
          onPresetSelect(presetId);
        } else {
          const questionMap = {
            'revenue-drop': 'Why did our revenue drop this month?',
            'top-returns': 'Which product category has the highest return rate?',
            'region-fashion': 'What is the monthly order breakdown by region?',
          };
          const questionInput = $('#question-input');
          if (questionInput && questionMap[presetId]) {
            setQuestion(questionMap[presetId]);
          }
        }
      }
    });
  });

  // Handle form submission (Ask button click + Enter key)
  const askBtn = $('#ask-btn');
  const questionInput = $('#question-input');

  if (askBtn && onSubmit) {
    // Ask button click - pass event to onSubmit (handleInvestigate reads question from DOM)
    askBtn.addEventListener('click', (e) => {
      const question = questionInput ? questionInput.value.trim() : '';
      if (!question) {
        showToast('Enter a question to start an investigation.', {
          type: 'warning',
          title: 'Question required',
        });
        return;
      }
      try {
        onSubmit(e);
      } catch (err) {
        console.error('[query-panel] onSubmit error:', err);
      }
    });

    // Enter key submission - pass event to onSubmit
    if (questionInput) {
      questionInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.altKey) {
          const question = questionInput.value.trim();
          if (!question) {
            showToast('Enter a question to start an investigation.', {
          type: 'warning',
          title: 'Question required',
        });
            return;
          }
          e.preventDefault();
          try {
            onSubmit(e);
          } catch (err) {
            console.error('[query-panel] onSubmit error:', err);
          }
        }
      });

      // Enforce 200-char limit on input AND sync to query state
      // Persistent listener (not tracked) to survive navigation cleanup
      questionInput.addEventListener('input', () => {
        if (questionInput.value.length > 200) {
          questionInput.value = questionInput.value.substring(0, 200);
        }
        setQuestion(questionInput.value);
      });
    }
  } else {
    console.warn('[query-panel] Missing elements or onSubmit:', { askBtn: !!askBtn, onSubmit: !!onSubmit });
  }
}

// Helper: remove all tracked listeners and clear the map for the given Map ref
// Module-scope so resetQueryPanel can access it
function cleanupQueryPanel(handlersMap) {
  handlersMap.forEach((listeners, element) => {
    listeners.forEach(({ eventType, handler, options }) => {
      element.removeEventListener(eventType, handler, options);
    });
  });
  handlersMap.clear();
}

// Export rendering and initialization functions
export { renderQueryPanel, initQueryPanel };

// Store listener references per initQueryPanel invocation for cleanup
initQueryPanel._registeredListeners = new Map();

// Reset function to allow re-initialization after view navigation
export function resetQueryPanel() {
  // Perform actual listener cleanup first
  if (initQueryPanel._registeredListeners) {
    cleanupQueryPanel(initQueryPanel._registeredListeners);
    initQueryPanel._registeredListeners.clear();
  }
  // Then reset the initialization flag so re-init can register fresh listeners
  initQueryPanel._initialized = false;
}

/**
 * Render just the preset chips section
 * 
 * @param {Array} presets - Array of { id, label } objects
 * @returns {string} HTML string
 */
function renderPresetChips(presets) {
  return presets.map(preset => `
    <button class="preset-chip" type="button" data-preset-id="${preset.id}" aria-label="${preset.label}">
      ${preset.label}
    </button>
  `).join('');
}

export { renderPresetChips };