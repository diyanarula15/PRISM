/**
 * hud/products.jsx - the traveller products, in one place.
 *
 * The header tabs and the home page panel both read this list, so every screen names, orders and
 * links the products the same way.
 */
const icon = (children) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {children}
  </svg>
);

export const PRODUCTS = [
  {
    mode: 'sightseeing', href: '/?view=sightseeing', label: 'Sightseeing',
    blurb: 'One attraction, every supplier. Compare tickets and what each includes.',
    icon: icon(<><path d="M12 21s-6.5-5.6-6.5-10.5a6.5 6.5 0 0 1 13 0C18.5 15.4 12 21 12 21Z" /><circle cx="12" cy="10.5" r="2.3" /></>),
  },
  {
    mode: 'prism', href: '/?demo=prism', label: 'Hotels & stays',
    blurb: 'Pick a stay and see how it fits your budget, days and outings.',
    icon: icon(<><path d="M3 20V7.500a1.5 1.5 0 0 1 1.5-1.500H10v14M10 10h9.500A1.5 1.5 0 0 1 21 11.500V20M2 20h20" /><path d="M6 10h1.500M6 13.500h1.500M14 14h3M14 17h3" /></>),
  },
  {
    mode: 'legacy', href: '/?view=trips', label: 'Holiday packages',
    blurb: 'Flights, stays, transfers and sightseeing built into one plan.',
    icon: icon(<><path d="M4 8.500h16a1 1 0 0 1 1 1V19a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9.500a1 1 0 0 1 1-1Z" /><path d="M9 8.500V6a1.5 1.5 0 0 1 1.5-1.500h3A1.5 1.5 0 0 1 15 6v2.500M3 13.500h18" /></>),
  },
  {
    mode: 'heritage', href: '/?view=heritage', label: 'World Heritage',
    blurb: 'Browse 1,200+ UNESCO sites by country and category.',
    icon: icon(<><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3c2.6 2.5 3.9 5.5 3.9 9s-1.3 6.5-3.9 9c-2.6-2.5-3.9-5.5-3.9-9S9.4 5.5 12 3Z" /></>),
  },
];

export const BRAND = 'BuildMyHoliday';
