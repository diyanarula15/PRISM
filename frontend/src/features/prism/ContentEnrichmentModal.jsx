import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useStore } from '../../state/store.js';
import { humanize, plural } from '../format.js';
import { clock, duration, MISSING } from './prismFormat.js';
import { closePrismContent, openPrismContent, prismStore } from './prismState.js';
import '../AttractionDetails.css';

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

function useModalFocus(dialog, close, opener, fallback) {
  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const node = dialog.current;

    function onKeyDown(event) {
      if (event.key === 'Escape') {
        event.preventDefault();
        close();
      }
      if (event.key !== 'Tab' || !node) return;
      const controls = [...node.querySelectorAll('button:not(:disabled), a[href], summary, [tabindex="0"]')]
        .filter((el) => !el.closest('[hidden]') && (!el.closest('details:not([open])') || el.matches('summary')));
      const first = controls[0];
      const last = controls.at(-1);
      const active = document.activeElement;
      if (!controls.includes(active) || (event.shiftKey ? active === first : active === last)) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
      }
    }

    function onFocus(event) {
      if (node && !node.contains(event.target)) node.focus({ preventScroll: true });
    }

    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('focusin', onFocus);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('focusin', onFocus);
      document.body.style.overflow = previousOverflow;
      (opener?.isConnected ? opener : fallback?.current)?.focus?.({ preventScroll: true });
    };
  }, [dialog, close, opener, fallback]);
}

