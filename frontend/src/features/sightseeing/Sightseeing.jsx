import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { journeyHref, previewStayHref, useJourney } from '../../state/journey.js';
import { useStore } from '../../state/store.js';
import { parseSightseeingRequest } from '../../services/quickRequestApi.js';
import PrismVoiceFill from '../prism/PrismVoiceFill.jsx';
import { tilt } from '../tilt.js';
import DateField from '../DateField.jsx';
import { formatDate, formatDuration, formatINR, humanize, plural } from '../format.js';
import { createSightseeingStore, HERITAGE, PAGE_SIZE } from './sightseeingState.js';
import AvailabilityWeek from './AvailabilityWeek.jsx';
import { getExperienceFacets } from '../../services/prismApi.js';
import { Photo, SnapshotDates, SupplierCard, SupplierDetails, originalPrice } from './SupplierTours.jsx';
import TourActions from './TourActions.jsx';
import SupplierTag from '../SupplierTag.jsx';
import { offerElsewhere, pageHref, withTripDays } from '../quick-request/claraPages.js';
import './sightseeing.css';

const HeritagePhoto = lazy(() => import('./HeritagePhoto.jsx'));

function HeritageCover({ item, detail = false }) {
  return (
    <Suspense fallback={<span className="sg-heritage-cover" />}>
      <HeritagePhoto key={item.site.id} item={item} detail={detail} />
    </Suspense>
  );
}

const FILTERS = [
  ['free_cancellation', 'Free cancellation'], ['transfer', 'Transfers included'],
  ['guided', 'Guided'], ['meal', 'Meal included'],
];

function Grouping({ facets, onClick }) {
  return (
    <button className="sg-proof" onClick={onClick}>
      <span><b>{facets.listings.toLocaleString('en-US')}</b> Supplier listings</span>
      <svg viewBox="0 0 110 60" aria-hidden="true">
        {[6, 18, 30, 42, 54].map(y => (
          <g key={y}>
            <path d={`M4 ${y} C52 ${y} 55 30 103 30`} />
            <circle cx="4" cy={y} r="2.5" />
          </g>
        ))}
        <circle cx="103" cy="30" r="5" />
      </svg>
      <span><b>{facets.attractions.toLocaleString('en-US')}</b> {facets.snapshot_dates ? 'Tour groups' : 'Attractions'}</span>
      <span className="sg-explain">How PRISM groups tours ↗</span>
    </button>
  );
}

const CLARA_SAMPLES = [
  { label: 'Desert safari · dinner · pickup', text: 'Desert safari in Dubai with dinner and hotel pickup' },
  { label: 'Kyoto museums · under 2 hours', text: 'Museums in Kyoto under 2 hours' },
  { label: 'Free cancellation · family', text: 'Family things to do with free cancellation' },
];
const SUPPLIER_SAMPLES = [
  { label: 'Dinner + free cancellation', text: 'Show me all tours with dinner and free cancellation' },
  { label: 'Dubai · safari + dinner', text: 'Desert safari in Dubai with dinner and pickup' },
  { label: 'Paris · Louvre', text: 'Louvre in Paris' },
  { label: 'Orlando · Space Center', text: 'Kennedy Space Center in Orlando' },
];
const HERITAGE_SAMPLES = [
  { label: 'India · cultural', text: 'Cultural sites in India' },
  { label: 'Natural sites · guided', text: 'Natural sites with a guide' },
  { label: 'Machu Picchu', text: 'Machu Picchu with free cancellation' },
];

function searchReply(page, filters) {
  if (page.total) return null;
  const options = page.alternatives || [];
  if (!options.length) {
    return filters.date
      ? 'I couldn’t find a match on that date. Try a different date or remove a filter.'
      : 'I couldn’t find that combination. Try a different attraction or remove a filter.';
  }
  const first = options[0];
  const count = plural(options.length, 'close match', 'close matches');
  if (page.snapshots && filters.free_cancellation && first.filters.refundable) {
    const meal = first.filters.meal_type;
    const included = meal ? `includes ${meal} and is` : 'is';
    return `I couldn’t confirm free cancellation. I found ${count}. The first option ${included} refundable, but cancellation fees may apply.`;
  }
  return `No tour matched every filter. I found ${count}. ${first.changes.join(', ')} for the first option.`;
}

