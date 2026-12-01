"""Build one league-season snapshot from a pinned public revision and optional match reports."""

import argparse, csv, io, json, re, sys, unicodedata
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter, defaultdict
from urllib.parse import quote
from urllib.request import urlopen
from concurrent.futures import ThreadPoolExecutor
from league_match_reports import reports, utc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "development/apps/replay-api/src"))
from fyp_replay_api.league_stats import DATA, PLAYER, TEAM

# Club code in FPL, football-data.org team ID, ESPN team ID.
CLUBS = {
    3: (57, 359),
    7: (58, 362),
    91: (1044, 349),
    94: (402, 337),
    36: (397, 331),
    8: (61, 363),
    9: (1076, 388),
    31: (354, 384),
    11: (62, 368),
    54: (63, 370),
    88: (322, 306),
    40: (349, 373),
    2: (341, 357),
    14: (64, 364),
    43: (65, 382),
    1: (66, 360),
    4: (67, 361),
    17: (351, 393),
    6: (73, 367),
    56: (71, 366),
    90: (328, 379),
    39: (76, 380),
    21: (563, 371),
}


def integer(v):
    return int(float(v))


def norm(t):
    return "".join(
        c
        for c in unicodedata.normalize("NFKD", t or "").casefold()
        if c.isascii() and c.isalnum()
    )


def add(x, field, v):
    if v is None or v == "":
        return
    acc = x["values"].setdefault(field, [0, 0])
    acc[0] += float(v)
    acc[1] += 1