function HotelContentView({ data }) {
  const [failedMediaIds, setFailedMediaIds] = useState({});
  const gallery = data.media_gallery;
  const propAms = data.property_amenities;
  const rooms = data.room_specific_content ?? [];
  const aliases = data.aliases ?? [];

  useEffect(() => {
    setFailedMediaIds({});
  }, [data.canonical_id]);

  return (
    <div className="prism-enrich-body">
      {/* Licensed deduplicated media gallery (AC-07.02) */}
      <section className="attraction-details__section" aria-label="Property gallery">
        <div className="prism-enrich-head">
          <h3>Licensed property photos</h3>
          {gallery?.duplicates_suppressed_count > 0 && (
            <span className="prism-chip prism-chip--different">
              {plural(gallery.duplicates_suppressed_count, 'duplicate photo')} suppressed (SHA-256 + BK-tree)
            </span>
          )}
        </div>
        {gallery?.has_verified_media && gallery.images?.length > 0 ? (
          <div className="prism-media-grid">
            {gallery.images.map((img) => {
              const imgFailed = Boolean(failedMediaIds[img.media_id]);
              return (
                <figure key={img.media_id} className="prism-media-card">
                  {img.serve_url && !imgFailed ? (
                    <img
                      src={img.serve_url}
                      alt={`${data.canonical_name} — ${humanize(img.media_type)}`}
                      loading="lazy"
                      className="prism-media-card__img"
                      onError={() => setFailedMediaIds((prev) => ({ ...prev, [img.media_id]: true }))}
                    />
                  ) : img.is_external_reference && !imgFailed ? (
                    <div className="prism-media-placeholder" role="img" aria-label={`Licensed reference for ${data.canonical_name}`}>
                      <span>Licensed external asset reference (not proxied)</span>
                    </div>
                  ) : (
                    <div className="prism-media-placeholder" role="status">
                      <p className="prism-offer-title">Sample property placeholder</p>
                      <p className="attraction-details__meta">
                        Photo asset unavailable; displaying neutral placeholder.
                      </p>
                    </div>
                  )}
                  <figcaption className="attraction-details__meta">
                    <span>{humanize(img.verification_status)} · {img.license_info}</span>
                    {img.attribution && <> · {img.attribution}</>}
                  </figcaption>
                </figure>
              );
            })}
          </div>
        ) : (
          <div className="prism-media-placeholder" role="status">
            <p className="prism-offer-title">Sample property placeholder</p>
            <p className="attraction-details__meta">
              {gallery?.placeholder?.reason || 'No licensed supplier photos available for this property.'}
            </p>
          </div>
        )}
      </section>

      {/* Fact-grounded canonical summary */}
      <section className="attraction-details__section">
        <div className="prism-enrich-head">
          <h3>Canonical property profile</h3>
          <span className="prism-chip prism-chip--match">Fact-grounded · rev #{data.catalogue_revision}</span>
        </div>
        <p className="attraction-details__note">{data.description || data.grounded_summary?.text}</p>
        <dl className="rows">
          <dt>Canonical name</dt><dd>{data.canonical_name}</dd>
          <dt>Address</dt><dd>{data.address || MISSING}</dd>
          <dt>Category</dt><dd>{data.star_category ? `${data.star_category}★ ` : ''}{humanize(data.property_type || 'hotel')}</dd>
          <dt>Check-in / Check-out</dt><dd>{data.check_in_time || MISSING} / {data.check_out_time || MISSING}</dd>
          <dt>Corroborating suppliers</dt><dd>{data.corroborating_suppliers?.join(', ') || MISSING}</dd>
        </dl>
      </section>

      {/* Strictly property-level amenities with conflict preservation (AC-07.01, AC-07.03) */}
      <section className="attraction-details__section" aria-label="Property-level amenities">
        <h3>Property-level facilities (shared)</h3>
        <p className="attraction-details__meta">{propAms?.room_guarantee_disclaimer}</p>

        {propAms?.verified_available?.length > 0 && (
          <div className="prism-enrich-sub">
            <p className="eyebrow">Verified available</p>
            <div className="prism-chip-row">
              {propAms.verified_available.map((am) => (
                <span
                  key={am.amenity_code}
                  className="prism-chip prism-chip--match"
                  title={`Source: ${am.authoritative_source || 'supplier_feed'} (confidence ${Math.round((am.confidence ?? 0) * 100)}%)`}
                >
                  {am.label}{am.operator_verified ? ' (verified)' : ''}
                </span>
              ))}
            </div>
          </div>
        )}

        {propAms?.conflicting?.length > 0 && (
          <div className="prism-conflict-box" role="region" aria-label="Unresolved conflicting amenities">
            <p className="prism-offer-title">Unresolved conflicting supplier claims (kept unresolved until verified)</p>
            <ul className="results__reasons">
              {propAms.conflicting.map((am) => (
                <li key={am.amenity_code}>
                  <strong>{am.label}:</strong>{' '}
                  {(am.claims ?? []).map((c) => `${c.source} says ${c.claimed_status}`).join(' vs ')}
                </li>
              ))}
            </ul>
          </div>
        )}

        {propAms?.verified_unavailable?.length > 0 && (
          <div className="prism-enrich-sub">
            <p className="eyebrow">Verified unavailable</p>
            <div className="prism-chip-row">
              {propAms.verified_unavailable.map((am) => (
                <span key={am.amenity_code} className="prism-chip prism-chip--different">
                  Not offered: {am.label}
                </span>
              ))}
            </div>
          </div>
        )}

        {!propAms?.verified_available?.length && !propAms?.conflicting?.length && !propAms?.verified_unavailable?.length && (
          <p className="attraction-details__meta">No property-level amenity attributes have been verified for this property yet.</p>
        )}
      </section>

      {/* Strictly room-specific attributes & inclusions (AC-07.03) */}
      <section className="attraction-details__section" aria-label="Room-specific attributes">
        <h3>Room-specific categories &amp; inclusions (separate from property facilities)</h3>
        {rooms.length > 0 ? (
          <ul className="prism-directory">
            {rooms.map((rg) => (
              <li key={rg.room_group_id}>
                <strong>{rg.canonical_room_name}</strong>
                <p className="attraction-details__meta">
                  {[
                    rg.normalized_bed ? `Bed: ${humanize(rg.normalized_bed)}` : null,
                    rg.occupancy ? `Up to ${plural(rg.occupancy, 'adult')}` : null,
                    rg.size_sqm ? `${rg.size_sqm} m²` : null,
                    rg.view_type ? `${humanize(rg.view_type)} view` : null,
                  ].filter(Boolean).join(' · ') || 'Standard room specification'}
                </p>
                {rg.room_amenities?.length > 0 ? (
                  <p className="attraction-details__note">Room features: {rg.room_amenities.join(', ')}</p>
                ) : (
                  <p className="attraction-details__meta">Room-specific amenities: Not provided separately</p>
                )}
                {rg.rate_plan_meal_options?.length > 0 && (
                  <p className="attraction-details__note">Rate-plan meals seen: {rg.rate_plan_meal_options.join(', ')}</p>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p className="attraction-details__meta">No room categories mapped yet.</p>
        )}
      </section>

      {/* Retained alternative names for searchability (FR-07.01) */}
      {aliases.length > 0 && (
        <details className="prism-details">
          <summary>Alternative supplier spellings &amp; provenance ({aliases.length})</summary>
          <ul className="results__reasons">
            {aliases.map((al) => (
              <li key={`${al.normalized_alternate_name}-${al.source}`}>
                {al.alternate_name} · via {al.source} ({Math.round((al.confidence ?? 0) * 100)}% confidence)
              </li>
            ))}
          </ul>
          <p className="attraction-details__meta">
            Canonical display content preserves all raw supplier records untouched.
          </p>
        </details>
      )}
    </div>
  );
}

function ExperienceContentView({ data }) {
  const req = data.activity_requirements;
  const variants = data.variants ?? [];
  const hours = data.operating_hours ?? [];

  return (
    <div className="prism-enrich-body">
      <section className="attraction-details__section">
        <div className="prism-enrich-head">
          <h3>Canonical experience profile</h3>
          <span className="prism-chip prism-chip--match">Fact-grounded · rev #{data.catalogue_revision}</span>
        </div>
        <p className="attraction-details__note">{data.description || data.grounded_summary?.text}</p>
        <dl className="rows">
          <dt>Category</dt><dd>{humanize(data.experience_category || 'experience')}</dd>
          <dt>Interest tags</dt><dd>{data.interest_tags?.length ? data.interest_tags.map(humanize).join(', ') : MISSING}</dd>
          <dt>Corroborating suppliers</dt><dd>{data.corroborating_suppliers?.join(', ') || MISSING}</dd>
        </dl>
      </section>

      <section className="attraction-details__section" aria-label="Physical and accessibility requirements">
        <h3>Structured activity requirements</h3>
        {req ? (
          <dl className="rows">
            <dt>Physical intensity</dt><dd>{humanize(req.physical_intensity || MISSING)}</dd>
            <dt>Estimated walking</dt><dd>{req.walking_distance_m != null ? `${req.walking_distance_m.toLocaleString('en-IN')} m` : MISSING}</dd>
            <dt>Stairs</dt><dd>{humanize(req.stair_requirement || MISSING)}</dd>
            <dt>Wheelchair accessible</dt>
            <dd>{req.wheelchair_accessible === true ? 'Confirmed accessible' : req.wheelchair_accessible === false ? 'Not wheelchair accessible' : 'Not confirmed'}</dd>
            <dt>Outdoor exposure</dt><dd>{humanize(req.outdoor_exposure || MISSING)}</dd>
            {req.rest_guidance && <><dt>Pacing note</dt><dd>{req.rest_guidance}</dd></>}
          </dl>
        ) : (
          <p className="attraction-details__meta">Structured physical and accessibility attributes are not provided for this experience.</p>
        )}
      </section>

      <section className="attraction-details__section" aria-label="Experience variants and inclusions">
        <h3>Mapped variants &amp; inclusions ({variants.length})</h3>
        {variants.length > 0 ? (
          <ul className="prism-directory">
            {variants.map((v) => (
              <li key={v.variant_id}>
                <strong>{v.variant_name}</strong>
                <p className="attraction-details__meta">
                  {[
                    v.duration_minutes ? duration(v.duration_minutes) : null,
                    v.guide_type ? `Guide: ${humanize(v.guide_type)}` : null,
                    v.transfer_included === true ? 'Transfers included' : v.transfer_included === false ? 'Transfers excluded' : null,
                  ].filter(Boolean).join(' · ')}
                </p>
                {v.inclusions?.length > 0 && (
                  <div className="prism-chip-row" style={{ marginTop: '4px' }}>
                    {v.inclusions.map((inc, idx) => (
                      <span
                        key={`${v.variant_id}-${inc.inclusion_type}-${idx}`}
                        className={`prism-chip ${inc.status === 'included' ? 'prism-chip--match' : 'prism-chip--unknown'}`}
                      >
                        {humanize(inc.inclusion_type)}: {humanize(inc.status)}
                      </span>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p className="attraction-details__meta">No mapped experience variants found.</p>
        )}
      </section>

      {hours.length > 0 && (
        <details className="prism-details">
          <summary>Operating hours ({hours.length} days)</summary>
          <dl className="rows">
            {hours.map((h) => (
              <div key={h.weekday} style={{ display: 'contents' }}>
                <dt>{WEEKDAYS[h.weekday] ?? `Day ${h.weekday}`}</dt>
                <dd>{h.is_closed ? 'Closed' : `${clock(h.open_minute)} – ${clock(h.close_minute)}`}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </div>
  );
}

export default function ContentEnrichmentModal({ opener, fallback }) {
  const modalState = useStore(prismStore, (state) => state.contentModal);
  const dialog = useRef(null);
  const heading = useRef(null);
  const titleId = useId();

  useModalFocus(dialog, closePrismContent, opener, fallback);
  useLayoutEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, [modalState.entityId]);

  if (!modalState?.open) return null;

  const title = modalState.data?.canonical_name
    || (modalState.kind === 'hotel' ? 'Property details & amenities' : 'Experience details & requirements');

  const node = (
    <div
      className="attraction-details-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) closePrismContent();
      }}
    >
      <div
        ref={dialog}
        className="attraction-details prism-drawer prism-content-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        <header className="attraction-details__header">
          <div>
            <p className="eyebrow">Content Enrichment · Verified Provenance</p>
            <h2 ref={heading} className="attraction-details__title" id={titleId} tabIndex={-1}>{title}</h2>
          </div>
          <button type="button" className="btn btn--small" onClick={closePrismContent}>Close</button>
        </header>

        <div className="attraction-details__body">
          {modalState.status === 'loading' && (
            <p role="status" className="attraction-details__note">Loading enriched content and provenance…</p>
          )}
          {modalState.status === 'error' && (
            <div>
              <p className="prism-error" role="alert">{modalState.error}</p>
              <button
                type="button"
                className="btn btn--small"
                onClick={() => openPrismContent(modalState.kind, modalState.entityId)}
              >
                Retry
              </button>
            </div>
          )}
          {modalState.status === 'ready' && modalState.data && (
            modalState.kind === 'hotel'
              ? <HotelContentView data={modalState.data} />
              : <ExperienceContentView data={modalState.data} />
          )}
        </div>

        <footer className="prism-drawer__footer">
          <span className="attraction-details__meta">
            Loaded lazily on demand · ETag cached
          </span>
          <button type="button" className="btn btn--small" onClick={closePrismContent}>Done</button>
        </footer>
      </div>
    </div>
  );

  return createPortal(node, document.body);
}