/** Clara: say or type what you want and the filters below are set for you. */
function Clara({ state, store, initial }) {
  const { destination, facets } = state;
  const [filled, setFilled] = useState([]);
  const [handoff] = useState(() => new URLSearchParams(initial ? window.location.search : ''));
  const snapshot = facets?.snapshot_dates;
  const { pkg } = useJourney();
  async function parse(said, { signal }) {
    // This page always answers with tours. A request for another page gets its link beside them (see claraPages.js).
    const link = offerElsewhere(said, 'sightseeing', { pkg });
    if (link?.kind === 'itinerary') return { status: 'NO_MATCH', applied: [], filters: {}, link };
    const text = withTripDays(said, pkg);
    const { destination, destinations, facets, result } = await store.readyForRequest(signal);
    function run(options, range) {
      return parseSightseeingRequest(text, {
        signal, destination, destinations,
        categories: options.categories || [],
        languages: options.languages.map(entry => entry.language),
        countries: options.countries || [],
        ...(options.snapshot_dates ? { snapshot_dates: options.snapshot_dates } :
          range?.start && range.end ? { date_range: range } : {}),
      });
    }
    const parsed = await run(facets, result?.date_range);
    if (link) {
      // The leftover words describe the flight or the hotel, so they are not a tour's name.
      const { q, ...filters } = parsed.filters;
      return { ...parsed, filters, link, concierge_reply: `I find tours on this page, so here is ${parsed.destination || destination}.`,
        ...(parsed.destination && { target: await getExperienceFacets(parsed.destination, { signal }) }) };
    }
    if (parsed.found_in) {
      return { ...parsed, link: { label: `See it in ${parsed.found_in} →`, href: pageHref('sightseeing', { destination: parsed.found_in, ask: said }) } };
    }
    if (!parsed.destination || parsed.destination === destination) return parsed;
    // A different city can have different guide languages, categories and dates.
    const target = await getExperienceFacets(parsed.destination, { signal });
    if (!parsed.carry_filters) return { ...await run(target), target };
    // "What about Kyoto?" repeats the search there, without what only this city has.
    const { q, country, supplier, category, language, ...kept } = store.getState().filters;
    if (target.categories?.includes(category)) kept.category = category;
    if (target.languages?.some(entry => entry.language === language)) kept.language = language;
    return { ...parsed, filters: kept, target };
  }
  const heritage = destination === HERITAGE;
  return (
    <PrismVoiceFill
      form={state.filters}
      recentlyFilled={filled}
      speechContext="sightseeing"
      label="Ask Clara to filter sightseeing"
      inputLabel="Tell Clara what you want to see"
      placeholder={heritage ? 'Ask Clara: “cultural sites in Italy with a guide”' : snapshot ? 'Ask Clara: “Louvre in Paris on 30 January 2027”' : 'Ask Clara: “desert safari with dinner and pickup on 12 April”'}
      listeningHint="Listening… say a place, a kind of tour, a date or what should be included"
      samples={heritage ? HERITAGE_SAMPLES : snapshot ? SUPPLIER_SAMPLES : CLARA_SAMPLES}
      autoRunText={handoff.get('ask') || ''}
      autoRunVoice={handoff.get('voice') === '1'}
      parseRequest={parse}
      onLiveFill={async (parsed, { signal }) => {
        if (parsed.reset) {
          store.update({});
          setFilled([]);
          return { reset: true, applied: [] };
        }
        if (parsed.status !== 'UPDATED') return { applied: [] };
        const page = await store.applyRequest(parsed.destination, parsed.filters, parsed.target, parsed.replace_filters);
        if (!page || signal.aborted) return { cancelled: true };
        const reply = searchReply(page, store.getState().filters);
        setFilled(reply ? [] : parsed.applied.filter(key => key !== 'meal_type')
          .map(key => ({ q: 'search', max_duration_minutes: 'duration', meal: parsed.filters.meal_type }[key] || key)));
        return { applied: parsed.applied, reply };
      }}
    />
  );
}

