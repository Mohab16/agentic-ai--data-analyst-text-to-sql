/**
 * use-view-state hook
 * 
 * Manages the current application view (workbench/traces) and active task ID.
 * State persists across view switches, allowing the user to navigate to traces
 * and return to workbench with the investigation still in progress.
 * 
 * Uses a simple event emitter pattern for subscription without Context API or Redux.
 */

// Initial state
const initialState = {
  view: 'workbench', // 'workbench' or 'traces'
  taskId: null,      // Active task ID, persists across view switches
};

// State variable
let state = { ...initialState };
const subscribers = new Set();

// Get current state (snapshot)
function getState() {
  return { ...state };
}

// Subscribe to state changes
function subscribe(callback) {
  subscribers.add(callback);
  // Provide initial state
  callback(getState());
  return () => {
    subscribers.delete(callback);
  };
}

// Set the current view
function setView(view) {
  // Early exit if view is already set to prevent recursive notifications
  if (state.view === view) return;
  state = { ...state, view };
  notify();
}

// Set the active task ID (persists across view switches)
function setTaskId(taskId) {
  state = { ...state, taskId };
  notify();
}

// Notify all subscribers
function notify() {
  const currentState = getState();
  subscribers.forEach((callback) => callback(currentState));
}

// Initialize: set initial step indicator on page load
function init() {
  // Set first progress step as active
  const firstStep = document.getElementById('step-plan');
  if (firstStep) {
    firstStep.classList.add('active');
  }
}

export { getState, subscribe, setView, setTaskId, init };