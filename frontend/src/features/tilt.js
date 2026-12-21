/**
 * features/tilt.js - pointer-driven 3D tilt for cards.
 *
 * Spread `tilt` onto an element that has the `tilt` class: the card leans toward the cursor and
 * anything inside marked `tilt__lift` floats above it. Mouse only, and off when the visitor asks
 * for reduced motion. The transform itself lives in features.css.
 */
function still() {
  return typeof window === 'undefined' || window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
}

export const tilt = {
  onPointerMove(event) {
    if (event.pointerType !== 'mouse' || still()) return;
    const card = event.currentTarget;
    const box = card.getBoundingClientRect();
    const x = (event.clientX - box.left) / box.width - 0.5;
    const y = (event.clientY - box.top) / box.height - 0.5;
    card.style.setProperty('--tilt-x', `${(-y * 7).toFixed(2)}deg`);
    card.style.setProperty('--tilt-y', `${(x * 9).toFixed(2)}deg`);
    card.style.setProperty('--glow-x', `${((x + 0.5) * 100).toFixed(1)}%`);
    card.style.setProperty('--glow-y', `${((y + 0.5) * 100).toFixed(1)}%`);
  },
  onPointerLeave(event) {
    for (const name of ['--tilt-x', '--tilt-y', '--glow-x', '--glow-y']) event.currentTarget.style.removeProperty(name);
  },
};
