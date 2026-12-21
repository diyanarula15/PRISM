/**
 * hud/Hero.jsx - unboxed hero copy floating over the 3D scene.
 *
 * Anchored at the UPPER-LEFT thirds intersection (left vertical third,
 * centred on the upper horizontal third line), which keeps the entire
 * bottom third of the viewport free for widgets.
 *
 * Reveal: every line sits in an overflow-hidden mask and slides up when the
 * scroll sequence reaches Stage 3 (`<html data-stage="hero">`, set by
 * scene/choreography.js). Pure CSS - see `.mask` in hud.css.
 * Copy lives in the constants below.
 */

const HERO_COPY = {
  home: {
    eyebrow: 'PRISM · Travel, compared',
    titleLines: ['Every trip,', 'through one', 'prism'],
    tagline: 'Sightseeing, stays and complete holidays from every supplier, grouped and compared side by side.',
  },
  legacy: {
    eyebrow: 'Full trips',
    titleLines: ['Complete journeys,', 'effortlessly', 'choreographed'],
    tagline: 'Flights, stays, transfers, and local landmarks, tailored to your budget and pace in one seamless plan.',
  },
  prism: {
    eyebrow: 'Hotels & stays',
    titleLines: ['Compare stays,', 'plan your', 'days'],
    tagline: 'Compare hotel offers and see how a stay fits your budget, activities, and time on the ground.',
  },
  operator: {
    eyebrow: 'PRISM · TBO Inventory Operations',
    titleLines: ['Inventory console,', 'human-in-the-loop', 'match review'],
    tagline: 'Inspect uncertain hotel, room, and experience matches side-by-side, lock canonical overrides, and audit every revision.',
  },
};

/**
 * A single line-mask: the child slides up from behind its own clip box.
 * @param {{ index: number, children: React.ReactNode }} props
 *   index - stagger order (each step delays the slide by 90ms).
 * @returns {JSX.Element}
 */
function Mask({ index, children }) {
  return (
    <span className="mask" style={{ '--i': index }}>
      <span className="mask__inner">{children}</span>
    </span>
  );
}

/**
 * Hero eyebrow, display title and tagline. No buttons, inputs or boxes.
 * @param {{ mode?: 'legacy' | 'prism' | 'operator' }} [props]
 * @returns {JSX.Element}
 */
export default function Hero({ mode = 'legacy' }) {
  const copy = HERO_COPY[mode] ?? HERO_COPY.legacy;
  return (
    <section className="hero" aria-labelledby="hero-title">
      <p className="hero__eyebrow">
        <Mask index={0}>{copy.eyebrow}</Mask>
      </p>
      <h1 className="hero__title" id="hero-title">
        {copy.titleLines.map((line, i) => (
          <Mask key={line} index={i + 1}>
            {line}
            {i === copy.titleLines.length - 1 && <span className="hero__accent">.</span>}
            {' '}
          </Mask>
        ))}
      </h1>
      <p className="hero__tagline">
        <Mask index={copy.titleLines.length + 1}>{copy.tagline}</Mask>
      </p>
    </section>
  );
}
