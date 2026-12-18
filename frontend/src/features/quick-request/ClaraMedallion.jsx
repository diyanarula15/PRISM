/**
 * ClaraMedallion: Bespoke architectural Swiss-editorial voice centerpiece.
 *
 * Echoes PRISM's signature geometric compass-and-contrail language:
 *   • idle: calm drifting dashed compass hairline + fine mic glyph
 *   • listening: concentric acoustic ripples + audio-reactive coral core
 *   • composing: counter-rotating dual orbital flight-arc loader (transcribing / parsing / preparing)
 *   • speaking: luminous terracotta-coral harmonic bloom + live 3-bar cadence synced to PCM RMS
 *
 * Acts simultaneously as Clara's living visual presence and tactile Mic / Stop / Barge-in button.
 */
export default function ClaraMedallion({
  state = 'idle', // 'idle' | 'listening' | 'composing' | 'speaking'
  level = 0,
  disabled = false,
  ariaLabel = 'Start voice input',
  ariaPressed = false,
  compact = false,
  onClick,
}) {
  const safeLevel = Math.max(0, Math.min(1, Number(level) || 0));
  const coreScale = state === 'listening'
    ? 1 + safeLevel * 0.22
    : state === 'speaking'
      ? 1 + safeLevel * 0.26
      : 1;
  const ringScale = state === 'listening' || state === 'speaking'
    ? 1 + safeLevel * 0.34
    : 1;

  return (
    <button
      type="button"
      className={`clara-medallion is-${state}${compact ? ' is-compact' : ''}`}
      disabled={disabled}
      aria-label={ariaLabel}
      aria-pressed={ariaPressed}
      onClick={onClick}
      style={{
        '--clara-core-scale': coreScale.toFixed(3),
        '--clara-ring-scale': ringScale.toFixed(3),
        '--clara-level': safeLevel.toFixed(3),
      }}
    >
      {/* Acoustic ripple aura (listening / speaking) */}
      <span className="clara-medallion__aura" aria-hidden="true" />
      <span className="clara-medallion__ripple" aria-hidden="true" />

      {/* Architectural SVG compass & orbital loading rings */}
      <svg
        className="clara-medallion__svg"
        viewBox="0 0 80 80"
        fill="none"
        aria-hidden="true"
      >
        {/* Outer fine-tick horological compass ring */}
        <circle
          className="clara-medallion__compass"
          cx="40"
          cy="40"
          r="36"
          strokeWidth="1"
          strokeDasharray="1.5 5.2"
          strokeLinecap="round"
        />

        {/* Hairline framing ring */}
        <circle
          className="clara-medallion__frame"
          cx="40"
          cy="40"
          r="30"
          strokeWidth="1"
        />

        {/* Orbital flight-arc loader (visible during composing / transcribing / preparing) */}
        <g className="clara-medallion__orbit-group">
          <circle
            className="clara-medallion__orbit-arc"
            cx="40"
            cy="40"
            r="30"
            strokeWidth="1.75"
            strokeDasharray="52 140"
            strokeLinecap="round"
          />
          <circle className="clara-medallion__beacon" cx="61.2" cy="18.8" r="3" />
        </g>

        {/* Counter-rotating delicate inner ellipse during composing */}
        <circle
          className="clara-medallion__orbit-inner"
          cx="40"
          cy="40"
          r="24"
          strokeWidth="1"
          strokeDasharray="18 58"
          strokeLinecap="round"
        />
      </svg>

      {/* Tactile center core */}
      <span className="clara-medallion__core" aria-hidden="true">
        {state === 'listening' ? (
          <span className="clara-medallion__stop" />
        ) : state === 'speaking' ? (
          <span className="clara-medallion__cadence">
            <i style={{ '--bar-w': 0.55 }} />
            <i style={{ '--bar-w': 1.0 }} />
            <i style={{ '--bar-w': 0.72 }} />
          </span>
        ) : state === 'composing' ? (
          <span className="clara-medallion__pulse-dot" />
        ) : (
          <svg
            className="clara-medallion__mic-icon"
            width={compact ? 13 : 14}
            height={compact ? 13 : 14}
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <rect x="9" y="2.5" width="6" height="11.5" rx="3" />
            <path d="M5.5 10.5a6.5 6.5 0 0 0 13 0" />
            <line x1="12" y1="17.5" x2="12" y2="21" />
            <line x1="8.5" y1="21" x2="15.5" y2="21" />
          </svg>
        )}
      </span>
    </button>
  );
}
