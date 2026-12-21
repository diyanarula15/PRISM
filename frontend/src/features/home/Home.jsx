/**
 * features/home/Home.jsx - the front door.
 *
 * One search panel with a tab per product, so a visitor picks what they came for and searches from
 * the first screen. Every tab hands off to the product's own page with the choice already applied.
 */
import { useEffect, useState } from 'react';
import { getPrismDestinations } from '../../services/prismApi.js';
import { PRODUCTS } from '../../hud/products.jsx';
import ClaraMedallion from '../quick-request/ClaraMedallion.jsx';
import { plural } from '../format.js';
import '../quick-request/QuickRequest.css';
import './home.css';

const HERITAGE = 'World Heritage';
const ASK_SAMPLES = ['Desert safari in Dubai with dinner and pickup', 'Museums in Kyoto under 2 hours', 'Free cancellation family tours in Singapore'];

function go(path, params) {
  const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value));
  window.location.assign(`${path}${query.size ? (path.includes('?') ? '&' : '?') + query : ''}`);
}

function Destination({ cities, value, onChange }) {
  return (
    <label className="home-field">
      <span>Destination</span>
      <select value={value} onChange={(event) => onChange(event.target.value)} disabled={!cities.length}>
        {cities.length ? cities.map((city) => <option key={city.name}>{city.name}</option>) : <option>Loading…</option>}
      </select>
    </label>
  );
}

export default function Home() {
  const [tab, setTab] = useState('sightseeing');
  const [cities, setCities] = useState([]);
  const [heritage, setHeritage] = useState(0);
  const [city, setCity] = useState('');
  const [what, setWhat] = useState('');
  const [ask, setAsk] = useState('');

  useEffect(() => {
    const abort = new AbortController();
    getPrismDestinations({ signal: abort.signal }).then((data) => {
      const found = data.destinations.filter((d) => d.name !== HERITAGE && d.counts.canonical_experiences > 0);
      setCities(found);
      setCity(found.some((d) => d.name === 'Dubai') ? 'Dubai' : found[0]?.name || '');
      setHeritage(data.destinations.find((d) => d.name === HERITAGE)?.counts.canonical_experiences || 0);
    }).catch(() => {});
    return () => abort.abort();
  }, []);

  const active = PRODUCTS.find((product) => product.mode === tab);

  function submit(event) {
    event.preventDefault();
    if (tab === 'sightseeing') go('/?view=sightseeing', { destination: city, q: what.trim() });
    else if (tab === 'prism') go('/?demo=prism', { destination: city });
    else if (tab === 'heritage') go('/?view=heritage', { q: what.trim() });
    else go('/?view=trips', {});
  }

  return (
    <div className="home">
      <section className="home-hero">
        <div className="home-wrap">
          <p className="home-kicker">Sightseeing · Stays · Holiday packages</p>
          <h1>Where to next<span>?</span></h1>
          <p className="home-lede">Compare every supplier for the same attraction, choose a stay, or have the whole holiday built for you.</p>
        </div>
      </section>

      <section className="home-wrap home-panel" aria-label="Search">
        <div className="home-tabs" role="tablist" aria-label="What are you looking for?">
          {PRODUCTS.map((product) => (
            <button key={product.mode} type="button" role="tab" id={`home-tab-${product.mode}`} aria-selected={tab === product.mode}
              aria-controls="home-search" onClick={() => { setTab(product.mode); setWhat(''); }}>
              {product.icon}
              <span>{product.label}</span>
            </button>
          ))}
        </div>
        <form className="home-search" id="home-search" role="tabpanel" aria-labelledby={`home-tab-${tab}`} onSubmit={submit}>
          {(tab === 'sightseeing' || tab === 'prism') && <Destination cities={cities} value={city} onChange={setCity} />}
          {(tab === 'sightseeing' || tab === 'heritage') && (
            <label className="home-field home-field--wide">
              <span>{tab === 'heritage' ? 'Site or place' : 'Attraction or activity'}</span>
              <input type="search" maxLength={200} value={what} onChange={(event) => setWhat(event.target.value)}
                placeholder={tab === 'heritage' ? 'Taj Mahal, Machu Picchu, Galápagos…' : 'Burj Khalifa, desert safari, museums…'} />
            </label>
          )}
          {(tab === 'prism' || tab === 'legacy') && <p className="home-note">{active.blurb}</p>}
          <button type="submit" className="home-go">
            {tab === 'legacy' ? 'Start planning' : tab === 'prism' ? 'Find stays' : 'Search'}
          </button>
        </form>
        <form className="home-ask" onSubmit={(event) => { event.preventDefault(); if (ask.trim()) go('/?view=sightseeing', { ask: ask.trim() }); }}>
          <ClaraMedallion compact state="idle" level={0} ariaLabel="Type a request for Clara" onClick={() => document.getElementById('home-ask')?.focus()} />
          <input id="home-ask" type="text" maxLength={2000} value={ask} onChange={(event) => setAsk(event.target.value)}
            aria-label="Ask Clara for sightseeing" placeholder="Or just ask Clara: “desert safari in Dubai with dinner on 12 April”" />
          <button type="submit" className="btn btn--small" disabled={!ask.trim()}>Ask Clara</button>
        </form>
        <p className="home-samples">
          <span>Try</span>
          {ASK_SAMPLES.map((sample) => (
            <button key={sample} type="button" onClick={() => go('/?view=sightseeing', { ask: sample })}>{sample}</button>
          ))}
        </p>
      </section>

      {cities.length > 0 && (
        <section className="home-wrap home-section" aria-labelledby="home-cities">
          <div className="home-section__head">
            <h2 id="home-cities">Popular destinations</h2>
            {heritage > 0 && <a href="/?view=heritage">Browse {heritage.toLocaleString('en-US')} World Heritage sites →</a>}
          </div>
          <div className="home-cities">
            {cities.map((d, index) => (
              <article key={d.name} className={`home-city home-city--${index % 3}`}>
                <p>{d.city_or_region}</p>
                <h3>{d.name}</h3>
                <div>
                  <a href={`/?view=sightseeing&destination=${encodeURIComponent(d.name)}`}>{plural(d.counts.canonical_experiences, 'attraction')} →</a>
                  {d.counts.canonical_hotels > 0 && <a href={`/?demo=prism&destination=${encodeURIComponent(d.name)}`}>{plural(d.counts.canonical_hotels, 'stay')} →</a>}
                </div>
              </article>
            ))}
          </div>
        </section>
      )}

      <section className="home-wrap home-section" aria-labelledby="home-how">
        <div className="home-section__head"><h2 id="home-how">One place for the whole trip</h2></div>
        <div className="home-products">
          {PRODUCTS.map((product) => (
            <a key={product.mode} href={product.href}>
              {product.icon}
              <strong>{product.label}</strong>
              <span>{product.blurb}</span>
            </a>
          ))}
        </div>
        <p className="home-foot">Demo inventory: attractions, stays and prices are sample data. World Heritage site names and locations come from a public Kaggle dataset.</p>
      </section>
    </div>
  );
}