def build(year, last, rev, local, cache):
    def load(q):
        gw, name = q
        p = Path(local) / str(year) / str(gw) / (name + ".csv") if local else None
        if p and p.exists():
            raw = p.read_text(encoding="utf-8-sig")
        else:
            relative = (
                f"data/{year}-{year + 1}/By Tournament/Premier League/GW{gw}/{name}.csv"
            )
            url = (
                f"https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/{rev}/"
                + quote(relative)
            )
            with urlopen(url, timeout=35) as r:
                raw = r.read().decode("utf-8-sig")
        return (gw, name), list(csv.DictReader(io.StringIO(raw)))

    queue = [
        (g, k)
        for g in range(1, last + 1)
        for k in ("matches", "playermatchstats", "player_gameweek_stats")
    ] + [(last, k) for k in ("players", "playerstats", "teams")]
    with ThreadPoolExecutor(max_workers=6) as pool:
        tables = dict(pool.map(load, queue))
    teams = {}
    players = {}
    codes = {}
    aliases = defaultdict(set)
    for r in tables[last, "teams"]:
        code = int(r["code"])
        tid, espn = CLUBS[code]
        codes[code] = tid
        teams[tid] = dict(id=tid, espn=espn, name=r["name"], games=0, values={})
    for r in tables[last, "players"]:
        if not r["team_code"] or integer(r["team_code"]) not in codes:
            continue
        pid = r["player_id"]
        tid = codes[integer(r["team_code"])]
        name = (r["first_name"] + " " + r["second_name"]).strip()
        players[pid] = dict(
            id="pl:" + r["player_code"] if r["player_code"] else f"fpl:{year}:{pid}",
            name=name,
            clubs=[tid],
            games=0,
            minutes_seen=0,
            total={},
            values={},
        )
        for s in [name, r["web_name"], r["second_name"]]:
            aliases[tid, norm(s)].add(pid)
    for r in tables[last, "playerstats"]:
        x = players.get(r["id"])
        if x:
            x["total"] = {
                k: integer(r[k])
                for k in ["minutes", "goals_scored", "red_cards", "yellow_cards"]
                if r.get(k) != ""
            }
    matches = []
    seen = set()
    appear = set()
    observed_weeks = defaultdict(set)
    official_weeks = defaultdict(dict)
    teamweeks = defaultdict(int)
    for g in range(1, last + 1):
        for r in tables[g, "matches"]:
            mid = r["match_id"]
            if (
                r["finished"].lower() != "true"
                or mid in seen
                or not re.match(r"^\d\d-\d\d-prem-", mid)
            ):
                continue
            seen.add(mid)
            h = codes[integer(r["home_team"])]
            a = codes[integer(r["away_team"])]
            hg, ag = integer(r["home_score"]), integer(r["away_score"])
            matches.append(
                dict(
                    key=mid,
                    home=h,
                    away=a,
                    week=g,
                    score=[hg, ag],
                    kickoff=utc(r["kickoff_time"]),
                )
            )
            for side, other, tid, gf, ga in [
                ("home", "away", h, hg, ag),
                ("away", "home", a, ag, hg),
            ]:
                x = teams[tid]
                x["games"] += 1
                teamweeks[tid, g] += 1
                for _, field, _, _ in TEAM:
                    if field in ("goals", "conceded"):
                        v = gf if field == "goals" else ga
                    elif field == "opponent_blocked_shots":
                        v = r.get(other + "_blocked_shots")
                    else:
                        v = r.get(side + "_" + field)
                    add(x, field, v)
        for r in tables[g, "playermatchstats"]:
            pid = r["player_id"]
            pair = (pid, r["match_id"])
            if (
                r["match_id"] not in seen
                or pair in appear
                or not float(r.get("minutes_played") or 0) > 0
            ):
                continue
            appear.add(pair)
            x = players.get(pid)
            if not x:
                continue
            observed_weeks[pid].add(g)
            x["games"] += 1
            x["minutes_seen"] += integer(r["minutes_played"])
            for _, field, op, _ in PLAYER:
                if op not in ("total", "frequency"):
                    add(x, field, r.get(field))
        for r in tables[g, "player_gameweek_stats"]:
            if r.get("minutes") and float(r["minutes"]) > 0:
                official_weeks[r["id"]][g] = integer(r["minutes"])
    for pid, p in players.items():
        weeks = official_weeks[pid]
        single = all(teamweeks[p["clubs"][0], g] <= 1 for g in weeks)
        agrees = (
            single
            and set(weeks) == observed_weeks[pid]
            and len(weeks) == p["games"]
            and sum(weeks.values()) == p["total"].get("minutes")
        )
        p["minutes_verified"] = agrees or p["minutes_seen"] == p["total"].get("minutes")
        p["games"] = max(p["games"], len(weeks))
    esplayers = {}
    complete = False
    if cache:
        batch = reports(matches, teams, cache)
        complete = bool(batch) and all(
            j and len(j.get("rosters", [])) == 2 for j in batch
        )
        for m, j in zip(matches, batch):
            if not j:
                continue
            for side in j.get("boxscore", {}).get("teams", []):
                tid = m[side["homeAway"]]
                stats = {s["name"]: s["displayValue"] for s in side["statistics"]}
                add(teams[tid], "total_tackles", stats.get("totalTackles"))
            for roster in j.get("rosters", []):
                tid = m[roster["homeAway"]]
                suffered = []
                suffered_complete = True
                for row in roster["roster"]:
                    stats = {s["name"]: s["value"] for s in row.get("stats", [])}
                    if not stats.get("appearances"):
                        continue
                    a = row["athlete"]
                    pid = a["id"]
                    player = esplayers.setdefault(
                        pid,
                        dict(
                            id="espn:" + pid,
                            name=a["displayName"],
                            clubs=[],
                            games=0,
                            values={},
                        ),
                    )
                    if tid not in player["clubs"]:
                        player["clubs"].append(tid)
                    player["games"] += 1
                    add(player, "assists", stats.get("goalAssists"))
                    add(player, "total_shots", stats.get("totalShots"))
                    if stats.get("foulsSuffered") is None:
                        suffered_complete = False
                    else:
                        suffered.append(stats["foulsSuffered"])
                if suffered and suffered_complete:
                    add(teams[tid], "was_fouled", sum(suffered))
        for p in esplayers.values():
            hits = set().union(*(aliases[(c, norm(p["name"]))] for c in p["clubs"]))
            if len(hits) == 1:
                pid = next(iter(hits))
                p["canonical_id"] = players[pid]["id"]
                if complete:
                    target = players[pid]
                    if target["games"] == p["games"]:
                        target["minutes_verified"] = True
                    target["games"] = max(target["games"], p["games"])
                    target["clubs"] = list(dict.fromkeys(target["clubs"] + p["clubs"]))
        mappings = Counter(p.get("canonical_id") for p in esplayers.values())
        for p in esplayers.values():
            if p.get("canonical_id") and mappings[p["canonical_id"]] > 1:
                p.pop("canonical_id")
    if not re.fullmatch(r"[0-9a-f]{40}", rev):
        raise ValueError("Expected a pinned source revision")
    with urlopen(
        f"https://api.github.com/repos/olbauday/FPL-Core-Insights/commits/{rev}",
        timeout=30,
    ) as r:
        updated = json.load(r)["commit"]["committer"]["date"]
    return dict(
        season=year,
        revision=rev,
        updated=updated,
        matches=matches,
        players=[
            p
            for p in players.values()
            if p["total"].get("minutes", 0) > 0 or p["games"]
        ],
        teams=list(teams.values()),
        espn_complete=complete,
        espn_players=list(esplayers.values()),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("year", type=int)
    p.add_argument("--through-week", required=True, type=int)
    p.add_argument("--revision", required=True)
    p.add_argument("--local-csv")
    p.add_argument("--match-reports")
    a = p.parse_args()
    d = build(a.year, a.through_week, a.revision, a.local_csv, a.match_reports)
    if (
        len(d["teams"]) != 20
        or not d["matches"]
        or a.match_reports
        and not d["espn_complete"]
    ):
        raise ValueError("Incomplete league sources")
    path = DATA / f"{a.year}.json"
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")))
    tmp.replace(path)
    print(d["season"], len(d["matches"]), len(d["players"]), d["espn_complete"])
