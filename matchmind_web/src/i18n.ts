import translations from './translations.json';

export const languages = { en: 'English', zh: '简体中文', ms: 'Bahasa Melayu' };
type Language = keyof typeof languages;
const locales = { en: 'en-GB', zh: 'zh-CN', ms: 'ms-MY' };
const storageKey = 'matchmind.language';

function readLanguage(): Language {
  try {
    const value = localStorage.getItem(storageKey);
    if (value === 'en' || value === 'zh' || value === 'ms') return value;
  } catch { /* Storage may be disabled. */ }
  const primary = navigator.language.toLowerCase().split('-')[0];
  const initial = primary === 'zh' || primary === 'ms' ? primary : 'en';
  try { localStorage.setItem(storageKey, initial); } catch { /* Use the browser preference for this visit. */ }
  return initial;
}

export let language = readLanguage();
export function locale() { return locales[language]; }

export function chooseLanguage(value: string) {
  if (value !== 'en' && value !== 'zh' && value !== 'ms') return;
  language = value;
  try { localStorage.setItem(storageKey, value); } catch { /* Keep the in-memory choice. */ }
}

const messages: Record<string, string[]> = translations;
export function tr(text: string): string {
  if (language === 'en') return text;
  const key = text.trim();
  const chinese = language === 'zh';
  const entry = Object.hasOwn(messages, key) && messages[key];
  if (entry) return text.replace(key, entry[chinese ? 0 : 1]);
  if (key.endsWith(' win')) {
    const club = key.slice(0, -4);
    return chinese ? club + ' 胜' : club + ' menang';
  }
  const rate = key.match(/^(.+?) (per game|per 90|\/ game|\/ 90)$/);
  if (rate) {
    const per90 = rate[2].endsWith('90');
    return chinese ? (per90 ? '每90分钟' : '场均') + tr(rate[1])
      : tr(rate[1]) + (per90 ? ' / 90 min' : ' / perlawanan');
  }
  return text;
}

export function dateFormatter(options: Intl.DateTimeFormatOptions) {
  return { format: (date: Date) => new Intl.DateTimeFormat(locale(), options).format(date) };
}
