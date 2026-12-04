/**
 * use-progress-state hook
 *
 * Manages the 3-step progress indicator state (Plan → Execute → Answer).
 *
 * `stepStatus` is the single source of truth for what each step looks like:
 *   pending | active | running | done | failed | skipped
 * `stepMeta` carries the facts the trace reported for a finished step
 *   ({ duration_ms, tokens_in, tokens_out, outcome, tool_calls, error }), so the
 *   stepper can show real durations and token counts instead of a guess.
 * `progressPct` is the fraction of steps that have actually completed, so the
 * bar only reaches 33 / 67 / 100 when a step truly finished.
 */

const STEP_COUNT = 3;

/** Trace step id -> stepper index. */
const STEP_INDEX = { plan: 0, investigate: 1, answer: 2 };

const initialState = {
  currentStep: 0,
  stepStatus: ['active', 'pending', 'pending'],
  stepMeta: [null, null, null],
  isRunning: false,
  progressPct: 33.33,
};

function blankMeta() {
  return [null, null, null];
}

let state = {
  ...initialState,
  stepStatus: [...initialState.stepStatus],
  stepMeta: blankMeta(),
};
const subscribers = new Set();

function getState() {
  return {
    ...state,
    stepStatus: [...state.stepStatus],
    stepMeta: state.stepMeta.map((meta) => (meta ? { ...meta } : null)),
  };
}

function subscribe(callback) {
  subscribers.add(callback);
  callback(getState());
  return () => {
    subscribers.delete(callback);
  };
}

function notify() {
  const currentState = getState();
  subscribers.forEach((callback) => callback(currentState));
}

function clamp(step) {
  return Math.max(0, Math.min(STEP_COUNT - 1, step));
}

function statusesFor(step) {
  const statuses = [];
  for (let index = 0; index < STEP_COUNT; index += 1) {
    if (index < step) statuses.push('done');
    else if (index === step) statuses.push('running');
    else statuses.push('pending');
  }
  return statuses;
}

function countDone(statuses) {
  return statuses.filter((status) => status === 'done').length;
}

/** Percentage of steps that have actually completed. */
function completedPct(statuses) {
  return (countDone(statuses) / STEP_COUNT) * 100;
}

/** Make `step` the active step; earlier steps become done. */
function setCurrentStep(step) {
  const clamped = clamp(step);
  const stepStatus = statusesFor(clamped);
  if (
    state.currentStep === clamped &&
    state.stepStatus.join('|') === stepStatus.join('|')
  ) {
    return;
  }
  state = {
    ...state,
    currentStep: clamped,
    stepStatus,
    progressPct: completedPct(stepStatus),
  };
  notify();
}

/**
 * Mark one step done.
 *
 * Marking the current step advances to the next one; marking the last step
 * leaves all three done.
 */
function setStepDone(stepIdx) {
  const index = clamp(stepIdx);
  const stepStatus = [...state.stepStatus];
  stepStatus[index] = 'done';

  let currentStep = state.currentStep;
  if (index >= currentStep) {
    currentStep = Math.min(index + 1, STEP_COUNT - 1);
    if (currentStep !== index && stepStatus[currentStep] === 'pending') {
      stepStatus[currentStep] = 'running';
    } else {
      stepStatus[index] = 'done';
    }
  }

  state = {
    ...state,
    currentStep,
    stepStatus,
    progressPct: completedPct(stepStatus),
  };
  notify();
}

/**
 * Report the outcome of one step from a real trace event.
 *
 * A successful step turns done and the next becomes running; a failed step is
 * marked failed and everything after it is skipped, so the stepper never shows
 * "complete" for a run that broke.
 */
function completeStep(stepIdx, meta = null) {
  const index = clamp(stepIdx);
  const stepStatus = [...state.stepStatus];
  const stepMeta = [...state.stepMeta];
  const failed = Boolean(meta && (meta.outcome === 'error' || meta.error));
  stepMeta[index] = meta ? { ...meta } : null;

  if (failed) {
    stepStatus[index] = 'failed';
    for (let next = index + 1; next < STEP_COUNT; next += 1) {
      if (stepStatus[next] !== 'done') stepStatus[next] = 'skipped';
    }
  } else {
    stepStatus[index] = 'done';
    if (index + 1 < STEP_COUNT && stepStatus[index + 1] === 'pending') {
      stepStatus[index + 1] = 'running';
    }
  }

  state = {
    ...state,
    currentStep: Math.min(index, STEP_COUNT - 1),
    stepStatus,
    stepMeta,
    isRunning: !failed && countDone(stepStatus) < STEP_COUNT,
    progressPct: completedPct(stepStatus),
  };
  notify();
}

/** Mark a step (and, implicitly, the run) as failed. */
function failStep(stepIdx, message = '') {
  const index = clamp(stepIdx);
  const stepStatus = [...state.stepStatus];
  const stepMeta = [...state.stepMeta];
  stepStatus[index] = 'failed';
  stepMeta[index] = {
    ...(stepMeta[index] || {}),
    error: message || (stepMeta[index] && stepMeta[index].error) || 'failed',
  };
  for (let next = index + 1; next < STEP_COUNT; next += 1) {
    if (stepStatus[next] !== 'done') stepStatus[next] = 'skipped';
  }
  state = {
    ...state,
    currentStep: index,
    stepStatus,
    stepMeta,
    isRunning: false,
    progressPct: completedPct(stepStatus),
  };
  notify();
}

/** Start (or stop) a run. Starting always resets to the Plan step. */
function setRunning(running) {
  if (running) {
    const stepStatus = statusesFor(0);
    state = {
      ...state,
      isRunning: true,
      currentStep: 0,
      stepStatus,
      stepMeta: blankMeta(),
      progressPct: completedPct(stepStatus),
    };
    notify();
    return;
  }
  if (state.isRunning) {
    state = { ...state, isRunning: false };
    notify();
  }
}

/**
 * The run stopped before the next step could start (for example, the planner
 * asked a clarifying question). Keep finished steps done, but do not leave the
 * next step spinning as if work were still happening.
 */
function pause() {
  const stepStatus = state.stepStatus.map((status) =>
    status === 'running' ? 'pending' : status,
  );
  state = {
    ...state,
    isRunning: false,
    stepStatus,
    progressPct: completedPct(stepStatus),
  };
  notify();
}

/** The run completed: every step is done and the bar is full. */
function finish() {
  const stepStatus = ['done', 'done', 'done'];
  state = {
    ...state,
    isRunning: false,
    currentStep: STEP_COUNT - 1,
    stepStatus,
    progressPct: 100,
  };
  notify();
}

function getProgressPct() {
  return state.progressPct;
}

/** Reset to the pre-run state (Plan highlighted, Execute/Answer pending). */
function reset() {
  state = {
    ...initialState,
    stepStatus: [...initialState.stepStatus],
    stepMeta: blankMeta(),
  };
  notify();
}

function update(stateDelta) {
  state = {
    ...state,
    ...stateDelta,
    stepStatus: stateDelta.stepStatus
      ? [...stateDelta.stepStatus]
      : [...state.stepStatus],
    stepMeta: stateDelta.stepMeta
      ? stateDelta.stepMeta.map((meta) => (meta ? { ...meta } : null))
      : state.stepMeta.map((meta) => (meta ? { ...meta } : null)),
  };
  notify();
}

export {
  STEP_COUNT,
  STEP_INDEX,
  getState,
  subscribe,
  setCurrentStep,
  setStepDone,
  completeStep,
  failStep,
  setRunning,
  pause,
  finish,
  getProgressPct,
  reset,
  update,
};
