"""Prior-state features: read every fixture on D, then update state for D.

No target result/statistic is read when constructing its feature vector.
"""

from collections import defaultdict
from datetime import date
from itertools import groupby

CORE = ["form_ppg_5", "goals_for_avg_5", "goals_against_avg_5", "venue_ppg_5",
        "venue_goals_for_avg_5", "venue_goals_against_avg_5", "season_ppg",
        "rest_days_epl", "opponent_strength_avg_5"]
EXPERIMENTAL = ["shots_avg_5", "shots_on_target_avg_5", "opponent_adjusted_ppg_5"]
DIFFERENCES = {"form_ppg_diff": "form_ppg_5", "season_ppg_diff": "season_ppg", "rest_days_epl_diff": "rest_days_epl"}
CORE_COLUMNS = [f"{s}_{f}" for s in ("home", "away") for f in CORE] + list(DIFFERENCES)
EXPERIMENTAL_COLUMNS = [f"{s}_{f}" for s in ("home", "away") for f in EXPERIMENTAL]
QUALITY = ["general_history_count", "venue_history_count", "opponent_history_count",
           "season_history_count", "max_history_date"]
FEATURE_FIELDS = ["match_id", "season", "match_date", "home_team_id", "away_team_id", "feature_as_of",
    "availability_basis"] + CORE_COLUMNS + EXPERIMENTAL_COLUMNS + [f"{s}_{f}" for s in ("home", "away") for f in QUALITY] + [
    "core_feature_missing_count", "experimental_feature_missing_count", "feature_missing_count", "core_ready"]
LABEL_FIELDS = ["match_id", "home_goals", "away_goals", "result", "over_2_5"]


def mean(values):
    values = list(values)
    return sum(values) / len(values) if values and all(v is not None for v in values) else None


def summarize(history, role, day, window):
    recent = history[-window:]
    venue = [x for x in history if x["role"] == role][-window:]
    opposed = [x for x in recent if x["opponent_ppg"] is not None and x["league_ppg"] is not None]
    return {
        "form_ppg_5": mean(x["points"] for x in recent),
        "goals_for_avg_5": mean(x["gf"] for x in recent),
        "goals_against_avg_5": mean(x["ga"] for x in recent),
        "venue_ppg_5": mean(x["points"] for x in venue),
        "venue_goals_for_avg_5": mean(x["gf"] for x in venue),
        "venue_goals_against_avg_5": mean(x["ga"] for x in venue),
        "season_ppg": mean(x["points"] for x in history),
        "rest_days_epl": (date.fromisoformat(day) - date.fromisoformat(history[-1]["day"])).days if history else None,
        "shots_avg_5": mean(x["shots"] for x in recent),
        "shots_on_target_avg_5": mean(x["shots_on_target"] for x in recent),
        "opponent_strength_avg_5": mean(x["opponent_ppg"] for x in opposed),
        "opponent_adjusted_ppg_5": mean(x["points"] + x["opponent_ppg"] - x["league_ppg"] for x in opposed),
        "general_history_count": len(recent), "venue_history_count": len(venue),
        "opponent_history_count": len(opposed), "season_history_count": len(history),
        "max_history_date": history[-1]["day"] if history else None}


class UnverifiedInput(frozenset):
    """Propagate uncorroborated fixture IDs through the same feature arithmetic as numbers."""
    def __add__(self, other):
        return UnverifiedInput(self.union(other)) if isinstance(other, UnverifiedInput) else self

    __radd__ = __add__
    __sub__ = __add__
    __rsub__ = __add__

    def __truediv__(self, denominator):
        return self