function Filters({ state, store }) {
  const { filters, facets, result } = state;
  const snapshot = facets.snapshot_dates;
  const range = snapshot ? null : result?.date_range;
  const flags = snapshot ? [['refundable', 'Refundable'], ...FILTERS.slice(1)] : FILTERS;
  return (
    <section className="sg-controls" aria-label="Filter attractions">
      <div className="sg-bar">
        <label className="sg-search">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
            <circle cx="10" cy="10" r="7" /><path d="m15.5 15.5 6 6" />
          </svg>
          <input type="search" aria-label="Search attractions" maxLength={200}
            placeholder={state.destination === 'Dubai' ? 'Search Burj Khalifa, desert safari…' : state.destination === HERITAGE ? 'Search Taj Mahal, Galápagos…' : 'Search attractions…'}
            value={filters.q || ''} onChange={event => store.filter('q', event.target.value)} />
        </label>
        {snapshot && <select aria-label="Supplier" value={filters.supplier || ''}
          onChange={event => store.filter('supplier', event.target.value)}>
          <option value="">Both suppliers</option>
          {facets.suppliers.map(supplier => <option key={supplier} value={supplier}>{supplier.replace('Supplier', 'Supplier ')}</option>)}
        </select>}
        {facets.countries?.length > 0 && (
          <select className="sg-country" aria-label="Country or territory" value={filters.country || ''}
            onChange={event => store.filter('country', event.target.value)}>
            <option value="">All countries</option>
            {facets.countries.map(country => <option key={country}>{country}</option>)}
          </select>
        )}
        {facets.categories?.length > 0 && (
          <select aria-label="Tour category" value={filters.category || ''}
            onChange={event => store.filter('category', event.target.value)}>
            <option value="">All categories</option>
            {facets.categories.map(category => <option key={category} value={category}>{humanize(category)}</option>)}
          </select>
        )}
        {range?.start && range?.end && (
          <DateField className="sg-date" id="sightseeing-date" name="date" aria-label={filters.date ? `Visit on ${formatDate(filters.date)}` : 'Select visit date'}
            value={filters.date || ''} min={range.start} max={range.end} onChange={date => store.filter('date', date)} />
        )}
        {!snapshot && filters.date && <button className="sg-clear" aria-label="Clear date" onClick={() => store.filter('date', '')}>×</button>}
        <select aria-label="Guide language" value={filters.language || ''} disabled={!facets.languages.length}
          onChange={event => store.filter('language', event.target.value)}>
          <option value="">{facets.languages.length ? 'Guide language' : 'Languages unlisted'}</option>
          {facets.languages.map(({ language, attractions }) =>
            <option key={language} value={language}>{humanize(language)} ({attractions})</option>)}
        </select>
        <select aria-label="Maximum duration" value={filters.max_duration_minutes || ''}
          onChange={event => store.filter('max_duration_minutes', event.target.value)}>
          <option value="">Any duration</option>
          {[60, 120, 180, 240, 360].map(max => <option key={max} value={max}>Up to {formatDuration(max)}</option>)}
        </select>
      </div>
      <div className="sg-chips">
        {snapshot && filters.free_cancellation && <button aria-pressed="true" onClick={() => store.filter('free_cancellation', false)}>
          Free cancellation unverified ×
        </button>}
        {flags.map(([key, label]) => (
          <button key={key} aria-pressed={!!filters[key]} disabled={!facets[key] && !filters[key]}
            onClick={() => store.filter(key, !filters[key])}>
            <span aria-hidden="true">{filters[key] ? '✓' : '+'}</span> {key === 'meal' && filters.meal_type ? humanize(filters.meal_type) + ' included' : label}
          </button>
        ))}
        {range?.start && range?.end && (
          <button className="sg-compare-dates" aria-expanded={state.calendar.open} aria-controls="sg-week"
            onClick={() => state.calendar.open ? store.closeCalendar() : store.compareDates()}>
            {state.calendar.open ? 'Hide dates' : 'Compare dates'} <span aria-hidden="true">{state.calendar.open ? '−' : '＋'}</span>
          </button>
        )}
        {filters.sort === 'price' && <button aria-pressed="true" onClick={() => store.filter('sort', '')}>Lowest price first ×</button>}
        {filters.max_price_inr && <button aria-pressed="true" onClick={() => store.filter('max_price_inr', '')}>Under {formatINR(filters.max_price_inr)} ×</button>}
        {Object.keys(filters).length > 0 && <button className="sg-reset" onClick={() => store.update({})}>Clear all</button>}
      </div>
    </section>
  );
}

