/**
 * hud/NavBar.jsx - the one site header, shared by every screen.
 *
 * Brand in the top-left corner, the product tabs beside it, and the traveller's own links (saved
 * trips, booking lookup) on the right. The operator console is a partner tool, so it sits apart
 * from the products as a quiet link.
 */
import Slot from './Slot.jsx';
import { BRAND, PRODUCTS } from './products.jsx';

/**
 * Brand mark: ink orbit + accent dot (also the favicon in index.html).
 * @returns {JSX.Element}
 */
function BrandMark() {
  return (
    <svg className="nav__mark" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="9" stroke="var(--color-ink)" strokeWidth="2.5" />
      <circle cx="18.5" cy="5.5" r="3.5" fill="var(--color-accent)" stroke="var(--color-canvas)" strokeWidth="1.5" />
    </svg>
  );
}

/**
 * @param {{ actions?: React.ReactNode, mode: 'home' | 'sightseeing' | 'heritage' | 'legacy' | 'prism' | 'operator' }} props
 *   actions - widgets (saved trips, booking lookup) mounted in the [HACKATHON_NAV_ACTIONS_SLOT].
 * @returns {JSX.Element}
 */
export default function NavBar({ actions, mode }) {
  return (
    <header className="nav">
      <a className="nav__brand" href="/" aria-label={`${BRAND} - home`}>
        <BrandMark />
        <span className="nav__wordmark">Build<span>My</span>Holiday</span>
      </a>
      <nav className="nav__features" aria-label="Primary">
        <ul className="nav__links">
          {PRODUCTS.map((product) => (
            <li key={product.mode}>
              <a className="nav__link" href={product.href} aria-current={mode === product.mode ? 'page' : undefined}>
                {product.icon}
                <span>{product.label}</span>
              </a>
            </li>
          ))}
        </ul>
      </nav>
      <div className="nav__right">
        {/* [HACKATHON_NAV_ACTIONS_SLOT] - saved trips / find booking */}
        <Slot name="HACKATHON_NAV_ACTIONS_SLOT" className="slot--nav-actions">
          {actions}
        </Slot>
        <a className="nav__partner" href="/?demo=prism&view=operator" aria-current={mode === 'operator' ? 'page' : undefined}>
          Partner console
        </a>
      </div>
    </header>
  );
}
