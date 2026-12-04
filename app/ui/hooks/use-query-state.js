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
  conversationId: null,            // Server id of the multi-turn thread
  turns: [],                       // Answered turns, oldest first: { question, data }
  activeTurn: -1,                  // Which turn's answer the panel is showing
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

// Remember the server-assigned thread this answer belongs to.
function setConversation(conversationId) {
  if (!conversationId) return;
  state = { ...state, conversationId };
  notify();
}

// Add one answered turn to the visible thread; it becomes the one on screen.
function appendTurn(turn) {
  const turns = [...state.turns, turn];
  state = { ...state, turns, activeTurn: turns.length - 1 };
  notify();
}

// Show an earlier turn's answer again.
function setActiveTurn(index) {
  const clamped = Math.max(0, Math.min(state.turns.length - 1, index));
  if (clamped === state.activeTurn) return;
  state = { ...state, activeTurn: clamped };
  notify();
}

// Forget the thread so the next question starts a new one.
function resetConversation() {
  state = { ...state, conversationId: null, turns: [], activeTurn: -1 };
  notify();
}

export { getState, subscribe, setQuestion, setTraces, setLoadingTraces, setError, clearError, resetQuestion, resetTraces, update, setConversation, appendTurn, setActiveTurn, resetConversation };