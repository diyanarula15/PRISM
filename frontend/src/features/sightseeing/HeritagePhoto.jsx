import { useState } from 'react';
import Postcard from './Postcard.jsx';
import photos from './heritagePhotos.json';

export default function HeritagePhoto({ item, detail }) {
  const photo = photos[item.site.id];
  const commons = typeof photo === 'string';
  const filename = commons && photo.split('/').pop();
  const [size, setSize] = useState(960);
  const src = size && (commons
    ? `https://upload.wikimedia.org/wikipedia/commons/thumb/${photo}/${size}px-${filename}`
    : photo?.src);
  const source = commons ? `https://commons.wikimedia.org/wiki/File:${filename}` : photo?.source;

  return (
    <>
      <span className="sg-heritage-cover" data-original={src && !commons ? true : undefined}>
        {src ? (
          <img className="sg-art" src={src} alt={detail ? item.name : ''} loading="lazy"
            referrerPolicy="no-referrer" onError={() => setSize(commons && size === 960 ? 500 : null)} />
        ) : <Postcard item={item} />}
        {!detail && <span className="sg-inscription">Inscribed {item.site.year}</span>}
        {!detail && src && !commons && <span className="sg-image-credit">{photo.credit}</span>}
      </span>
      {detail && src && (
        <a className="sg-photo-credit" href={source}
          target="_blank" rel="noreferrer">{commons ? 'Photo credits' : photo.credit} ↗</a>
      )}
    </>
  );
}