function price(amount, basis) {
  if (!Number.isFinite(amount)) return 'Price unlisted';
  return [formatINR(amount), humanize(basis).toLowerCase()].filter(Boolean).join(' ');
}

function Card({ item, index, onClick }) {
  const durations = item.variants.map(v => v.duration_minutes).filter(Number.isFinite);
  const times = durations.length ? [...new Set([Math.min(...durations), Math.max(...durations)])].map(formatDuration).join(' – ') : '';
  return (
    <button className="sg-card tilt" style={{ '--i': index }} onClick={onClick} {...tilt}>
      {item.site ? <HeritageCover item={item} /> : <Photo item={item} src={item.image} />}
      <span className="sg-copy">
        <span className="sg-meta">{[item.site?.countries.slice(0, 2).join(' · '), humanize(item.category), times].filter(Boolean).join('  ·  ')}</span>
        <strong>{item.name}</strong>
        <span className="sg-perks">
          {item.variants.slice(0, 2).map((variant, index) => {
            const first = variant.offers[0];
            return <span key={index}>
              <span>{variant.access || 'Option ' + (index + 1)}</span>
              <span>{variant.offers.length > 1 && 'From '}{price(first.price_inr, first.fee_basis)}</span>
            </span>;
          })}
        </span>
        <SupplierTag suppliers={item.supplier_count} saving={Math.max(0, ...item.variants.map(v => v.best?.saving_inr ?? 0))} upTo />
        <span className="sg-cta">
          <span className="sg-from">
            {Number.isFinite(item.min_price_inr) ? <><small>From</small> <b>{formatINR(item.min_price_inr)}</b> <small>{humanize(item.fee_basis).toLowerCase()}</small></> : <small>Price unlisted</small>}
          </span>
          <b className="sg-btn">{item.offer_count > 1 ? 'Compare' : 'Details'} <span aria-hidden="true">→</span></b>
        </span>
      </span>
    </button>
  );
}

function SupplierList({ items, open }) {
  const rows = items.flatMap(item => (item.listings || item.variants.flatMap(variant => variant.offers))
    .map(offer => ({ item, offer })));
  rows.sort((a, b) => a.offer.supplier.localeCompare(b.offer.supplier));
  return (
    <div className="sg-list">
      {rows.map(({ item, offer }) => (
        <button key={offer.id} onClick={() => open(item.listings ? { ...item, selectedId: offer.id } : item)}>
          <span>{offer.supplier}</span>
          <strong>{offer.name}</strong>
          <span>{item.listings ? originalPrice(offer) : price(offer.price_inr, offer.fee_basis)}</span>
          <b>See group →</b>
        </button>
      ))}
    </div>
  );
}

