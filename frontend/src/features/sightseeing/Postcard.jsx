// Original travel-print illustrations. Decorative motifs only, never supplier photography.
function Skyline({ seed }) {
  return Array.from({ length: 34 }, (_, i) => {
    const height = 12 + (i * 31 + seed * 7) % 48;
    const width = 8 + (i * 7) % 16;
    return (
      <g key={i} transform={`translate(${i * 16 - 8} ${155 - height})`}>
        <path d={`M0 0l${width} -5v${height + 5}H0Z`} />
        <path d={`M2 2v${height}m4 0v-${height}`} stroke="var(--color-canvas)" strokeOpacity=".22" strokeWidth="1.5" />
      </g>
    );
  });
}

function Landmark({ frame }) {
  return frame ? (
    <path d="M196 152V34H326V152H304V55H218V152Z" />
  ) : (
    <g>
      <path d="M229 152V130H236V107H242V84H247V56H251V40H254L256 5L258 51H261V73H266V96H272V118H278V141H286V152Z" />
      <path d="M255 42V152H232V132H239V109H245V86H250V58Z" fill="var(--color-canvas)" opacity=".38" />
      <path d="M260 74V152M265 99V152M270 122V152M244 118V152M249 95V152" stroke="var(--color-canvas)" opacity=".46" strokeWidth="1.8" />
    </g>
  );
}

function EiffelTower() {
  return (
    <g>
      <path fillRule="evenodd" d="M259 9H261V22H265Q266 98 313 151H290C283 113 237 113 230 151H207Q254 98 255 22H259Z
        M260 59Q257 85 244 109H276Q263 85 260 59Z" />
      <path d="M253 22H267V27H253ZM241 79H279V84H241ZM226 108H294V115H226Z" />
      <path d="M241 82H279M226 112H294" stroke="var(--color-canvas)" opacity=".44" strokeWidth="1.6" />
    </g>
  );
}

function ObservationWheel() {
  return (
    <g transform="translate(260 77)">
      <circle r="57" fill="none" stroke="var(--color-ink)" strokeWidth="4" />
      {Array.from({ length: 16 }, (_, i) => (
        <g key={i} transform={`rotate(${i * 22.5})`}>
          <path d="M0 0V-57" stroke="var(--color-ink)" strokeWidth="1.5" />
          <circle cy="-59" r="5" />
        </g>
      ))}
      <path d="M-33 74L-3 0H3L33 74H22L0 12L-22 74Z" />
      <circle r="9" />
      <circle r="4" fill="var(--color-accent)" />
    </g>
  );
}

function Sailboat() {
  return (
    <g transform="translate(240 147)">
      <path d="M-94 0H98L60 15H-66ZM-9 -5L-7 -116L63 -5Z" />
      <path d="M-17 -104Q-78 -68 -88 -9L-17 -4Q-32 -46 -17 -104" fill="var(--color-canvas)" />
      <path d="M-3 -96L48 -10H6Z" fill="var(--color-canvas)" opacity=".26" />
      <path d="M-13 -121L-38 -112L-13 -109Z" fill="var(--color-accent)" />
    </g>
  );
}

function Desert({ safari }) {
  return (
    <>
      <path fill="var(--color-accent)" opacity=".36" d="M0 124Q95 42 255 114T520 74V200H0Z" />
      <path fill="var(--color-accent)" d="M0 146C155 170 345 32 520 119V200H0Z" />
      <path fill="var(--color-ink)" opacity=".27" d="M520 119Q425 71 321 92Q433 91 290 180H520Z" />
      <path d="M0 100C201 60 275 228 520 126V200H0Z" />
      <path d="M0 100Q78 84 150 111Q102 102 22 200H0Z" fill="var(--color-canvas)" opacity=".14" />
      {safari && <g transform="translate(305 91) rotate(-12)">
        <path d="M-48 -7V-22H-41L-37 -39H10L25 -23L43 -19L47 -7L39 -4H-42Z" />
        <path fill="var(--color-canvas)" d="M-33 -35H-17V-23H-35ZM-13 -35H0V-23H-13ZM4 -35H9L20 -23H4Z" />
        {[-27, 27].map(x => <g key={x}><circle cx={x} cy="-6" r="10" /><circle cx={x} cy="-6" r="4" fill="var(--ink-muted)" /></g>)}
        <path d="M-58 -9l-38 -6 29 8-45 -1 50 7" fill="var(--color-canvas)" opacity=".7" />
      </g>}
    </>
  );
}

