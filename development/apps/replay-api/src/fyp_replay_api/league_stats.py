"""Metric definitions and season-specific Premier League rankings."""

from fractions import Fraction
from pathlib import Path
from functools import lru_cache
import json

DATA = Path(__file__).with_name("league_data")
# (display name, field, operation, unit). Empty fields have no verified equivalent.
PLAYER = [
    ("Best Average Rating", "rating", "average", "rating"),
    ("Top Scorers", "goals_scored", "total", "goals"),
    ("Assists", "assists", "sum", "assists"),
    ("Scoring frequency", "frequency", "frequency", "min/goal"),
    ("Shots per game", "total_shots", "average", "shots/game"),
    ("Big Chances Created", "big_chances_created", "sum", "chances"),
    ("Big Chances Missed", "big_chances_missed", "sum", "chances"),
    ("Key passes per game", "key_passes", "average", "passes/game"),
    ("Accurate passes per game", "accurate_passes", "average", "passes/game"),
    (
        "Accurate long balls per game",
        "accurate_long_balls",
        "average",
        "long balls/game",
    ),
    ("Accurate crosses per game", "accurate_crosses", "average", "crosses/game"),
    ("Successful dribbles per game", "successful_dribbles", "average", "dribbles/game"),
    ("Tackles per game", "tackles", "average", "tackles/game"),
    ("Interceptions per game", "interceptions", "average", "interceptions/game"),
    ("Clearances per game", "clearances", "average", "clearances/game"),
    ("Blocked shots per game", "shots_blocked_in_defence", "average", "blocks/game"),
    ("Saves per game", "saves", "average", "saves/game"),
    ("Minutes played", "minutes", "total", "minutes"),
    ("Yellow Cards", "yellow_cards", "total", "cards"),
    ("Red Cards", "red_cards", "total", "cards"),
    ("Fouls per game", "fouls_committed", "average", "fouls/game"),
    ("Be Fouled Per Game", "was_fouled", "average", "fouls/game"),
]
TEAM = [
    ("Goals", "goals", "sum", "goals"),
    ("Goals conceded", "conceded", "sum", "goals"),
    ("Ball possession", "possession", "average", "%"),
    ("Shots per game", "total_shots", "average", "shots/game"),
    ("Penalties Awarded", "penalties_awarded", "sum", "penalties"),
    ("Penalties Conceded", "penalties_conceded", "sum", "penalties"),
    ("Corners per game", "corners", "average", "corners/game"),
    ("Key passes per game", "key_passes", "average", "passes/game"),
    ("Accurate passes per game", "accurate_passes", "average", "passes/game"),
    (
        "Accurate long balls per game",
        "accurate_long_balls",
        "average",
        "long balls/game",
    ),
    ("Accurate crosses per game", "accurate_crosses", "average", "crosses/game"),
    ("Tackles per game", "total_tackles", "average", "tackles/game"),
    ("Interceptions per game", "interceptions", "average", "interceptions/game"),
    ("Clearances per game", "clearances", "average", "clearances/game"),
    ("Blocked shots per game", "opponent_blocked_shots", "average", "blocks/game"),
    ("Saves per game", "keeper_saves", "average", "saves/game"),
    ("Yellow Cards", "yellow_cards", "sum", "cards"),
    ("Red Cards", "red_cards", "sum", "cards"),
    ("Fouls per game", "fouls_committed", "average", "fouls/game"),
    ("Was fouled per game", "was_fouled", "average", "fouls/game"),
]
CAT = {"players": PLAYER, "teams": TEAM}


def seasons():
    return sorted(
        [int(p.stem) for p in DATA.glob("[0-9][0-9][0-9][0-9].json")], reverse=True
    )


@lru_cache(maxsize=4)
def snapshot(y):
    if y not in seasons():
        raise KeyError(y)
    return json.loads((DATA / f"{y}.json").read_bytes())


def rankings(d, group, field):
    name, _, op, unit = next(row for row in CAT[group] if row[1] == field)
    es = (
        group == "players"
        and field in ("assists", "total_shots")
        and d.get("espn_complete")
    )
    entities = d["espn_players"] if es else d[group]
    rows = []
    for x in entities:
        games = x["games"]
        observed = 0
        total = x.get("total", {})
        if op in ("total", "frequency"):
            if op == "frequency" and not total.get("goals_scored"):
                continue
            n = total.get("minutes" if op == "frequency" else field)
            if n is None:
                continue
            value = Fraction(n, total["goals_scored"] if op == "frequency" else 1)
            complete = True
        else:
            if field not in x["values"]:
                continue
            amount, observed = x["values"][field]
            if not observed:
                continue
            value = Fraction(str(amount)) / (observed if op == "average" else 1)
            complete = observed == games and (
                group == "teams" or es or x.get("minutes_verified", False)
            )
        rows.append(
            (
                not complete,
                value if op == "frequency" else -value,
                x["name"],
                str(x["id"]),
                dict(
                    id=x.get("canonical_id", x["id"]),
                    name=x["name"],
                    clubs=x.get("clubs", []),
                    value=float(value) if complete else None,
                    covered=observed,
                    games=games,
                    complete=complete,
                ),
            )
        )
    ranked = []
    prior = None
    position = None
    for index, (partial, sortvalue, _, _, row) in enumerate(
        sorted(rows, key=lambda t: t[:4]), 1
    ):
        if prior != sortvalue:
            position = index
        row["rank"] = None if partial else position
        prior = sortvalue
        ranked.append(row)
    source = (
        "ESPN match reports"
        if es
        or group == "teams"
        and field in ["total_tackles", "was_fouled"]
        and d.get("espn_complete")
        else "FPL-Core-Insights"
    )
    return dict(
        rows=ranked,
        unit=unit,
        total=op in ("total", "frequency"),
        season=d["season"],
        updated=d["updated"],
        finished=len(d["matches"]),
        source=source,
        teams={t["id"]: t["name"] for t in d["teams"]},
    )
