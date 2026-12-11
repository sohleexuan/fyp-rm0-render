import { tr, chooseLanguage, languages, language, locale } from './i18n';
import { useEffect, useState } from 'react';
import { PerformancePage } from './pages/PerformancePage';
import { StatsPage } from './pages/StatsPage';
import { StandingsPage } from './pages/StandingsPage';
import { MatchdayPage } from './pages/MatchdayPage';
import { ReplayPage } from './pages/ReplayPage';

const links = [
  ['/', 'Matches'], ['/table', 'Table'], ['/stats', 'Stats'],
  ['/performance', 'Forecast Performance'], ['/replay', 'Historical replay'],
];

function ThemeToggle() {
  const getDark = () => {
    const preference = document.documentElement.dataset.theme;
    return preference ? preference === 'dark' : window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false;
  };
  const [dark, setDark] = useState(getDark);
  useEffect(() => {
    const media = window.matchMedia?.('(prefers-color-scheme: dark)');
    const sync = () => setDark(getDark());
    const syncStorage = (event: StorageEvent) => {
      if (event.key && event.key !== 'matchmind.theme') return;
      if (event.newValue === 'light' || event.newValue === 'dark') document.documentElement.dataset.theme = event.newValue;
      else delete document.documentElement.dataset.theme;
      sync();
    };
    media?.addEventListener('change', sync);
    window.addEventListener('storage', syncStorage);
    return () => {
      media?.removeEventListener('change', sync);
      window.removeEventListener('storage', syncStorage);
    };
  }, []);
  return <button type="button" className="theme-toggle" aria-label={tr("Dark mode")} aria-pressed={dark}
    title={dark ? tr('Switch to light mode') : tr('Switch to dark mode')} onClick={() => {
      const next = dark ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      setDark(!dark);
      try { localStorage.setItem('matchmind.theme', next); } catch { /* Keep the current page preference. */ }
    }}><span aria-hidden="true">{dark ? '☀' : '☾'}</span></button>;
}

export default function App({ path = window.location.pathname }: {path?: string}) {
  const [currentLanguage, setLanguage] = useState(language);
  const route = path.replace(/\/$/, '') || '/';
  const active = route === '/performance/importance' ? '/performance' : route;
  const title = importanceTitle() ?? links.find(([href]) => href === active)?.[1] ?? 'Matches';
  function importanceTitle() {
    if (route === '/performance/importance') return 'Global feature importance';
    if (route === '/' && location.search.includes('match=')) return 'Match details';
  }
  useEffect(() => {
    document.documentElement.lang = locale();
    document.title = tr(title) + ' | MatchMind';
  }, [title, currentLanguage]);
  function content() {
    if (active === '/performance') return <PerformancePage importance={route !== active}/>;
    if (route === '/stats') return <StatsPage/>;
    if (route === '/table') return <StandingsPage/>;
    if (route === '/replay') return <ReplayPage/>;
    return <MatchdayPage/>;
  }
  return <>
    <a className="skip-link" href="#main-content">{tr("Skip to main")}</a>
    <header className="site-header"><div className="masthead">
      <a className="wordmark" href="/" aria-label={tr("MatchMind home")}><img src="/matchmind.svg" width="40" height="40" alt=""/>MatchMind</a>
      <nav aria-label={tr("Main navigation")}>{links.map(([href,label]) =>
        <a key={href} href={href} aria-label={tr(label)} aria-current={active === href ? 'page' : undefined}>
          <span className="full-nav">{tr(label)}</span>
          <span className="compact-nav">{href === '/performance' ? tr('Performance') : href === '/replay' ? tr('Replay') : tr(label)}</span>
        </a>)}</nav>
      <div className="account-links">
        <label className="language-picker">
          <span aria-hidden="true">{{en: 'EN', zh: '中文', ms: 'BM'}[currentLanguage]} ▾</span>
          <select aria-label={tr('Language')} value={currentLanguage} onChange={event => {
            chooseLanguage(event.target.value);
            setLanguage(language);
          }}>
            {Object.entries(languages).map(([code, name]) =>
              <option key={code} value={code} lang={code}>{name}</option>)}
          </select>
        </label>
        <ThemeToggle/>
        <a href="/legacy/?view=admin">{tr("Sign in")}</a>
      </div>
    </div></header>
    <main id="main-content" tabIndex={-1}>{content()}</main>
    <footer className="site-footer"><strong><img src="/matchmind.svg" width="26" height="26" alt=""/>MatchMind</strong><span>{tr("English Premier League")}</span></footer>
  </>;
}
