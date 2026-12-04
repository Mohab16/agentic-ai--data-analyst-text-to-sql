/**
 * api/client.js
 * 
 * Centralized API client for the AI Data Analyst frontend.
 * 
 * All fetch calls from the original index.html <script> block have been
 * consolidated here with consistent error handling and response shaping.
 * 
 * Exports functions that return normalized response objects:
 *   { success: true, data: ... }       on OK
 *   { success: false, error: ... }     on failure
 * 
 * No external dependencies - uses the global `fetch` available in the browser.
 */

// Base URL for API calls
// The FastAPI app serves API endpoints at root, UI at /ui
// Use absolute path to ensure correct routing from /ui/
const API_BASE = '';

// ---------------------------------------------------------------------------
// Health check
// ---------------------------------------------------------------------------

/**
 * GET /health
 * Returns status and version of the backend.
 */
export async function fetchHealth() {
  try {
    const res = await fetch(`${API_BASE}/health`);
    if (!res.ok) {
      const txt = await res.text();
      return { success: false, error: `Health check failed: ${res.status}` };
    }
    const data = await res.json();
    return { success: true, data };
  } catch (err) {
    return { success: false, error: `Network error: ${err.message}` };
  }
}

// ---------------------------------------------------------------------------
// Traces
// ---------------------------------------------------------------------------

/**
 * GET /traces
 * Lists all available traces.
 * 
 * Returns: { success: true, traces: [] } or { success: false, error: ... }
 */
export async function listTraces() {
  try {
    const res = await fetch(`${API_BASE}/traces`);
    if (!res.ok) {
      const txt = await res.text();
      return { success: false, error: `Failed to load traces: ${res.status}` };
    }
    const data = await res.json();
    return { success: true, traces: data };
  } catch (err) {
    return { success: false, error: `Network error: ${err.message}` };
  }
}

/**
 * GET /traces/{task_id}
 * Gets content of a specific trace.
 * 
 * @param {string} taskId - The trace task ID
 * @returns {Promise<{success: boolean, data: any, error: string}>}
 */
export async function getTrace(taskId) {
  try {
    const res = await fetch(`${API_BASE}/traces/${taskId}`);
    if (!res.ok) {
      return { success: false, error: `Trace not found: ${res.status}` };
    }
    const data = await res.json();
    return { success: true, data };
  } catch (err) {
    return { success: false, error: `Network error: ${err.message}` };
  }
}

// ---------------------------------------------------------------------------
// Conversations (multi-turn history)
// ---------------------------------------------------------------------------

/**
 * GET /conversations
 * Lists stored conversations, most recently updated first.
 */
export async function listConversations() {
  try {
    const res = await fetch(`${API_BASE}/conversations`);
    if (!res.ok) {
      return { success: false, error: `Failed to load conversations: ${res.status}` };
    }
    return { success: true, data: await res.json() };
  } catch (err) {
    return { success: false, error: `Network error: ${err.message}` };
  }
}

/**
 * GET /conversations/{conversation_id}
 * The turns of one stored conversation.
 */
export async function getConversation(conversationId) {
  if (!conversationId) return { success: false, error: 'no conversation id' };
  try {
    const res = await fetch(
      `${API_BASE}/conversations/${encodeURIComponent(conversationId)}`,
    );
    if (!res.ok) {
      return { success: false, error: `Conversation not found: ${res.status}` };
    }
    return { success: true, data: await res.json() };
  } catch (err) {
    return { success: false, error: `Network error: ${err.message}` };
  }
}

// ---------------------------------------------------------------------------
// Question/Answer
// ---------------------------------------------------------------------------

/**
 * POST /answer
 * Full workflow: plan, investigate, and answer.
 * 
 * @param {string} question - The business question to investigate
 * @returns {Promise<{success: boolean, data: any, error: string}>}
 *   On success: data contains the AnswerResponse shape
 *   On error: error message string
 */
export async function submitQuestion(
  question,
  { runId, signal, clarification, conversationId } = {}
) {
  try {
    const res = await fetch('/answer', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        question,
        ...(runId ? { run_id: runId } : {}),
        ...(clarification ? { clarification } : {}),
        ...(conversationId ? { conversation_id: conversationId } : {}),
      }),
      signal,
    });

    if (!res.ok) {
      const txt = await res.text();
      // Handle answer_invalid error gracefully
      if (txt.includes('answer_invalid')) {
        return {
          success: false,
          error: 'The LLM returned an empty answer. Please try rephrasing your question.',
        };
      }
      return { success: false, error: `Error: ${txt}` };
    }

    const data = await res.json();
    return { success: true, data };
  } catch (err) {
    if (err && err.name === 'AbortError') {
      return { success: false, error: 'cancelled', cancelled: true };
    }
    return { success: false, error: `Network error: ${err.message}` };
  }
}

/**
 * POST /answer/stream
 * Streams real progress for one investigation, then the final answer.
 *
 * Emits one `progress` frame per finished step, then a `result` frame (or an
 * `error` frame). If the server does not support streaming, `streamed` is false
 * and the caller should fall back to `submitQuestion`.
 *
 * @param {string} question
 * @param {{ onProgress?: (event: object) => void, onResult?: (data: any) => void, onError?: (message: string) => void }} handlers
 * @returns {Promise<{ success: boolean, data?: any, error?: string, streamed: boolean }>}
 */