function ClosestMatches({ options, open, apply, explainRefunds }) {
  return (
    <div className="sg-nearby">
      <div className="sg-toolbar">
        <div aria-live="polite">
          <h2>No exact match · {plural(options.length, 'close option')}</h2>
          <p>{explainRefunds
            ? 'Refundable tours may still charge a cancellation fee. These suppliers don’t list fee-free cancellation terms.'
            : 'These tours come closest to your request. Your original filters are still selected.'}</p>
        </div>
      </div>
      <div className="sg-grid">
        {options.map(({ item, changes, kept, filters }) => {
          const supplierTour = Boolean(item.listings);
          const offer = supplierTour ? item.listings[0] : item.variants[0].offers[0];
          const date = filters.date || offer.observed;
          return (
            <article className="sg-alternative" key={offer.id}>
              <button className="sg-card" onClick={() => open({ ...item, suggestedDate: date })}>
                {item.site ? <HeritageCover item={item} /> : <Photo item={item} src={item.image} />}
                <span className="sg-copy">
                  <span className="sg-meta">
                    {offer.supplier.replace('Supplier', 'Supplier ')}{date && ` · ${formatDate(date)}`}
                  </span>
                  <strong>{supplierTour ? offer.name : item.name}</strong>
                  {kept.length > 0 && <span className="sg-kept">{kept.join(' · ')}</span>}
                  <span className="sg-changes">{changes.join(' · ')}</span>
                  <span className="sg-cta">
                    <span>{supplierTour ? `${originalPrice(offer)} · ≈ ${formatINR(offer.price_inr)}` : price(offer.price_inr, offer.fee_basis)}</span>
                    <b className="sg-btn">Details →</b>
                  </span>
                </span>
              </button>
              <button className="sg-adjust" onClick={() => apply(filters)}>Search with these changes →</button>
            </article>
          );
        })}
      </div>
    </div>
  );
}

function Details({ item, destination, date, range }) {
  const { pkg } = useJourney();
  return (
    <>
      <p className="sg-meta">{destination} · {date ? formatDate(date) : 'Catalogue prices'}</p>
      <h2 id="sg-title">{item.name}</h2>
      {item.site ? <HeritageCover item={item} detail /> : item.image && (
        <>
          <div className="sg-gallery"><Photo item={item} src={item.image} /></div>
          {item.image_credit && <p className="sg-photo-credit">{item.image_credit}</p>}
        </>
      )}
      {item.site && <p className="sg-provenance">
        {item.site.countries.join(' · ')} · Inscribed {item.site.year} ·{' '}
        <a target="_blank" rel="noreferrer" href={`https://whc.unesco.org/en/list/${item.site.id}/`}>UNESCO site record ↗</a>
      </p>}
      <p>{plural(item.supplier_count, 'supplier')} compared. Choose the ticket you want and we show its best seller first.</p>
      {item.variants.map((variant, index) => {
        const guide = { group_guide: 'Group guide', private_guide: 'Private guide', audio_guide: 'Audio guide' }[variant.guide_mode];
        const facts = [
          formatDuration(variant.duration_minutes),
          humanize(variant.time_slot),
          variant.access_tier?.startsWith('level_') && humanize(variant.access_tier).replace(/(\d) (\d)/g, '$1 / $2'),
          humanize(variant.group_mode),
          ...(variant.shows || []).map(humanize),
          ...(variant.combos || []).map(humanize),
          variant.guided == null ? 'Guide unlisted' : variant.guided ? (guide || 'Guided') : 'Self-guided',
          variant.transfer == null ? 'Transfer unlisted' : variant.transfer ? 'Transfers included' : 'No transfers',
          variant.meal == null ? 'Meal unlisted' : variant.meal ? variant.meals?.map(humanize).join(', ') || 'Meal included' : 'No meal',
          ...(variant.equipment || []).map(humanize),
          ...(variant.included_attractions || []).filter(name => name !== item.name),
        ].filter(Boolean);
        const pick = variant.best;
        const best = variant.offers.filter(offer => offer.id === pick?.offer_id);
        const others = variant.offers.filter(offer => offer.id !== pick?.offer_id);
        const row = offer => {
          const preview = previewStayHref({ destination, group_id: item.id, offer_id: offer.id, date });
          const isBest = offer.id === pick?.offer_id;
          return (
            <article key={offer.id} data-best={isBest || undefined}>
              <div>
                {isBest && pick.suppliers > 1 && <SupplierTag best suppliers={pick.suppliers} saving={pick.saving_inr} />}
                <strong>{offer.supplier}</strong>
                <p>{offer.name}</p>
                {offer.languages?.length > 0 && <p>Guide · {offer.languages.map(humanize).join(', ')}</p>}
                <p>{offer.free_cancellation && '✓ '}{offer.cancellation || 'Cancellation terms unlisted'}</p>
              </div>
              <div>
                <b>{price(offer.price_inr, offer.fee_basis)}</b>
                {Number.isFinite(offer.available_spots) && <p>{plural(offer.available_spots, 'spot')} left</p>}
                <TourActions tour={{
                  source: 'catalogue', destination, offer_id: offer.id, group_id: item.id,
                  name: offer.name || item.name, supplier: offer.supplier, date: date || null,
                  date_range: range, price_inr: offer.price_inr, fee_basis: offer.fee_basis,
                  available_spots: offer.available_spots,
                }} />
                {!item.site && !pkg && <a href={preview}>Pair with a hotel stay →</a>}
              </div>
            </article>
          );
        };
        return (
          <section className="sg-option" key={index}>
            <h3><span>{String(index + 1).padStart(2, '0')}</span> {variant.access || 'Access unlisted'}</h3>
            <p>{facts.join(' · ')}</p>
            {best.map(row)}
            {others.length > 0 && <details className="sg-others" open={!best.length}>
              <summary>{plural(others.length, 'other offer')} from {formatINR(Math.min(...others.map(offer => offer.price_inr)))}</summary>
              {others.map(row)}
            </details>}
          </section>
        );
      })}
      <p>{item.site ? 'These sample tours exclude admission. Prices and availability are simulated. Trip planning is available in the six city catalogues.' :
        'Sample inventory. The planner checks dates, availability and trip cost before you apply a change.'}</p>
    </>
  );
}

