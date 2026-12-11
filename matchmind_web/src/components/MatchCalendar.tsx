import { tr, locale } from '../i18n';
import { useState } from 'react';

function calendarSeason(month: string, records: Record<string, string[]>) {
  const known = records[month];
  if (known?.length) return known.map(season => {
    const [start, end] = season.split('/');
    const nextYear = Number(start) + 1;
    return end === String(nextYear).slice(-2) ? start + '/' + nextYear : season;
  }).join(' · ');
  const [year, number] = month.split('-').map(Number);
  if (number === 6 || number === 7) return undefined;
  const start = number >= 8 ? year : year - 1;
  return start + '/' + (start + 1);
}

export function MatchCalendar({ dates, selected, today, todayHref, favouritesOnly, seasonsByMonth, onSelect }: {
  dates: string[]; selected: string | null; today?: string; onSelect: (date: string) => void;
  todayHref?: string; favouritesOnly?: boolean;
  seasonsByMonth?: Record<string, string[]>;
}) {
  const months = [...new Set(dates.map(date => date.slice(0, 7)))];
  const [view, setView] = useState(selected?.slice(0, 7) ?? months[0]);
  const month = months.includes(view) || view === selected?.slice(0, 7) ? view : months[0];
  if (!month) return null;
  const previous = months.filter(m => m < month).at(-1);
  const next = months.find(m => m > month);
  const [year, number] = month.split('-').map(Number);
  const start = new Date(Date.UTC(year, number - 1, 1));
  const offset = (start.getUTCDay() + 6) % 7;
  const length = new Date(Date.UTC(year, number, 0)).getUTCDate();
  const title = start.toLocaleDateString(locale(), { month: 'long', year: 'numeric', timeZone: 'UTC' });
  const browseMonths = [...new Set(selected ? [...months, selected.slice(0, 7)] : months)].sort();
  const years = [...new Set(browseMonths.map(m => m.slice(0, 4)))].reverse();
  const season = seasonsByMonth && calendarSeason(month, seasonsByMonth);
  function jumpToYear(value: string) {
    const candidates = browseMonths.filter(m => m.startsWith(value + '-'));
    const distance = (m: string) => Math.abs(Number(m.slice(5)) - number);
    setView(candidates.reduce((nearest, m) => distance(m) < distance(nearest) ? m : nearest));
  }
  return <section className="calendar" aria-label={tr("Match calendar")}>
    <div className="calendar-heading"><h3>{tr("Match calendar")}</h3>
      {season && <span className="calendar-season">{tr("Season")} {season}</span>}
    </div>
    <div className="calendar-nav">
      <button aria-label={tr("Previous month with fixtures")} disabled={!previous} onClick={() => previous && setView(previous)}>‹</button>
      <label className="calendar-year">
        <strong aria-hidden="true">{tr(title)} <span>▾</span></strong>
        <select aria-label={tr('Choose calendar year, viewing ') + title} value={year} onChange={e => jumpToYear(e.target.value)}>
          {years.map(y => <option key={y} value={y}>{y}</option>)}
        </select>
      </label>
      <button aria-label={tr("Next month with fixtures")} disabled={!next} onClick={() => next && setView(next)}>›</button>
    </div>
    <div className="calendar-grid">
      {Array.from({length: 7}, (_, i) => <small key={i} aria-hidden="true">
        {new Date(Date.UTC(2024, 0, i + 1)).toLocaleDateString(locale(), {weekday:'narrow', timeZone:'UTC'})}
      </small>)}
      {Array.from({length: offset}, (_, i) => <span key={'pad'+i}/>)}
      {Array.from({length}, (_, i) => {
        const date = month + '-' + String(i + 1).padStart(2, '0');
        return dates.includes(date)
          ? <button key={date} aria-label={i + 1 + ' ' + title} aria-current={date === today ? 'date' : undefined} aria-pressed={selected === date} onClick={() => onSelect(date)}>{i + 1}</button>
          : <span className="off-day" aria-current={date === today ? 'date' : undefined} key={date}>{i + 1}</span>;
      })}
    </div>
    <div className="calendar-footer"><div className="calendar-key"><span aria-hidden="true"/>{favouritesOnly ? tr('Favourite matchday') : today ? tr('Matchday') : tr('Loaded matchday')}</div>
      {todayHref && <a href={todayHref} className="calendar-today" title={tr("Open today’s schedule in Kuala Lumpur")}>{tr("Go to today")}</a>}
    </div>
  </section>;
}
