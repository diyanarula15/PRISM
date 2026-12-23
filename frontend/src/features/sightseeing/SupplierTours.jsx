import { useEffect, useState } from 'react';
import { formatDate, formatINR, humanize, plural } from '../format.js';
import { getSightseeingListing } from '../../services/prismApi.js';
import { tilt } from '../tilt.js';
import TourActions from './TourActions.jsx';
import Postcard from './Postcard.jsx';

const supplierName = name => name.replace('Supplier', 'Supplier ');
export const originalPrice = offer => `${offer.currency} ${offer.source_price}`;

export function Photo({ item, src }) {
  const [broken, setBroken] = useState('');
  return src && broken !== src
    ? <img className="sg-art sg-photo" loading="lazy" referrerPolicy="no-referrer" alt="" src={src} onError={() => setBroken(src)} />
    : <Postcard item={item} />;
}

export function SnapshotDates({ result, selected, choose }) {
  return (
    <section className="sg-observations" aria-label="Recorded dates">
      <button aria-pressed={!selected} onClick={() => choose('')}>All dates</button>
      {result.snapshots.map(day => (
        <button key={day.date} aria-pressed={selected === day.date} onClick={() => choose(day.date)}>
          {formatDate(day.date)} <span>{day.listings ? plural(day.listings, 'listing') : '0 matches'}</span>
        </button>
      ))}
    </section>
  );
}

export function SupplierCard({ item, onClick, index }) {
  const suppliers = [...new Set(item.listings.map(offer => offer.supplier))].sort();
  return (
    <button className="sg-card tilt" style={{ '--i': index }} {...tilt} onClick={onClick}>
      <Photo item={item} src={item.image} />
      <span className="sg-copy">
        <span className="sg-meta">{humanize(item.category)} · {plural(item.offer_count, 'listing')}</span>
        <strong>{item.name}</strong>
        <span className="sg-perks">
          {suppliers.map(name => {
            const cheapest = item.listings.find(o => o.supplier === name);
            return <span key={name}><span>{supplierName(name)}</span><span>From {originalPrice(cheapest)}</span></span>;
          })}
        </span>
        <span className="sg-cta">
          <span className="sg-from"><small>From ≈</small> <b>{formatINR(item.min_price_inr)}</b></span>
          <b className="sg-btn">{item.offer_count > 1 ? 'Compare' : 'Details'} →</b>
        </span>
      </span>
    </button>
  );
}

function More({ label, lines }) {
  if (!lines?.length) return null;
  return <details><summary>{label}</summary><ul>{lines.map((line, i) => <li key={i}>{line}</li>)}</ul></details>;
}

function Record({ item, offer, dates }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [photo, setPhoto] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    getSightseeingListing(offer.id, { signal }).then(record => {
      if (!signal.aborted) setData(record);
    }).catch(() => { if (!signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [offer.id, attempt]);

  const terms = [
    offer.duration_text, humanize(offer.access_tier), humanize(offer.group_mode),
    offer.refundable == null ? null : offer.refundable ? 'Refundable (fees may apply)' : 'Non-refundable',
    offer.guided == null ? null : offer.guided ? 'Guided' : 'Guide excluded',
    offer.transfer == null ? null : offer.transfer ? 'Pickup included' : 'Pickup excluded',
    offer.meal == null ? null : offer.meal ? (data?.meals?.length ? data.meals.map(humanize).join(', ') : 'Meal included') : 'Meal excluded',
    ...offer.languages.map(humanize),
  ].filter(Boolean);
  return (
    <>
      <strong className="sg-tour-title">{offer.name}</strong>
      <p className="sg-tour-price">{originalPrice(offer)} · ≈ {formatINR(offer.price_inr)} · {formatDate(offer.observed)}</p>
      <p>{terms.join(' · ')}</p>
      {failed ? <p role="alert">Details failed to load. <button onClick={() => { setFailed(false); setAttempt(attempt + 1); }}>Retry</button></p>
        : !data ? <p role="status">Loading details…</p> : <>
          <div className="sg-gallery">
            <Photo item={item} src={data.images[photo]} />
            {data.images.length > 1 && <button aria-label="Next photo" onClick={() => setPhoto((photo + 1) % data.images.length)}>
              {photo + 1} / {data.images.length} →
            </button>}
          </div>
          <dl>{dates.map(day => {
            const quote = data.prices.find(p => p.date === day);
            return <div key={day} className={offer.observed === day ? 'is-recorded' : ''}>
              <dt>{formatDate(day)}</dt><dd>{quote ? `${quote.currency} ${quote.amount}` : 'Not listed'}</dd>
            </div>;
          })}</dl>
          <p>{data.summary}</p>
          <More label="What’s included" lines={data.inclusions} />
          <More label="What’s excluded" lines={data.exclusions} />
          <More label="Highlights" lines={data.highlights} />
          <More label="Categories" lines={data.types} />
          {data.description && data.description !== data.summary && <details><summary>Full description</summary><p>{data.description}</p></details>}
        </>}
    </>
  );
}

export function SupplierDetails({ item, destination, dates, date }) {
  const suppliers = [...new Set(item.listings.map(o => o.supplier))].sort();
  const [selection, setSelection] = useState({});
  const [paired, setPaired] = useState(Boolean(item.comparison && !item.selectedId));
  const comparison = item.comparison;
  const preferred = paired ? comparison.offers : [];
  return <>
    <p className="sg-meta">Supplier snapshots · {date ? formatDate(date) : paired ? formatDate(comparison.date) : 'Lowest recorded prices'}</p>
    <h2 id="sg-title">{item.name}</h2>
    <p>{plural(item.offer_count, 'listing')} · {paired
      ? `Matching titles${comparison.same_duration ? ' and durations' : ''} on the same date. Check inclusions before choosing.`
      : 'Related tours can differ in admission, duration and extras.'} INR estimates use sample rates. Confirm pricing units and availability with the supplier.</p>
    {comparison && <button className="sg-pair" onClick={() => { setSelection({}); setPaired(!paired); }}>
      {paired ? 'Show lowest prices instead' : 'Compare matching titles'}
    </button>}
    <div className="sg-tour-columns">
      {suppliers.map(supplier => {
        const match = preferred.find(o => o.supplier === supplier);
        const choices = item.listings.filter(o => o.supplier === supplier).map(o => match?.id === o.id ? match : o);
        const offer = choices.find(o => o.id === (selection[supplier] || match?.id || item.selectedId)) || choices[0];
        return <section key={supplier}>
          <h3>{supplierName(supplier)} · {choices.length}</h3>
          <select aria-label={`Tour from ${supplierName(supplier)}`} value={offer.id} disabled={choices.length === 1}
            onChange={e => {
              setSelection({ ...Object.fromEntries(preferred.map(o => [o.supplier, o.id])), ...selection, [supplier]: e.target.value });
              setPaired(false);
            }}>
            {choices.map(o => <option key={o.id} value={o.id}>{originalPrice(o)} · {o.name}</option>)}
          </select>
          <TourActions key={offer.id + offer.observed} tour={{
            source: 'snapshot', destination, offer_id: offer.id, group_id: item.id,
            name: offer.name, supplier: offer.supplier, date: offer.observed, price_inr: offer.price_inr,
          }} />
          <Record key={offer.id} item={item} offer={offer} dates={dates} />
        </section>;
      })}
    </div>
  </>;
}