function Hills({ seed }) {
  return (
    <g>
      <path opacity=".26" d="M0 155L135 61L182 87L252 35L397 138L458 81L520 130V200H0Z" />
      <path opacity=".55" d="M0 147L81 80L225 149L331 68L427 119L520 87V200H0Z" />
      <path d="M0 88Q102 92 254 160Q395 83 520 114V200H0Z" />
      {Array.from({ length: 23 }, (_, i) => {
        const x = i * 24;
        const y = 102 + 40 * Math.sin(i / 7);
        return <path key={i} transform={`translate(${x} ${y}) scale(${0.4 + (seed + 7 * i) % 10 / 10})`}
          d="M0 -45L-12 -19H-7L-17 -4H-9L-18 9H-2V29H2V9H18L9 -4H17L7 -19H12Z" />;
      })}
    </g>
  );
}

export default function Postcard({ item, cityCard = false }) {
  const { name, category } = item;
  const seed = [...name].reduce((sum, letter) => sum + letter.charCodeAt(0), 0);
  const desert = /desert|bedouin/i.test(name);
  const tower = /burj khalifa|dubai frame/i.test(name) || (cityCard && name === 'Dubai');
  const paris = cityCard && name === 'Paris';
  const orlando = cityCard && name === 'Orlando';
  const landmark = tower || paris || orlando;
  const sailing = /cruise|yacht|sail|abra |dhow|caldera|lagoon|lake ride|boat/i.test(name);
  const nature = cityCard
    ? ['Bali', 'Jaipur', 'Singapore'].includes(name)
    : !desert && !sailing && !tower && /adventure|nature|garden|mountain|forest|wellness|temple|day_trip/i.test(category + name);
  const night = sailing || /evening|night/i.test(name);
  const sun = tower ? 308 : paris ? 196 : desert ? 166 : 82 + seed % 340;
  return (
    <svg viewBox="0 0 520 194" preserveAspectRatio="none" className={`sg-art${night ? ' sg-art--night' : ''}${desert ? ' sg-art--sand' : ''}`} aria-hidden="true">
      <circle cx={sun} cy={night ? 75 : 91} r={night ? 48 : 68} fill={desert ? 'var(--color-canvas)' : 'var(--color-accent)'} />
      {[0, 1, 2, 3, 4, 5].map(i => <rect key={i} x={(seed + i * 157) % 520 - 48} y={25 + i * 17}
        width={45 + (i * seed) % 95} height={i % 2 ? 2 : 4} fill="var(--color-canvas)" opacity=".4" />)}
      {desert ? <Desert safari={/safari/i.test(name)} /> : nature ? <Hills seed={seed} /> : (
        <>
          <g opacity={landmark ? .46 : .68}><Skyline seed={seed} /></g>
          {tower && <Landmark frame={/frame/i.test(name)} />}
          {paris && <EiffelTower />}
          {orlando && <ObservationWheel />}
          <path d="M0 150H520V194H0Z" />
          <path d="M0 157H520" stroke="var(--color-canvas)" strokeOpacity=".45" />
          {Array.from({ length: 40 }, (_, i) => <rect key={i} x={(seed + i * 49) % 520} y={161 + i * 17 % 33}
            width={14 + i * 7 % 38} height="1.6" fill={i % 4 ? 'var(--color-canvas)' : 'var(--color-accent)'} opacity=".48" />)}
          {sailing && <Sailboat />}
          {!landmark && !sailing && <path d="M110 150H410L387 136H325V94L260 52L195 94V136H133Z
            M209 136V97H222V136ZM238 136V97H251V136ZM267 136V97H280V136ZM296 136V97H309V136Z" fillRule="evenodd" />}
        </>
      )}
      <path d="M0 0q9 -3 15 5q4 -9 14 -10M36 15q6 -3 11 3q3 -6 9 -7M-26 16q5 -2 10 3q4 -6 10 -6"
        transform={`translate(${sun > 260 ? 97 : 393} 34)`} stroke={night ? 'var(--color-canvas)' : 'var(--color-ink)'} strokeWidth="2" fill="none" />
    </svg>
  );
}
