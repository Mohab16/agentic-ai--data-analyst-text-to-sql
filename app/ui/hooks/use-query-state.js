/**
 * use-query-state hook
 * 
 * Manages the question input state and traces cache.
 * Provides centralized state for question-related UI and trace data.
 */

// Initial state
const initialState = {
  question: '',                    // Question input value
  traces: [],                      // Cached traces from /traces API
  isLoadingTraces: false,          // Loading state for traces API
  error: null,                     // Error message from API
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

// Notify all subscribers of state changes
function notify() {
  const currentState = getState();
  subscribers.forEach((callback) => callback(currentState));
}

// Set the question input value
function setQuestion(question) {
  state = { ...state, question };
  notify();
}

// Set traces (called when API response arrives)
function setTraces(traces) {
  state = { ...state, traces };
  notify();
}

// Set traces loading state
function setLoadingTraces(isLoading) {
  state = { ...state, isLoadingTraces: isLoading };
  notify();
}

// Set error state
function setError(error) {
  state = { ...state, error };
  notify();
}

// Clear error state
function clearError() {
  state = { ...initialState };
  notify();
}

// Reset question state (called when starting new investigation)
function resetQuestion() {
  state = { ...initialState, question: '' };
  notify();
}

// Reset traces state (called when switching views)
function resetTraces() {
  state = { ...state, traces: [], isLoadingTraces: false, error: null };
  notify();
}

// Update partial state (useful for non-destructive updates)
function update(stateDelta) {
  state = { ...state, ...stateDelta };
  notify();
}

export { getState, subscribe, setQuestion, setTraces, setLoadingTraces, setError, clearError, resetQuestion, resetTraces, update };