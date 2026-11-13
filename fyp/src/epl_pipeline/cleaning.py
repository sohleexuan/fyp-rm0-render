"""Explicit field allowlist, deterministic aliases and conservative quarantine."""

import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime

from .io import read_csv

MATCH_FIELDS = ["match_id", "competition_id", "season", "match_date", "kickoff_time_source",
    "kickoff_at_utc", "time_precision", "home_team_id", "away_team_id", "home_team_name", "away_team_name",
    "home_goals", "away_goals", "result", "result_derived", "home_shots", "away_shots",
    "home_shots_on_target", "away_shots_on_target", "source_file", "source_row"]
ISSUE_FIELDS = ["season", "source_file", "source_row", "reason", "detail"]


def normal_name(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").split()).casefold()


def load_aliases(path):
    aliases = {}
    for row in read_csv(path):
        key = normal_name(row["source_name"])
        value = (row["team_id"], row["canonical_name"])
        if not key or not value[0] or (key in aliases and aliases[key] != value):
            raise ValueError(f"Empty or ambiguous team alias: {key}")
        aliases[key] = value
    return aliases


def parse_date(value):
    value = (value or "").strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    raise ValueError("invalid_match_date")


def count_value(value, required=False):
    value = (value or "").strip()
    if not value:
        if required:
            raise ValueError("missing_final_goals")
        return None
    if not re.fullmatch(r"\d+", value):
        raise ValueError("invalid_nonnegative_integer")
    return int(value)


def clean_season(rows, source, aliases):
    season, filename = source["season"], source["filename"]
    candidates, quarantine, duplicates, warnings = [], [], [], []
    retrieval_date = datetime.fromisoformat(source["retrieved_at_utc"].replace("Z", "+00:00")).date()

    def issue(index, reason, detail=""):
        return dict(season=season, source_file=filename, source_row=index, reason=reason, detail=detail)

    for index, row in enumerate(rows, start=2):
        try:
            if row.get("Div") != "E0":
                raise ValueError("not_epl")
            day = parse_date(row.get("Date"))
            year = int(season[:4])
            # Broad season envelope permits pandemic rescheduling. Exact observed coverage is reported.
            if not date(year, 7, 1) <= day <= date(year + 1, 8, 31):
                raise ValueError("date_outside_season_envelope")
            if day > retrieval_date:
                raise ValueError("date_after_retrieval")
            home = aliases.get(normal_name(row.get("HomeTeam")))
            away = aliases.get(normal_name(row.get("AwayTeam")))
            if home is None or away is None:
                raise ValueError("unknown_team_alias")
            if home[0] == away[0]:
                raise ValueError("same_home_away_team")
            hg, ag = count_value(row.get("FTHG"), True), count_value(row.get("FTAG"), True)
            result = "H" if hg > ag else "A" if hg < ag else "D"
            original_result = (row.get("FTR") or "").strip()
            if original_result and original_result != result:
                raise ValueError("result_score_conflict")
            time_value = (row.get("Time") or "").strip()
            if time_value:
                try:
                    datetime.strptime(time_value, "%H:%M")
                except ValueError:
                    warnings.append(issue(index, "invalid_kickoff_time", time_value))
                    time_value = ""
            match = dict(match_id=f"EPL_{season.replace('/', '_')}_{home[0]}_{away[0]}",
                competition_id="EPL", season=season, match_date=day.isoformat(),
                kickoff_time_source=time_value or None, kickoff_at_utc=None,
                time_precision="time_present_timezone_unverified" if time_value else "date_only",
                home_team_id=home[0], away_team_id=away[0], home_team_name=home[1], away_team_name=away[1],
                home_goals=hg, away_goals=ag, result=result, result_derived=not bool(original_result),
                source_file=filename, source_row=index)
            for raw, field in (("HS", "home_shots"), ("AS", "away_shots"),
                               ("HST", "home_shots_on_target"), ("AST", "away_shots_on_target")):
                try:
                    match[field] = count_value(row.get(raw))
                except ValueError:
                    match[field] = None
                    warnings.append(issue(index, "invalid_experimental_stat", raw))
            for side in ("home", "away"):
                shots, target = match[f"{side}_shots"], match[f"{side}_shots_on_target"]
                if shots is not None and target is not None and target > shots:
                    warnings.append(issue(index, "shots_on_target_exceeds_shots", side))
                    match[f"{side}_shots"] = match[f"{side}_shots_on_target"] = None
            if max(hg, ag) > 10:
                warnings.append(issue(index, "extreme_goals_review", f"{hg}-{ag}"))
            candidates.append(match)
        except ValueError as exc:
            detail = f"Date={row.get('Date')}; HomeTeam={row.get('HomeTeam')}; AwayTeam={row.get('AwayTeam')}"
            quarantine.append(issue(index, str(exc), detail))

    grouped = defaultdict(list)
    for match in candidates:
        grouped[match["match_id"]].append(match)
    accepted = []
    compare_fields = [f for f in MATCH_FIELDS if f not in ("source_file", "source_row", "result_derived")]
    for match_id, group in sorted(grouped.items()):
        if len({tuple(row[f] for f in compare_fields) for row in group}) > 1:
            quarantine.extend(issue(row["source_row"], "conflicting_duplicate", match_id) for row in group)
        else:
            accepted.append(group[0])
            duplicates.extend(issue(row["source_row"], "duplicate_record", match_id) for row in group[1:])
    accepted.sort(key=lambda r: (r["match_date"], r["match_id"]))
    assert len(rows) == len(accepted) + len(quarantine) + len(duplicates)
    counts = dict(original_row_count=len(rows), accepted_row_count=len(accepted),
                  quarantined_row_count=len(quarantine), duplicate_row_count=len(duplicates),
                  warning_count=len(warnings), quarantine_reasons=dict(Counter(x["reason"] for x in quarantine)))
    return accepted, quarantine, duplicates, warnings, counts


def coverage(matches):
    teams = set()
    home, away, appearances, day_team = Counter(), Counter(), Counter(), Counter()
    ordered_pairs = Counter()
    for m in matches:
        h, a = m["home_team_id"], m["away_team_id"]
        teams.update((h, a))
        home[h] += 1
        away[a] += 1
        appearances.update((h, a))
        ordered_pairs[(h, a)] += 1
        day_team.update(((m["match_date"], h), (m["match_date"], a)))
    missing_pairs = sum(ordered_pairs[(h, a)] == 0 for h in teams for a in teams if h != a)
    complete = (len(matches) == 380 and len(teams) == 20 and missing_pairs == 0
        and all(appearances[t] == 38 and home[t] == away[t] == 19 for t in teams)
        and all(n == 1 for n in ordered_pairs.values()) and all(n == 1 for n in day_team.values()))
    return {"matches": len(matches), "teams": len(teams), "expected_matches": 380,
        "date_min": min((m["match_date"] for m in matches), default=None),
        "date_max": max((m["match_date"] for m in matches), default=None),
        "missing_ordered_pairs_among_observed_teams": missing_pairs,
        "same_day_team_collisions": sum(n > 1 for n in day_team.values()),
        "complete_structure": complete,
        "team_counts": {t: {"matches": appearances[t], "home": home[t], "away": away[t]} for t in sorted(teams)}}