export async function answerStream(
  question,
  { onProgress, onResult, onError, runId, signal, clarification, conversationId } = {}
) {
  let res;
  try {
    res = await fetch(`${API_BASE}/answer/stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        question,
        ...(runId ? { run_id: runId } : {}),
        ...(clarification ? { clarification } : {}),
        ...(conversationId ? { conversation_id: conversationId } : {}),
      }),
      signal,
    });
  } catch (err) {
    if (err && err.name === 'AbortError') {
      return { success: false, error: 'cancelled', streamed: true, cancelled: true };
    }
    return { success: false, error: `Network error: ${err.message}`, streamed: false };
  }

  if (!res.ok || !res.body || typeof res.body.getReader !== 'function') {
    return { success: false, error: `Stream unavailable (${res.status})`, streamed: false };
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let result = null;
  let failure = null;

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let sep;
      while ((sep = buffer.indexOf('\n\n')) !== -1) {
        const frame = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        const line = frame.split('\n').find((entry) => entry.startsWith('data:'));
        if (!line) continue;
        let message;
        try {
          message = JSON.parse(line.slice(5).trim());
        } catch (err) {
          continue;
        }
        if (message.type === 'progress') {
          if (onProgress) onProgress(message);
        } else if (message.type === 'result') {
          result = message.data;
          if (onResult) onResult(message.data);
        } else if (message.type === 'error') {
          failure = message.message || 'The investigation failed.';
          if (onError) onError(failure);
        }
      }
    }
  } catch (err) {
    if (err && err.name === 'AbortError') {
      return { success: false, error: 'cancelled', streamed: true, cancelled: true };
    }
    return { success: false, error: `Stream error: ${err.message}`, streamed: true };
  } finally {
    if (reader.releaseLock) reader.releaseLock();
  }

  if (failure) return { success: false, error: failure, streamed: true };
  if (result) return { success: true, data: result, streamed: true };
  return { success: false, error: 'Stream ended without a result.', streamed: true };
}

/**
 * POST /runs/{run_id}/cancel
 * Ask an in-flight run to stop at its next safe boundary.
 *
 * @param {string} runId
 * @returns {Promise<{success: boolean, status?: string, error?: string}>}
 */
export async function cancelRun(runId) {
  if (!runId) return { success: false, error: 'no run id' };
  try {
    const res = await fetch(
      `${API_BASE}/runs/${encodeURIComponent(runId)}/cancel`,
      { method: 'POST' },
    );
    if (!res.ok) {
      return { success: false, error: `Cancel failed: ${res.status}` };
    }
    const data = await res.json();
    return { success: true, status: data.status };
  } catch (err) {
    return { success: false, error: `Network error: ${err.message}` };
  }
}

// ---------------------------------------------------------------------------
// Plan (optional endpoint)
// ---------------------------------------------------------------------------
/**
 * POST /plan
 * One model call: question + schema in, plan out.
 * 
 * @param {string} question - The business question
 * @returns {Promise<{success: boolean, data: any, error: string}>}
 */
export async function planQuestion(question) {
  try {
    const res = await fetch(`${API_BASE}/plan`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ question }),
    });

    if (!res.ok) {
      const txt = await res.text();
      return { success: false, error: `Plan failed: ${txt}` };
    }
    const data = await res.json();
    return { success: true, data };
  } catch (err) {
    return { success: false, error: `Network error: ${err.message}` };
  }
}

// ---------------------------------------------------------------------------
// Investigate (optional endpoint)
// ---------------------------------------------------------------------------

/**
 * POST /investigate
 * Plan, then investigate. Returns evidence without the answer.
 * 
 * @param {string} question - The business question
 * @returns {Promise<{success: boolean, data: any, error: string}>}
 */
export async function investigateQuestion(question) {
  try {
    const res = await fetch(`${API_BASE}/investigate`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ question }),
    });

    if (!res.ok) {
      const txt = await res.text();
      return { success: false, error: `Investigation failed: ${txt}` };
    }
    const data = await res.json();
    return { success: true, data };
  } catch (err) {
    return { success: false, error: `Network error: ${err.message}` };
  }
}

// ---------------------------------------------------------------------------
// Utility: check if API call is in flight
// ---------------------------------------------------------------------------

/**
 * Indicates whether any API request is currently pending.
 * Used by UI components to show loading states.
 * @type {number} Promise count (0 = idle, >0 = in flight)
 */
let apiInFlight = 0;

export function getApiInFlight() {
  return apiInFlight;
}

export function setApiInFlight(value) {
  apiInFlight = value;
}

export function incrementApiInFlight() {
  apiInFlight++;
  return apiInFlight;
}

export function decrementApiInFlight() {
  apiInFlight--;
  return apiInFlight;
}

// Wrap a fetch call to track in-flight count
function trackFetch(promise) {
  apiInFlight++;
  return promise.finally(() => {
    apiInFlight--;
  });
}

// Export the tracked fetch for use by components if needed
export { trackFetch };

// ---------------------------------------------------------------------------
// Example usage (commented out - for documentation):
// ---------------------------------------------------------------------------
//
// // Basic usage:
// // const result = await submitQuestion('Why did revenue drop?');
// // if (result.success) {
// //   // Render the answer using the response data
// //   renderAnswer(result.data);
// // } else {
// //   alert(result.error);
// // }
//
// // With loading state:
// // if (apiClient.apiInFlight > 0) {
// //   showSubmitLoader();
// // }