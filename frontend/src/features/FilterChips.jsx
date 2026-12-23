// The clickable filters above a list. Nothing is hidden: rows that match every chosen filter move to the top.
import './FilterChips.css';

/** `options` = [[key, label]]. `setValue` is a state setter for the chosen keys. */
export default function FilterChips({ options, value, setValue }) {
  if (!options.length) return null;
  return (
    <div className="filter-chips" role="group" aria-label="Show first">
      {options.map(([key, label]) => {
        const on = value.includes(key);
        return (
          <button key={key} type="button" aria-pressed={on}
            onClick={() => setValue((now) => (now.includes(key) ? now.filter((f) => f !== key) : [...now, key]))}>
            <span aria-hidden="true">{on ? '✓' : '+'}</span> {label}
          </button>
        );
      })}
    </div>
  );
}
