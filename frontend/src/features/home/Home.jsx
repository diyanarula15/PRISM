/**
 * features/home/Home.jsx - the PRISM front door.
 *
 * HomeSearch sits in the lower-left of the hero, where the flight-window entry settles: one panel
 * with a tab per product, so a visitor searches from the first screen and the 3D scene keeps the
 * rest of the view. HomeSections follows below the fold. Every choice hands off by address to the
 * product's own page.
 */
import { useEffect, useRef, useState } from 'react';
import { journeyHref, useJourney } from '../../state/journey.js';
import { getPrismDestinations } from '../../services/prismApi.js';
import { createSpeechController } from '../../services/speech/speechRecognizer.js';
import ClaraMedallion from '../quick-request/ClaraMedallion.jsx';
import Postcard from '../sightseeing/Postcard.jsx';
import { plural } from '../format.js';
import { tilt } from '../tilt.js';
import { requestKind } from '../quick-request/claraPages.js';
import '../quick-request/QuickRequest.css';
import '../sightseeing/sightseeing.css';
import './home.css';

const HERITAGE = 'World Heritage';

const TABS = [
  { id: 'sightseeing', label: 'Sightseeing', go: 'Search' },
  { id: 'stays', label: 'Hotels & stays', go: 'Find stays', note: 'Pick a stay and see how it fits your budget, days and outings.' },
  { id: 'holiday', label: 'Build my holiday', go: 'Start planning', note: 'Flights, stays, transfers and sightseeing choreographed into one plan.' },
  { id: 'heritage', label: 'World Heritage', go: 'Search' },
];

const PRODUCTS = [
  { href: '/?view=sightseeing', name: 'Sightseeing', line: 'One attraction, every supplier. See what each ticket includes before you compare prices.' },
  { href: '/?demo=prism', name: 'Hotels & stays', line: 'Choose a stay and watch it reshape your budget, your days and the distance to each outing.' },
  { href: '/?view=trips', name: 'Build my holiday', line: 'Flights, hotels, transfers and landmarks, tailored to your budget and pace in one plan.' },
  { href: '/?view=heritage', name: 'World Heritage', line: 'Over a thousand UNESCO sites, by country and category, each with guided and self-guided tours.' },
];

const ASKS = ['Desert safari in Dubai with dinner and pickup', 'Museums in Kyoto under 2 hours', 'Family tours in Singapore with free cancellation'];
const HOLIDAY_ASK = '7 nights in Singapore from Bengaluru for 2 adults, 10 April, under 3.5 lakh';
const TOUR_ASKS = { Dubai: ASKS[0], Paris: 'Louvre in Paris', Orlando: 'Kennedy Space Center in Orlando' };
const HINTS = {
  Dubai: 'Burj Khalifa, desert safari…',
  Paris: 'Eiffel Tower, Louvre…',
  Orlando: 'Kennedy Space Center, ICON Park…',
};

let catalogue;
/** One read of the destination list, shared by the search panel and the sections below it. */
function useDestinations() {
  const [data, setData] = useState({ cities: [], stays: [], heritage: 0 });
  useEffect(() => {
    let live = true;
    catalogue ??= getPrismDestinations().catch((error) => { catalogue = undefined; throw error; });
    catalogue.then((result) => {
      if (!live) return;
      const sightseeing = result.sightseeing_destinations || result.destinations;
      setData({
        cities: sightseeing.filter((d) => d.name !== HERITAGE && d.counts.canonical_experiences > 0),
        stays: result.destinations.filter((d) => d.counts.canonical_hotels > 0),
        heritage: result.destinations.find((d) => d.name === HERITAGE)?.counts.canonical_experiences || 0,
      });
    }).catch(() => {});
    return () => { live = false; };
  }, []);
  return data;
}

function go(path, params = {}) {
  const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value));
  window.location.assign(query.size ? `${path}&${query}` : path);
}

