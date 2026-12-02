/**
 * use-progress-state hook
 *
 * Manages the 3-step progress indicator state (Plan → Execute → Answer).
 *
 * `stepStatus` is the single source of truth for what each step looks like:
 *   pending | active | done
 * `currentStep` is the step in progress (0..2); when the run finishes all
 * three steps are done and `currentStep` stays at 2.
 */

const STEP_COUNT = 3;

const initialState = {
  currentStep: 0,
  stepStatus: ['active', 'pending', 'pending'],
  isRunning: false,
  progressPct: 33.33,
};

let state = { ...initialState, stepStatus: [...initialState.stepStatus] };
const subscribers = new Set();

function getState() {
  return {
    ...state,
    stepStatus: [...state.stepStatus],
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
    else if (index === step) statuses.push('active');
    else statuses.push('pending');
  }
  return statuses;
}

function progressFor(currentStep, stepStatus) {
  const allDone = stepStatus.every((status) => status === 'done');
  return allDone ? 100 : ((currentStep + 1) / STEP_COUNT) * 100;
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
    progressPct: progressFor(clamped, stepStatus),
  };
  notify();
}

/**
 * Mark one step done.
 *
 * Marking the current step advances to the next one; marking the last step
 * leaves all three done. This used to be overwritten by a recompute, so
 * `setStepDone(2)` was a no-op.
 */
function setStepDone(stepIdx) {
  const index = clamp(stepIdx);
  const stepStatus = [...state.stepStatus];
  stepStatus[index] = 'done';

  let currentStep = state.currentStep;
  if (index >= currentStep) {
    currentStep = Math.min(index + 1, STEP_COUNT - 1);
    if (currentStep !== index) {
      stepStatus[currentStep] = 'active';
    } else {
      stepStatus[index] = 'done';
    }
  }

  state = {
    ...state,
    currentStep,
    stepStatus,
    progressPct: progressFor(currentStep, stepStatus),
  };
  notify();
}

/** Start (or stop) a run. Starting always resets to the Plan step. */
function setRunning(running) {
  if (running) {
    state = {
      ...state,
      isRunning: true,
      currentStep: 0,
      stepStatus: statusesFor(0),
      progressPct: progressFor(0, statusesFor(0)),
    };
    notify();
    return;
  }
  if (state.isRunning) {
    state = { ...state, isRunning: false };
    notify();
  }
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

/** Reset to the pre-run state (Plan active, Execute/Answer pending). */
function reset() {
  state = {
    ...initialState,
    stepStatus: [...initialState.stepStatus],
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
  };
  notify();
}

export {
  getState,
  subscribe,
  setCurrentStep,
  setStepDone,
  setRunning,
  finish,
  getProgressPct,
  reset,
  update,
};