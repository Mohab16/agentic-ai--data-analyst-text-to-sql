/**
 * components/molecules/progress-bar.js
 * 
 * Progress bar molecule composed of use-progress-state hook outputs.
 * 
 * Renders the 3-step progress indicator (Plan → Investigate → Answer)
 * shown in the workbench header.
 * 
 * Based on the original setProgress() function from index.html.
 */

import { getState, subscribe } from '../../hooks/use-progress-state.js';
import { $, addClass, removeClass, toggleClass, show, hide, setText, hasClass } from '../../utils/dom.js';

/**
 * Render the progress bar molecule
 * 
 * @param {Object} options
 *   - containerId: string - DOM element ID where progress bar will be inserted
 *   - showProgress: boolean - whether to show the progress bar
 * @returns {Object} Render info with subscribe function
 */
function renderProgressBar({ containerId = 'progress-steps', showProgress = true }) {
  const container = $(`#${containerId}`);
  if (!container) {
    console.error(`Progress bar container not found: ${containerId}`);
    return { subscribe: () => {} };
  }

  // Build progress bar HTML
  let progressHtml = `
    <div class="wb-progress" id="${containerId}" role="progressbar" aria-valuemin="0" aria-valuemax="3" aria-valuenow="1" aria-label="Investigation progress">
      <div class="wb-progress-track">
        <div class="wb-progress-fill" id="progress-fill" style="width: 33.33%;"></div>
      </div>
      <div class="wb-progress-steps" role="list">
        <div class="wb-progress-step active" id="step-plan" role="listitem" aria-current="step">
          <span class="wb-step-num">1</span>
          <span class="wb-step-label">Plan</span>
        </div>
        <div class="wb-progress-step" id="step-investigate" role="listitem">
          <span class="wb-step-num">2</span>
          <span class="wb-step-label">Execute</span>
        </div>
        <div class="wb-progress-step" id="step-answer" role="listitem">
          <span class="wb-step-num">3</span>
          <span class="wb-step-label">Answer</span>
        </div>
      </div>
    </div>
  `;

  container.outerHTML = progressHtml;

  // Re-query since element was replaced
  const newContainer = $(`#${containerId}`);

  // Subscribe to state changes
  const unsubscribe = subscribe((state) => {
    const fill = $('#progress-fill');
    if (fill) {
      const pct = state.progressPct ?? ((state.currentStep + 1) / 3) * 100;
      fill.style.width = pct + '%';
    }

    // `stepStatus` is the source of truth, so the final Answer step can show
    // as done (the old `currentStep === 3` branch was unreachable).
    const steps = document.querySelectorAll('.wb-progress-step');
    const statuses = state.stepStatus || [];
    steps.forEach((step, index) => {
      step.classList.remove('active', 'running', 'done');
      const status = statuses[index] || 'pending';
      if (status === 'done') {
        step.classList.add('done');
      } else if (status === 'active' || status === 'running') {
        step.classList.add('active');
      }
      const num = step.querySelector('.wb-step-num');
      if (num) {
        num.textContent = status === 'done' ? '✓' : String(index + 1);
        num.style.fontSize = status === 'done' ? '0.65rem' : '';
      }
    });

    const progressBar = $('#progress-steps');
    if (progressBar) {
      progressBar.setAttribute('aria-valuenow', state.currentStep + 1);
    }
  });

  // Initialize: set first step as active
  const firstStep = document.getElementById('step-plan');
  if (firstStep) {
    firstStep.classList.add('active');
  }

  return { subscribe, unsubscribe };
}

export { renderProgressBar };