function HomeAsk({ city, tab, navigate }) {
  const [holiday, stays, heritage] = ['holiday', 'stays', 'heritage'].map((id) => tab === id);
  const [ask, setAsk] = useState('');
  const [voice, setVoice] = useState({ status: 'idle' });
  const field = useRef(null);
  const listening = voice.status === 'listening' || voice.status === 'connecting';
  const transcribing = voice.status === 'transcribing';
  const busy = listening || transcribing;

  function handoff(text, spoken = false) {
    const request = text.trim();
    if (!request) return;
    const asked = { ask: request.slice(0, 2000), ...(spoken && { voice: '1' }) };
    // The words choose the page. The open tab settles anything unclear, and a holiday may well mention its outings.
    const kind = requestKind(request);
    const page = !kind || (holiday && kind === 'sightseeing') ? (holiday ? 'holiday' : stays ? 'stays' : 'sightseeing') : kind;
    if (page === 'holiday') navigate('/?view=trips', asked);
    else if (page === 'stays') navigate('/?demo=prism', { destination: stays ? city : '', ...asked });
    else navigate(heritage ? '/?view=heritage' : '/?view=sightseeing', { destination: heritage ? HERITAGE : city, ...asked });
  }

  // A change of tab or city remounts this form and cancels the old recording.
  const [controller] = useState(() => createSpeechController({
    context: holiday ? 'wanderline' : stays ? 'prism' : 'sightseeing',
    onUpdate: (snapshot) => {
      setVoice(snapshot);
      if (snapshot.status === 'error') field.current?.focus();
    },
    onFinal: (transcript) => handoff(transcript, true),
  }));
  useEffect(() => () => controller.cancel(), [controller]);
  function toggleMic() {
    if (transcribing) controller.cancel();
    else if (listening) controller.stop();
    else void controller.start();
  }
  const example = holiday ? '7 nights in Singapore from Bengaluru for 2' : stays ? `A quiet hotel in ${city || 'Bali'} for 3 days` : heritage ? 'Taj Mahal in India' : TOUR_ASKS[city] || `Guided tours in ${city || 'Dubai'}`;
  const caption = voice.status === 'connecting' ? 'Starting microphone…' : transcribing ? 'Transcribing…' : [voice.finalText, voice.interimText].filter(Boolean).join(' ') || 'Listening…';
  return (
    <form className="home-ask" onSubmit={(event) => { event.preventDefault(); if (busy || !ask.trim()) toggleMic(); else handoff(ask); }}>
      <ClaraMedallion compact state={listening ? 'listening' : transcribing ? 'composing' : 'idle'}
        level={voice.audioLevel} ariaPressed={listening} onClick={toggleMic}
        ariaLabel={listening ? 'Stop voice input' : transcribing ? 'Cancel transcription' : 'Speak to Clara'} />
      <input ref={field} type="text" maxLength={2000} value={busy ? caption : ask} readOnly={busy}
        onChange={(event) => { setAsk(event.target.value); if (voice.errorMessage) setVoice({ status: 'idle' }); }}
        aria-label={holiday ? 'Ask Clara to plan a holiday' : stays ? 'Ask Clara for a stay' : 'Ask Clara for sightseeing'} placeholder={`Ask Clara “${example}”`} />
      <button type="submit" className="btn btn--small">
        {listening ? 'Stop' : transcribing ? 'Cancel' : 'Ask Clara'}
      </button>
      {voice.errorMessage && <p role="alert">{voice.errorMessage}</p>}
    </form>
  );
}

export function HomeSearch({ navigate = go }) {
  const { cities, stays } = useDestinations();
  const { pkg } = useJourney();
  const [tab, setTab] = useState('sightseeing');
  const [city, setCity] = useState('');
  const [what, setWhat] = useState('');
  const active = TABS.find((entry) => entry.id === tab);
  const places = tab === 'stays' ? stays : cities;
  const selected = places.find((d) => d.name === city) || places.find((d) => d.name === 'Dubai') || places[0];
  const chosen = selected?.name || '';

  function submit(event) {
    event.preventDefault();
    if (tab === 'sightseeing') navigate('/?view=sightseeing', { destination: chosen, q: what.trim() });
    else if (tab === 'stays') navigate('/?demo=prism', { destination: chosen });
    else if (tab === 'heritage') navigate('/?view=heritage', { q: what.trim() });
    else navigate(journeyHref('legacy'));
  }

  return (
    <section className="planner home-panel" aria-label="Search PRISM">
      <div className="home-tabs" role="tablist" aria-label="What are you looking for?">
        {TABS.map((entry) => (
          <button key={entry.id} type="button" role="tab" id={`home-tab-${entry.id}`} aria-selected={tab === entry.id}
            aria-controls="home-search" onClick={() => { setTab(entry.id); setWhat(''); }}>
            {entry.label}
          </button>
        ))}
      </div>
      <form className="planner__fields home-fields" id="home-search" role="tabpanel" aria-labelledby={`home-tab-${tab}`} onSubmit={submit}>
        {(tab === 'sightseeing' || tab === 'stays') && (
          <label className="field home-field--city">
            <span className="field__label">Destination</span>
            <select className="field__control" value={chosen} onChange={(event) => setCity(event.target.value)} disabled={!places.length}>
              {places.length ? places.map((d) => <option key={d.name}>{d.name}</option>) : <option>Loading…</option>}
            </select>
          </label>
        )}
        {(tab === 'sightseeing' || tab === 'heritage') && (
          <label className="field home-field--what">
            <span className="field__label">{tab === 'heritage' ? 'Site or place' : 'Attraction or activity'}</span>
            <input className="field__control" type="search" maxLength={200} value={what} onChange={(event) => setWhat(event.target.value)}
              placeholder={tab === 'heritage' ? 'Taj Mahal, Machu Picchu…' : HINTS[chosen] || 'Attraction or tour…'} />
          </label>
        )}
        {active.note && <p className="home-note">{active.note}</p>}
        <button type="submit" className="btn btn--primary planner__submit">{tab === 'holiday' && pkg ? 'Resume holiday' : active.go} <span aria-hidden="true">→</span></button>
      </form>
      <HomeAsk key={`${tab}-${chosen}`} city={chosen} tab={tab} navigate={navigate} />
    </section>
  );
}

