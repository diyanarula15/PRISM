/**
 * hud/Hud.jsx - the 2D interface layer, laid out on the 3×3 thirds grid.
 *
 * Structure during the flight-window intro
 *   <div.scroll-track>   tall element (280vh) that provides the scroll
 *     <main.hud>         distance; the HUD inside is sticky, so it stays
 *   </div>               pinned for the whole 3D opening sequence.
 *   <Slot modifier>      normal page flow resumes right below the track.
 *
 * Hotels and sightseeing use a natural-height track over the settled scene.
 *
 * This is THE file to open when adding UI. Each hackathon widget has a
 * pre-positioned slot; pass your component through the matching prop from
 * `App.jsx` (or render it directly inside the <Slot> below).
 *
 *   preferences     → [HACKATHON_PREFERENCES_BUDGET_SLOT]  lower third of Stage 3, cols 1–3
 *   packageModifier → [HACKATHON_PACKAGE_MODIFIER_SLOT]    immediately below the scroll canvas
 *   navActions      → [HACKATHON_NAV_ACTIONS_SLOT]         right end of the nav bar
 *
 * See hud.css for the grid map and the stage-driven visibility rules.
 */

import NavBar from './NavBar.jsx';
import Hero from './Hero.jsx';
import ScrollCue from './ScrollCue.jsx';
import Slot from './Slot.jsx';
import GridOverlay from './GridOverlay.jsx';
import './hud.css';

/**
 * @param {{
 *   children?: React.ReactNode,
 *   mode?: 'home' | 'legacy' | 'prism' | 'sightseeing' | 'heritage' | 'operator',
 *   intro?: boolean,
 *   preferences?: React.ReactNode,
 *   packageModifier?: React.ReactNode,
 *   navActions?: React.ReactNode,
 * }} props
 * @returns {JSX.Element}
 */
export default function Hud({ children, preferences, packageModifier, navActions, mode = 'legacy', intro = mode === 'legacy' || mode === 'home' }) {
  if (mode === 'operator') {
    return (
      <div className="hud-operator-shell" data-mode="operator">
        <NavBar actions={navActions} mode={mode} />
        <main className="hud-operator-main">
          <Slot name="HACKATHON_PREFERENCES_BUDGET_SLOT" className="slot--operator-header">
            {preferences}
          </Slot>
          <Slot name="HACKATHON_PACKAGE_MODIFIER_SLOT" className="slot--modifier">
            {packageModifier}
          </Slot>
        </main>
        <GridOverlay />
      </div>
    );
  }

  const sightseeing = mode === 'sightseeing' || mode === 'heritage';
  const flow = mode === 'prism' || sightseeing;
  return (
    <>
      {/* Only the intro gives scene/choreography.js a scroll track to measure. */}
      <div className={`scroll-track${intro ? '' : ' scroll-track--prism'}${flow ? ' scroll-track--flow' : ''}`} {...(intro ? { 'data-scroll-track': '' } : {})}>
        <main className="hud" data-mode={mode}>
          <NavBar actions={navActions} mode={mode} />
          {sightseeing ? children : (
            <>
              <Hero mode={mode} />
              {intro && <ScrollCue skipLabel={mode === 'home' ? 'Skip to search' : undefined} />}
              <Slot name="HACKATHON_PREFERENCES_BUDGET_SLOT" className="slot--preferences">
                {preferences}
              </Slot>
            </>
          )}
        </main>
      </div>

      {!sightseeing && (
        <Slot name="HACKATHON_PACKAGE_MODIFIER_SLOT" className="slot--modifier">
          {packageModifier}
        </Slot>
      )}

      <GridOverlay />
    </>
  );
}