function Explanation({ state, checkFacts }) {
  const { facets, destination, checking, check } = state;
  const { freshness } = facets;
  if (facets.snapshot_dates) return <>
    <p className="sg-meta">{destination} · Anonymized supplier data</p>
    <h2 id="sg-title">How PRISM groups tours</h2>
    <p>{facets.recordings.toLocaleString('en-US')} records across four dates represent {facets.listings.toLocaleString('en-US')} listings. Repeated dates share one listing. Each price stays with its original date and currency.</p>
    <h3>Compare related tours</h3>
    <p>PRISM groups titles by known landmarks and activities, keeping combinations separate. Other titles match on normalized wording. Within a group you can choose each supplier’s exact product. Coordinates are approximate and do not establish a match.</p>
    <h3>Read the terms</h3>
    <p>Filters apply to the same listing. Refundable does not guarantee free cancellation. A missing tour on a date means it was not in that snapshot. These offers have no live availability or booking connection.</p>
    <h3>Compare starting prices</h3>
    <p>Indicative conversions use ₹84.50 per US dollar and ₹91.40 per euro. The supplier did not specify a per-person or group basis.</p>
  </>;
  return (
    <>
      <p className="sg-meta">{destination} · Sample catalogue</p>
      <h2 id="sg-title">How PRISM groups tours</h2>
      <h3>Find the same place</h3>
      <p>PRISM compares attraction names and locations across suppliers. In {destination}, {facets.listings} listings map to {facets.attractions} attractions.</p>
      <p><a href={journeyHref('operator')}>See the supplier matching console →</a></p>
      <h3>Keep different tickets separate</h3>
      <p>Admission, transfers, guide service and duration can change what you get. Each option lists supplier prices and cancellation policies together.</p>
      {destination === HERITAGE ? <p>Names, locations and inscription years come from the{' '}
        <a href="https://www.kaggle.com/datasets/darkmatternet/unesco-world-heritage-sites-dataset-19782026" target="_blank" rel="noreferrer">Kaggle World Heritage dataset ↗</a>.
        Each site has three fictional supplier listings. A cross-border site counts once even when it appears under several countries. We feature the Taj Mahal, Great Barrier Reef and Machu Picchu first.</p> :
      <p>{destination === 'Dubai' && 'Dubai features Burj Khalifa and Desert Safari first. '}PRISM orders the remaining attractions by quality rating and uses relevance when you search.</p>}
      <h3>Filter before opening a listing</h3>
      <p>PRISM stores facts from supplier records locally. One offer must meet every selected filter. Missing information never counts as a match.</p>
      {freshness && <p className="sg-refresh">Last catalogue check across all destinations · {freshness.scanned} records checked · {freshness.unchanged} unchanged · {freshness.extracted} extracted · {freshness.removed} removed</p>}
      <div className="sg-recheck">
        <button className="btn btn--small" disabled={checking} onClick={checkFacts}>Recheck stored records</button>
        <span role="status">{check}</span>
      </div>
      <h3>Check the visit date</h3>
      <p>Without a date, prices are indicative. Select a date to see matching stored quotes for that day. Browsing makes no calls to suppliers.</p>
    </>
  );
}