export function HomeSections() {
  const { cities, stays, heritage } = useDestinations();
  const supplierCities = cities.filter((d) => d.snapshot_dates?.length);
  const examples = supplierCities.length
    ? supplierCities.map(({ name }) => ({ destination: name, ask: TOUR_ASKS[name] || `Guided tours in ${name}` }))
    : ASKS.map((ask) => ({ ask }));
  const stayCounts = new Map(stays.map((d) => [d.name, d.counts.canonical_hotels]));
  return (
    <div className="home">
      {cities.length > 0 && (
        <section aria-labelledby="home-cities">
          <header className="home-head">
            <p className="home-eyebrow">Destinations</p>
            <h2 id="home-cities">Where PRISM flies<span>.</span></h2>
            {heritage > 0 && <a className="home-more" href="/?view=heritage">Browse {heritage.toLocaleString('en-US')} World Heritage sites <span aria-hidden="true">→</span></a>}
          </header>
          <div className="home-cities">
            {cities.map((d, index) => (
              <article key={d.name} className="home-city tilt" style={{ '--i': index }} {...tilt}>
                <a className="home-city__art tilt__lift" href={`/?view=sightseeing&destination=${encodeURIComponent(d.name)}`} tabIndex={-1} aria-hidden="true">
                  <Postcard cityCard item={d} />
                </a>
                <div className="home-city__copy">
                  <p>{d.snapshot_dates?.length
                    ? `${plural(d.recordings, 'stored price')} · ${plural(d.snapshot_dates.length, 'date')}`
                    : d.city_or_region}</p>
                  <h3>{d.name}</h3>
                  <div>
                    <a href={`/?view=sightseeing&destination=${encodeURIComponent(d.name)}`}>{plural(d.counts.canonical_experiences, d.snapshot_dates ? 'tour group' : 'attraction')} <span aria-hidden="true">→</span></a>
                    {stayCounts.has(d.name) && <a href={`/?demo=prism&destination=${encodeURIComponent(d.name)}`}>{plural(stayCounts.get(d.name), 'stay')} <span aria-hidden="true">→</span></a>}
                  </div>
                </div>
              </article>
            ))}
          </div>
        </section>
      )}

      <section aria-labelledby="home-products">
        <header className="home-head">
          <p className="home-eyebrow">One place for the whole trip</p>
          <h2 id="home-products">Four ways in<span>.</span></h2>
        </header>
        <ol className="home-products">
          {PRODUCTS.map((product, index) => (
            <li key={product.name}>
              <a href={product.href === '/?view=trips' ? journeyHref('legacy') : product.href}>
                <span className="home-products__no">{String(index + 1).padStart(2, '0')}</span>
                <strong>{product.name}</strong>
                <span className="home-products__line">{product.line}</span>
                <span className="home-products__go" aria-hidden="true">→</span>
              </a>
            </li>
          ))}
        </ol>
      </section>

      <section className="home-clara" aria-labelledby="home-clara">
        <header className="home-head">
          <p className="home-eyebrow">Clara</p>
          <h2 id="home-clara">Or just say it<span>.</span></h2>
        </header>
        <div className="home-asks">
          <button type="button" onClick={() => go('/?view=trips', { ask: HOLIDAY_ASK })}>“{HOLIDAY_ASK}” <span aria-hidden="true">→</span></button>
          {examples.map((example) => (
            <button key={example.ask} type="button" onClick={() => go('/?view=sightseeing', example)}>“{example.ask}” <span aria-hidden="true">→</span></button>
          ))}
        </div>
        <p className="home-foot">{supplierCities.length > 0
          ? 'Supplier tours show stored prices for the recorded dates only. Live booking is unavailable. Other tours and stays use demo data.'
          : 'Attractions, stays and prices use demo data.'} World Heritage site names and locations come from a public Kaggle dataset.</p>
      </section>
    </div>
  );
}
