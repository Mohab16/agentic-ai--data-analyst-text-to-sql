/**
 * components/atoms/button.js
 * 
 * Button component with variant classes.
 * 
 * Extracted from original index.html button types:
 *   - .nav-tab          - Navigation tabs (Workbench/Traces)
 *   - .wb-submit-btn    - Submit investigation button with loader
 *   - .wb-link-btn      - Link-style buttons (View Full Trace)
 *   - .preset-chip      - Preset question chips
 *   - .investigate-btn  - (not present in current UI, but pattern exists)
 */

// Button variant styles
const buttonVariants = {
  // Navigation tab button
  navTab: {
    background: 'transparent',
    border: '1px solid var(--border)',
    color: 'var(--text-muted)',
    padding: '0.45rem 0.9rem',
    'border-radius': 'var(--border-radius-control)',
    'font-size': '0.8rem',
    'font-weight': '500',
    cursor: 'pointer',
    ':hover:not(.active)': {
      color: 'var(--text-main)',
      borderColor: 'var(--accent-emerald)',
    },
    '.active': {
      background: 'var(--accent-soft)',
      color: 'var(--accent-emerald)',
      borderColor: 'var(--accent-emerald)',
    },
    '.active:hover': {
      color: 'var(--accent-emerald)',
      borderColor: 'var(--accent-emerald)',
      background: 'var(--accent-soft)',
    },
  },

  // Submit investigation button
  wbSubmitBtn: {
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '0.5rem',
    padding: '0.75rem 1.5rem',
    background: 'var(--accent-emerald)',
    color: 'var(--bg-color)',
    border: 'none',
    'border-radius': 'var(--border-radius-control)',
    fontSize: '0.875rem',
    fontWeight: '600',
    cursor: 'pointer',
    transition: 'background 0.15s ease, transform 0.1s ease',
    whiteSpace: 'nowrap',
    ':hover:not(:disabled)': {
      background: 'var(--accent-sage)',
    },
    ':active:not(:disabled)': {
      transform: 'scale(0.98)',
    },
    ':disabled': {
      opacity: '0.6',
      cursor: 'not-allowed',
    },
    // Loader span
    '.btn-loader': {
      display: 'none',
      width: '16px',
      height: '16px',
      border: '2px solid transparent',
      borderTopColor: 'currentColor',
      borderRadius: '50%',
      animation: 'spin 0.8s linear infinite',
    },
    '.wb-submit-btn.loading & .btn-loader': {
      display: 'block',
    },
    '.wb-submit-btn.loading & .btn-text': {
      display: 'none',
    },
  },

  // Link-style button
  wbLinkBtn: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '0.5rem',
    padding: '0.5rem 0.875rem',
    background: 'transparent',
    color: 'var(--accent-emerald)',
    border: '1px solid var(--accent-emerald)',
    borderRadius: 'var(--border-radius-control)',
    fontSize: '0.75rem',
    fontWeight: '500',
    cursor: 'pointer',
    transition: 'all 0.15s ease',
    ':hover': {
      background: 'var(--accent-soft)',
    },
    // SVG icon styling
    svg: {
      width: '16px',
      height: '16px',
    },
  },

  // Preset chip (also used as button)
  presetChip: {
    background: 'var(--surface-2)',
    color: 'var(--accent-emerald)',
    border: '1px solid var(--accent-soft)',
    padding: '0.4rem 0.7rem',
    'border-radius': 'var(--border-radius-control)',
    fontSize: '0.75rem',
    cursor: 'pointer',
    transition: 'all 0.15s ease',
    ':hover': {
      background: 'var(--accent-soft)',
    },
    ':active': {
      background: 'var(--accent-soft)',
    },
  },

  // Progress step item (not a traditional button but uses button-like styles)
  progressStep: {
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    flex: 1,
    position: 'relative',
  },
};

export { buttonVariants };