class _FeatureState:
    """One season's state; rendering a fixture never reads its result fields."""

    def __init__(self):
        self.histories = defaultdict(list)
        self.total_points = self.appearances = 0

    def freeze_day(self):
        return ({t: mean(x["points"] for x in h) for t, h in self.histories.items()},
                self.total_points / self.appearances if self.appearances else None)

    def render(self, fixture, config, *, availability_basis="reconstructed_prior_date_not_publication_verified"):
        day = fixture["match_date"]
        readiness = config["readiness"]
        row = {k: fixture[k] for k in ("match_id", "season", "match_date", "home_team_id", "away_team_id")}
        row.update(feature_as_of=f"{day} start-of-date; source calendar", availability_basis=availability_basis)
        for side in ("home", "away"):
            values = summarize(self.histories[fixture[f"{side}_team_id"]], side, day, config["window"])
            row.update({f"{side}_{k}": v for k, v in values.items()})
        for name, base in DIFFERENCES.items():
            h, a = row[f"home_{base}"], row[f"away_{base}"]
            row[name] = h - a if h is not None and a is not None else None
        row["core_feature_missing_count"] = sum(row[c] is None for c in CORE_COLUMNS)
        row["experimental_feature_missing_count"] = sum(row[c] is None for c in EXPERIMENTAL_COLUMNS)
        row["feature_missing_count"] = row["core_feature_missing_count"] + row["experimental_feature_missing_count"]
        row["core_ready"] = row["core_feature_missing_count"] == 0 and all(
            row[f"{s}_general_history_count"] >= readiness["general_min"]
            and row[f"{s}_venue_history_count"] >= readiness["venue_min"]
            and row[f"{s}_opponent_history_count"] >= readiness["opponent_min"] for s in ("home", "away"))
        return row

    def update_day(self, day_rows, frozen):
        frozen_ppg, league_ppg = frozen
        for m in day_rows:
            for side, other in (("home", "away"), ("away", "home")):
                gf, ga = m[f"{side}_goals"], m[f"{other}_goals"]
                if isinstance(gf, UnverifiedInput):
                    points = gf
                else:
                    points = 3 if gf > ga else 1 if gf == ga else 0
                self.histories[m[f"{side}_team_id"]].append(dict(day=m["match_date"], role=side, gf=gf, ga=ga,
                    points=points, shots=m[f"{side}_shots"], shots_on_target=m[f"{side}_shots_on_target"],
                    opponent_ppg=frozen_ppg.get(m[f"{other}_team_id"]), league_ppg=league_ppg))
                self.total_points += points
                self.appearances += 1


def build_features(matches, config):
    features, labels = [], []
    ordered = sorted(matches, key=lambda m: (m["season"], m["match_date"], m["match_id"]))
    for season, season_rows in groupby(ordered, key=lambda m: m["season"]):
        state = _FeatureState()  # Explicit season reset.
        for day, day_rows in groupby(season_rows, key=lambda m: m["match_date"]):
            day_rows = list(day_rows)
            frozen = state.freeze_day()
            # READ all fixtures before applying any results from this date.
            features.extend(state.render(m, config) for m in day_rows)
            for m in day_rows:
                labels.append(dict(match_id=m["match_id"], home_goals=m["home_goals"], away_goals=m["away_goals"],
                    result=m["result"], over_2_5=int(m["home_goals"] + m["away_goals"] > 2)))
            state.update_day(day_rows, frozen)
    return features, labels


def feature_for_fixture(fixture, completed_matches, config):
    """Render one result-free fixture from caller-validated prior-date history.

    Information-availability filtering belongs to epl_prediction. This helper
    neither obtains data nor interprets receipt timestamps.
    """
    ordered = sorted(completed_matches, key=lambda m: (m["match_date"], m["match_id"]))
    if any(m["season"] != fixture["season"] or m["match_date"] >= fixture["match_date"] for m in ordered):
        raise ValueError('Expected same-season strictly prior-date completed matches')
    state = _FeatureState()
    for day, day_rows in groupby(ordered, key=lambda m: m["match_date"]):
        state.update_day(list(day_rows), state.freeze_day())
    row = state.render(fixture, config, availability_basis="caller_filtered_prior_date")
    row["feature_as_of"] = "information cutoff supplied by prospective caller"
    return row