function Dialog({ children, close }) {
  const ref = useRef(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog ref={ref} className="sg-dialog" aria-labelledby="sg-title" onCancel={close}
      onClick={event => { if (event.target === ref.current) close(); }}>
      <div>
        <button className="sg-close" aria-label="Close" onClick={close}>×</button>
        {children}
      </div>
    </dialog>
  );
}

export default function Sightseeing() {
  const { pkg, stay, tours } = useJourney();
  const [store] = useState(createSightseeingStore);
  const state = useStore(store);
  const { destination, destinations, filters, facets, result, loading, error, offset } = state;
  const [raw, setRaw] = useState(false);
  const [manualChanges, setManualChanges] = useState(0);
  const [detail, setDetail] = useState(null);
  const results = useRef(null);
  const snapshot = facets?.snapshot_dates;
  const heritage = destination === HERITAGE;

  useEffect(() => {
    store.start();
    return store.cancel;
  }, [store]);

  function page(next) {
    store.update(filters, next, 0, true);
    results.current.focus({ preventScroll: true });
    results.current.scrollIntoView({ block: 'start' });
  }

  return (
    <div className={heritage ? 'sg sg-heritage' : 'sg'}>
      <nav className="sg-crumbs" aria-label="Breadcrumb">
        {pkg || stay || tours.length ? <a href={journeyHref('legacy', { focus: filters.date })}>← {pkg?.country || 'My holiday'}{tours.length ? ` · ${plural(tours.length, 'tour')}` : ''}</a> : <a href="/">Home</a>}
        <a href="/?view=sightseeing">Sightseeing</a>
        {destination && <span aria-current="page">{destination}</span>}
        {destination === 'Dubai' && facets && state.hasDubaiSnapshots &&
          <a href={snapshot ? '/?view=sightseeing&destination=Dubai&catalogue=1' : '/?view=sightseeing&destination=Dubai'}>
            {snapshot ? 'Browse planner dates' : 'Browse supplier snapshots'}
          </a>}
      </nav>
      <section className="sg-heading">
        <div>
          <p className="sg-kicker">Sightseeing · {snapshot ? 'Supplier snapshots' : 'Sample catalogue'}</p>
          <h1>Explore {destination && <label>
            {destination} <svg viewBox="0 0 20 14" aria-hidden="true"><path d="M2 3l8 8 8-8" fill="none" stroke="currentColor" strokeWidth="2.5" /></svg>
            <select aria-label="Destination" value={destination}
              onChange={event => { store.selectDestination(event.target.value); setManualChanges(n => n + 1); setRaw(false); }}>
              {destinations.map(city => <option key={city}>{city}</option>)}
            </select>
          </label>}</h1>
          {snapshot ? <p>{facets.recordings.toLocaleString('en-US')} records · Two suppliers · Four dates</p> : heritage ? <p>Real sites from Kaggle · Simulated tours, prices and availability.</p> :
            <p>Compare tickets and see what’s included.{' '}
              {state.heritageCount > 0 && <a className="sg-world" href="/?view=heritage">
                Browse {state.heritageCount.toLocaleString('en-US')} World Heritage sites →
              </a>}
            </p>}
        </div>
        {facets && <Grouping facets={facets} onClick={() => setDetail('about')} />}
      </section>
      <div className="sg-panel">
        <Clara key={manualChanges} initial={!manualChanges} state={state} store={store} />
        {facets && <Filters state={state} store={store} />}
        {snapshot && result?.snapshots && <SnapshotDates result={result} selected={filters.date}
          choose={date => store.filter('date', date)} />}
      </div>
      {state.calendar.open && !error && <AvailabilityWeek state={state} store={store} />}
      <section tabIndex={-1} ref={results} className="sg-results" aria-label="Sightseeing results" aria-busy={loading}>
        {error ? <p role="alert">{error} <button className="btn" onClick={store.retry}>Retry</button></p>
          : loading ? <p role="status">Finding attractions…</p>
          : result?.alternatives?.length ? <ClosestMatches
            options={result.alternatives} open={setDetail} explainRefunds={snapshot && filters.free_cancellation}
            apply={criteria => {
              setManualChanges(n => n + 1);
              setRaw(false);
              store.update(criteria);
            }} />
          : result && <>
            <div className="sg-toolbar">
              <div>
                <h2 aria-live="polite">{plural(result.total, snapshot ? 'tour group' : 'attraction')} · {plural(result.matching_offers, 'listing')}</h2>
                <p>{snapshot ? (filters.date ? `Selected date · ${formatDate(filters.date)}` : 'Lowest recorded prices · Estimated INR · No live booking') :
                  filters.date ? `Stored availability for ${formatDate(filters.date)}` : result.date_range?.start ? 'Select a date for availability' : 'Dates unlisted'}
                  {raw && result.total > PAGE_SIZE && ` · Listings for ${snapshot ? 'groups' : 'attractions'} ${offset + 1}–${offset + result.items.length}`}
                </p>
              </div>
              <div className="sg-switch">
                <button aria-pressed={!raw} onClick={() => setRaw(false)}>Grouped</button>
                <button aria-pressed={raw} onClick={() => setRaw(true)}>Supplier listings</button>
              </div>
            </div>
            {result.total === 0 ? (
              <div className="sg-empty">
                <h3>{snapshot && filters.date ? 'No matching listing recorded for this date.' : filters.date ? 'No confirmed match on this date.' : 'No listing matches every filter.'}</h3>
                {filters.date && <button className="btn" onClick={() => store.filter('date', '')}>Keep filters, clear date</button>}
                <button className="btn" onClick={() => store.update({})}>Show all attractions</button>
              </div>
            ) : raw ? <SupplierList items={result.items} open={setDetail} /> : (
              <div className="sg-grid">
                {result.items.map((item, index) => {
                  const Tour = item.listings ? SupplierCard : Card;
                  return <Tour key={item.id} item={item} index={index} onClick={() => setDetail(item)} />;
                })}
              </div>
            )}
            {result.total > PAGE_SIZE && <div className="sg-pagination">
              <button className="btn" disabled={!offset} onClick={() => page(offset - PAGE_SIZE)}>← Previous</button>
              <span>{snapshot ? 'Groups' : 'Attractions'} {offset + 1}–{offset + result.items.length} of {result.total}</span>
              <button className="btn" disabled={offset + PAGE_SIZE >= result.total} onClick={() => page(offset + PAGE_SIZE)}>Next →</button>
            </div>}
          </>}
      </section>
      {detail && <Dialog close={() => setDetail(null)}>
        {detail === 'about' ? <Explanation state={state} checkFacts={store.checkFacts} /> :
          detail.listings ? <SupplierDetails item={detail} destination={destination} dates={snapshot} date={detail.suggestedDate || filters.date} /> :
          <Details item={detail} range={result?.date_range} destination={destination} date={detail.suggestedDate || filters.date} />}
      </Dialog>}
    </div>
  );
}
