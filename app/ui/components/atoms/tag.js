/**
 * components/atoms/tag.js
 * 
 * Tag/Chip component for evidence citations and preset questions.
 * 
 * Extracted from original index.html chip types:
 *   - .evidence-chip        - SQL result evidence citation chips
 *   - .preset-chip          - Preset question chips (revenue-drop, top-returns, region-fashion)
 *   - .wb-evidence-link     - Evidence link within evidence items
 */

const tagVariants = {
  // Evidence citation chip (in SQL tab)
  evidenceChip: {
    display: 'inline-block',
    background: 'var(--accent-soft)',
    color: 'var(--accent-emerald)',
    padding: '0.2rem 0.5rem',
    'border-radius': '20px',
    fontFamily: 'monospace',
    fontSize: '0.75rem',
    marginRight: '0.3rem',
    marginBottom: '0.2rem',
    cursor: 'pointer',
    ':hover': {
      background: 'var(--accent-soft)',
    },
  },

  // Preset question chip
  presetChip: {
    background: 'var(--surface-2)',
    color: 'var(--accent-emerald)',
    border: '1px solid var(--accent-soft)',
    padding: '0.375rem 0.75rem',
    'border-radius': 'var(--border-radius-control)',
    fontSize: '0.75rem',
    fontWeight: '500',
    cursor: 'pointer',
    transition: 'all 0.15s ease',
    ':hover': {
      background: 'var(--accent-soft)',
      borderColor: 'var(--accent-emerald)',
    },
    ':focus-visible': {
      outline: '2px solid var(--accent-emerald)',
      outlineOffset: '2px',
    },
  },

  // Evidence link within evidence item
  evidenceLink: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '0.375rem',
    fontSize: '0.75rem',
    color: 'var(--accent-emerald)',
    textDecoration: 'none',
    padding: '0.25rem 0.5rem',
    borderRadius: '10px',
    background: 'var(--accent-soft)',
    transition: 'all 0.15s ease',
    ':hover': {
      background: 'var(--accent-soft)',
    },
  },

  // Check item content area
  checkContent: {
    flex: 1,
  },

  // Check question text
  checkQuestion: {
    fontWeight: '500',
    color: 'var(--text-main)',
    margin: '0 0 0.25rem',
  },

  // Check method text
  checkMethod: {
    fontSize: '0.75rem',
    color: 'var(--text-muted)',
  },
};

export { tagVariants };