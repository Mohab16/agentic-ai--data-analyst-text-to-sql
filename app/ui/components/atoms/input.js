/**
 * components/atoms/input.js
 * 
 * Input component with state management.
 * 
 * Extracted from original index.html input types:
 *   - .question-input       - Main question input field
 *   - .wb-question-input    - Workbench question input
 *   - #trace-search         - Trace search/filter input
 *   - .preset-chip          - (also referenced for chip input pattern)
 */

const inputVariants = {
  // Main question input
  questionInput: {
    width: '100%',
    minWidth: '280px',
    padding: '0.75rem 1rem',
    background: 'var(--surface-color)',
    border: '1px solid var(--border)',
    'border-radius': 'var(--border-radius-control)',
    color: 'var(--text-main)',
    fontSize: '1rem',
    outline: 'none',
    resize: 'vertical',
    ':focus': {
      borderColor: 'var(--accent-emerald)',
      boxShadow: '0 0 0 3px var(--accent-soft)',
    },
  },

  // Workbench question input
  wbQuestionInput: {
    flex: 1,
    minWidth: 0,
    padding: '0.75rem 1rem',
    background: 'var(--surface-color)',
    border: '1px solid var(--border)',
    'border-radius': 'var(--border-radius-control)',
    color: 'var(--text-main)',
    fontSize: '1rem',
    outline: 'none',
    transition: 'border-color 0.15s ease, box-shadow 0.15s ease',
    ':focus': {
      borderColor: 'var(--accent-emerald)',
      boxShadow: '0 0 0 3px var(--accent-soft)',
    },
  },

  // Trace search input
  traceSearch: {
    width: '100%',
    padding: '0.5rem',
    margin: '0.5rem 0',
    background: 'var(--surface-color)',
    border: '1px solid var(--border)',
    'border-radius': 'var(--border-radius-control)',
    color: 'var(--text-main)',
    fontSize: '0.875rem',
    outline: 'none',
  },
};

export { inputVariants };