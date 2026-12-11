import { chineseClubs, clubName } from '../footballNames';
import { tr } from '../i18n';
import { useEffect, useRef, useState } from 'react';

const clubs = Object.keys(chineseClubs);
const aliases: Record<string, string> = {
  'Manchester City': 'man city 曼彻斯特城', 'Manchester United': 'man united man utd 曼彻斯特联',
  'Tottenham Hotspur': 'spurs', 'Wolverhampton Wanderers': 'wolves',
  'Nottingham Forest': "nott'm forest", 'Brighton and Hove Albion': 'brighton & hove albion',
};

export function TeamSearchInput({initial, onChoose}: {initial: string; onChoose: (club: string) => void}) {
  const [draft, setValue] = useState<string | null>(null);
  const value = draft ?? clubName(initial);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const list = useRef<HTMLUListElement>(null);
  const term = value.trim().toLowerCase();
  const matches = term ? clubs.filter(name => name.toLowerCase().includes(term) || chineseClubs[name].includes(term) || aliases[name]?.includes(term)) : [];
  const visible = open && matches.length > 0;
  useEffect(() => {
    if (active >= 0 && visible) list.current?.children[active]?.scrollIntoView({block: 'nearest'});
  }, [active, visible]);
  return <div className="score-search team-combobox">
    <button aria-label={tr("Search teams")} type="submit">⌕</button>
    <input type="hidden" name="team" value={clubs.find(name => chineseClubs[name] === value.trim()) ?? value}/>
    <input id="team-search" type="search" role="combobox" autoComplete="off" aria-autocomplete="list"
      aria-controls="team-options" aria-expanded={visible} aria-activedescendant={visible && active >= 0 ? 'team-option-' + active : undefined}
      maxLength={80} value={value} placeholder={tr("Search teams")}
      onChange={event => {setValue(event.target.value); setOpen(true); setActive(-1);}}
      onFocus={() => setOpen(true)} onBlur={() => {setOpen(false); setActive(-1);}}
      onKeyDown={event => {
        if (event.key === 'Escape' && visible) {event.preventDefault(); setOpen(false); setActive(-1);}
        if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && matches.length) {
          event.preventDefault(); setOpen(true);
          setActive(event.key === 'ArrowDown' ? (active + 1) % matches.length :
            active <= 0 ? matches.length - 1 : active - 1);
        }
        if (event.key === 'Enter' && visible && active >= 0) {event.preventDefault(); onChoose(matches[active]);}
      }}/>
    <ul ref={list} hidden={!visible} role="listbox" aria-label={tr("Matching teams")} id="team-options">
      {matches.map((club, i) => <li key={club} id={'team-option-' + i} role="option" aria-selected={i === active}
        onMouseDown={event => event.preventDefault()} onClick={() => onChoose(club)}>{clubName(club)}</li>)}
    </ul>
  </div>;
}
