/**
 * hud/Hud.jsx - the page shell every screen shares.
 *
 *   <NavBar>             one sticky header: brand, product tabs, traveller links
 *   <main>               the screen itself
 *
 * Home, Sightseeing and World Heritage render their own page inside <main>. Hotels & stays and
 * Holiday packages keep the 3D scene as a backdrop: a short heading, then the search panel
 * (`preferences`), then the results (`packageModifier`). The operator console uses the same two
 * slots without a scene.
 *
 *   preferences     → [HACKATHON_PREFERENCES_BUDGET_SLOT]  search panel under the heading
 *   packageModifier → [HACKATHON_PACKAGE_MODIFIER_SLOT]    results below the first screen
 *   navActions      → [HACKATHON_NAV_ACTIONS_SLOT]         right end of the header
 */
import NavBar from './NavBar.jsx';
import Hero from './Hero.jsx';
import Slot from './Slot.jsx';
import GridOverlay from './GridOverlay.jsx';
import './hud.css';

/**
 * @param {{
 *   children?: React.ReactNode,
 *   preferences?: React.ReactNode,
 *   packageModifier?: React.ReactNode,
 *   navActions?: React.ReactNode,
 *   mode?: 'home' | 'sightseeing' | 'heritage' | 'legacy' | 'prism' | 'operator',
 * }} props
 * @returns {JSX.Element}
 */
export default function Hud({ children, preferences, packageModifier, navActions, mode = 'legacy' }) {
  if (children) {
    return (
      <div className="site hud-sightseeing" data-mode={mode}>
        <NavBar actions={navActions} mode={mode} />
        <main>{children}</main>
      </div>
    );
  }
  if (mode === 'operator') {
    return (
      <div className="site hud-operator-shell" data-mode="operator">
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
  return (
    <div className="site" data-mode={mode}>
      <NavBar actions={navActions} mode={mode} />
      <div className="scroll-track">
        <main className="hud">
          <Hero mode={mode} />
          {/* [HACKATHON_PREFERENCES_BUDGET_SLOT] - the search panel for this product. */}
          <Slot name="HACKATHON_PREFERENCES_BUDGET_SLOT" className="slot--preferences">
            {preferences}
          </Slot>
        </main>
      </div>
      {/* [HACKATHON_PACKAGE_MODIFIER_SLOT] - results; collapses to nothing while empty. */}
      <Slot name="HACKATHON_PACKAGE_MODIFIER_SLOT" className="slot--modifier">
        {packageModifier}
      </Slot>
      <GridOverlay />
    </div>
  );
}
