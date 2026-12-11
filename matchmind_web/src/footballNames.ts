import clubs from './club-names.zh.json';
import players from './player-names.zh.json';
import { language } from './i18n';

export const chineseClubs: Readonly<Record<string, string>> = clubs;
const chinesePlayers: Readonly<Record<string, string>> = players;
const archiveAliases: Record<string, string> = {
  Bournemouth: 'AFC Bournemouth', Brighton: 'Brighton and Hove Albion',
  'Brighton & Hove Albion': 'Brighton and Hove Albion', Newcastle: 'Newcastle United',
  Wolves: 'Wolverhampton Wanderers', 'West Brom': 'West Bromwich Albion',
  Tottenham: 'Tottenham Hotspur', 'West Ham': 'West Ham United',
};

export function clubName(name: string, shortName = name) {
  if (language !== 'zh') return shortName;
  const canonical = archiveAliases[name] ?? name;
  return chineseClubs[canonical] ?? shortName;
}

export function playerName(name: string) {
  return language === 'zh' ? chinesePlayers[name] ?? name : name;
}
