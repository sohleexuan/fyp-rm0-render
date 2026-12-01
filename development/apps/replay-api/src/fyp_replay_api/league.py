"""Public Premier League match, lineup, roster and ranking views."""

from collections import deque
from datetime import datetime, timezone
from functools import lru_cache
from threading import Lock
from urllib.parse import urlencode, quote
from urllib.request import Request, build_opener
import json, os, re, time, unicodedata
from fastapi import APIRouter, HTTPException
from .league_stats import DATA, CAT, snapshot, seasons, rankings
from .upcoming import NoRedirects

router = APIRouter(prefix="/api/v1/premier-league")
ESPN = "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1"
FD = "https://api.football-data.org/v4/competitions/PL"
SD = "https://api.soccer-data.co/v1"
CID = "competition_705uv6jm8myn"
cache = {}
lock = Lock()
requests_sd = deque()
errors = (ValueError, TypeError, OSError, KeyError, IndexError, StopIteration)


def instant(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.utcoffset() is None:
        raise ValueError("timezone required")
    return d.astimezone(timezone.utc)


def get(url, ttl):
    with lock:
        now = time.time()
        if url in cache and cache[url][0] > now:
            if cache[url][1] is None:
                raise ValueError("Source temporarily unavailable")
            return cache[url][1]
        headers = {"Accept": "application/json", "User-Agent": "EPL-FYP/1.0"}
        if url.startswith(SD + "/"):
            key = os.getenv("SOCCER_DATA_KEY")
            if not key:
                raise ValueError("Soccer Data key required")
            while requests_sd and requests_sd[0] < now - 86400:
                requests_sd.popleft()
            if len(requests_sd) >= 50 or sum(t > now - 60 for t in requests_sd) >= 10:
                raise ValueError("Soccer Data quota")
            requests_sd.append(now)
            headers["X-Api-Key"] = key
        if url.startswith(FD):
            key = os.getenv("FOOTBALL_DATA_API_KEY")
            if not key:
                raise ValueError("Football Data key required")
            headers["X-Auth-Token"] = key
        if len(cache) > 1024:
            for k in list(cache):
                if cache[k][0] <= now:
                    cache.pop(k)
            if len(cache) > 1024:
                cache.pop(next(iter(cache)))
        try:
            with build_opener(NoRedirects()).open(
                Request(url, headers=headers), timeout=8
            ) as resp:
                raw = resp.read(5_000_001)
                if len(raw) > 5_000_000:
                    raise ValueError("Response too large")
                data = json.loads(raw)
        except errors:
            cache[url] = (now + 40, None)
            raise
        cache[url] = (now + ttl, data)
        return data


def season(y):
    try:
        return snapshot(y)
    except KeyError:
        raise HTTPException(404, "EPL season unavailable") from None


def clubs(d):
    return {t["id"]: t for t in d["teams"]}


@router.get("/seasons")
@lru_cache(maxsize=1)
def catalog():
    return dict(
        seasons=seasons(),
        metrics={
            group: [
                dict(name=name, key=field, seasons=[
                    year for year in seasons()
                    if any(row["rank"] is not None for row in rankings(snapshot(year), group, field)["rows"])
                ])
                for name, field, _, _ in metrics
            ]
            for group, metrics in CAT.items()
        },
    )


@router.get("/{year}/rankings/{group}/{field}")
def leaders(year: int, group: str, field: str):
    d = season(year)
    if group not in CAT or not any(x[1] == field for x in CAT[group]):
        raise HTTPException(404, "Unknown EPL metric")
    return rankings(d, group, field)


@router.get("/{year}/matches")
def matches(year: int):
    d = season(year)
    path = DATA / f"fixtures-{year}.json"
    ids = {}
    if path.exists():
        ids = {
            (x["home"], x["away"], instant(x["kickoff"])): x["id"]
            for x in json.loads(path.read_bytes())
        }
    try:
        for r in get(FD + "/matches?season=" + str(year), 1800)["matches"]:
            if (
                r["competition"]["code"] == "PL"
                and int(r["season"]["startDate"][:4]) == year
            ):
                ids[r["homeTeam"]["id"], r["awayTeam"]["id"], instant(r["utcDate"])] = (
                    r["id"]
                )
    except errors:
        pass
    return dict(
        teams={k: t["name"] for k, t in clubs(d).items()},
        matches=[
            dict(m, id=ids.get((m["home"], m["away"], instant(m["kickoff"]))))
            for m in d["matches"]
        ],
    )


@router.get("/{year}/standings")
def standings(year: int):
    d = season(year)
    t = clubs(d)
    try:
        url = FD + "/standings?season=" + str(year)
        j = get(url, 1800)
        if (
            j["competition"]["code"] != "PL"
            or int(j["season"]["startDate"][:4]) != year
        ):
            raise ValueError()
        tab = next(s for s in j["standings"] if s["type"] == "TOTAL")
        rows = [
            dict(
                id=r["team"]["id"],
                name=r["team"]["name"],
                rank=r["position"],
                games=r["playedGames"],
                won=r["won"],
                draw=r["draw"],
                lost=r["lost"],
                gf=r["goalsFor"],
                ga=r["goalsAgainst"],
                points=r["points"],
            )
            for r in tab["table"]
        ]
        if {x["id"] for x in rows} != set(t):
            raise ValueError()
        source = "football-data.org"
    except errors:
        try:
            url = (
                "https://site.api.espn.com/apis/v2/sports/soccer/eng.1/standings?season="
                + str(year)
            )
            j = get(url, 1800)
            es = {str(x["espn"]): x for x in t.values()}
            if not any(s["year"] == year for s in j["seasons"]):
                raise ValueError()
            rows = []
            for r in j["children"][0]["standings"]["entries"]:
                team = es[r["team"]["id"]]
                s = {
                    v["name"]: int(v["value"])
                    for v in r["stats"]
                    if isinstance(v.get("value"), (int, float))
                }
                rows.append(
                    dict(
                        id=team["id"],
                        name=team["name"],
                        rank=s["rank"],
                        games=s["gamesPlayed"],
                        won=s["wins"],
                        draw=s["ties"],
                        lost=s["losses"],
                        gf=s["pointsFor"],
                        ga=s["pointsAgainst"],
                        points=s["points"],
                    )
                )
            if {x["id"] for x in rows} != set(t):
                raise ValueError()
            source = "ESPN"
        except errors:
            raise HTTPException(503, "Standings source unavailable") from None
    return dict(
        rows=sorted(rows, key=lambda r: r["rank"]),
        source=source,
        updated=datetime.fromtimestamp(cache[url][0] - 1800, timezone.utc).isoformat(),
    )


def norm(s):
    return "".join(
        c
        for c in unicodedata.normalize(
            "NFKD", re.sub(r"\s+(?:A?FC)$", "", s or "", flags=re.I)
        ).lower()
        if c.isascii() and c.isalnum()
    )


ALIASES = {
    73: ["Tottenham Hotspur", "Tottenham"],
    351: ["Nottingham Forest"],
    65: ["Manchester City"],
    66: ["Manchester United"],
    397: ["Brighton & Hove Albion", "Brighton and Hove Albion"],
    1044: ["AFC Bournemouth"],
    341: ["Leeds United"],
    67: ["Newcastle United"],
    349: ["Ipswich Town"],
    1076: ["Coventry City"],
    322: ["Hull City"],
    563: ["West Ham United"],
    76: ["Wolverhampton Wanderers"],
}


def sdteams(d):
    url = (
        SD
        + "/teams?"
        + urlencode(dict(competition_id=CID, is_mens_team="true", per_page=100))
    )
    raw = get(url, 86400)["data"]
    out = {}
    for k, t in clubs(d).items():
        aliases = {norm(x) for x in [t["name"], *ALIASES.get(k, [])]}
        hits = [v["id"] for v in raw if norm(v["name"]) in aliases]
        if len(hits) == 1:
            out[k] = hits[0]
    return out


def person(d, tid, source, pid, name, number, pos):
    hits = [
        p["id"]
        for p in d["players"]
        if tid in p["clubs"] and norm(p["name"]) == norm(name)
    ]
    source_id = source + ":" + str(pid)
    if source == "espn":
        bound = next(
            (
                p.get("canonical_id")
                for p in d.get("espn_players", [])
                if p["id"] == source_id and tid in p["clubs"]
            ),
            None,
        )
        if bound:
            hits = [bound]
    return dict(
        id=hits[0] if len(hits) == 1 else source_id,
        name=name,
        number=number,
        position=pos,
    )


@router.get("/teams/{club}/squad")
def squad(club: int):
    d = season(max(seasons()))
    t = clubs(d).get(club)
    if not t:
        raise HTTPException(404, "Current EPL club unavailable")
    try:
        cid = sdteams(d)[club]
        rr = get(SD + "/teams/" + quote(cid, safe="") + "/players", 21600)["data"]
        rows = [
            person(
                d,
                club,
                "sd",
                p["id"],
                p["name"],
                p["current_team"].get("jersey_number"),
                p.get("position"),
            )
            for p in rr
            if p["current_team"]["id"] == cid
        ]
        if not rows:
            raise ValueError()
        source = "Soccer Data"
    except errors:
        try:
            j = get(f"{ESPN}/teams/{t['espn']}/roster", 21600)
            if (
                str(j["team"]["id"]) != str(t["espn"])
                or j["season"]["year"] != d["season"]
            ):
                raise ValueError()
            rows = [
                person(
                    d,
                    club,
                    "espn",
                    p["id"],
                    p["displayName"],
                    p.get("jersey"),
                    p.get("position", {}).get("displayName"),
                )
                for p in j["athletes"]
            ]
            if not rows:
                raise ValueError()
            source = "ESPN"
        except errors:
            raise HTTPException(503, "Squad source unavailable") from None
    return dict(club=t["name"], source=source, season=d["season"], players=rows)


def lineup_side(xi, subs, form):
    all_rows = xi + (subs or [])
    if len(xi) != 11 or len({p["id"] for p in all_rows}) != len(all_rows):
        raise ValueError("Incomplete starting XI")
    return dict(starters=xi, bench=subs, formation=form)


def sd_lineups(d, h, a, when):
    ids = sdteams(d)
    day = when.date().isoformat()
    j = get(
        SD
        + "/matches?"
        + urlencode(dict(competition_id=CID, date_from=day, date_to=day, per_page=100)),
        900,
    )
    matches = [
        m
        for m in j["data"]
        if m["competition_id"] == CID
        and m["home_team"]["id"] == ids[h]
        and m["away_team"]["id"] == ids[a]
        and instant(m["utc_date"]) == when
    ]
    if len(matches) != 1:
        raise ValueError()
    mid = matches[0]["id"]
    j = get(SD + "/matches/" + quote(mid, safe="") + "/lineups", 150)["data"]
    if j["match_id"] != mid:
        raise ValueError()
    if j.get("confirmed") is True and j.get("type") in ("team_sheet", "played"):
        state = "confirmed"
    elif j.get("confirmed") is False and j.get("type") == "predicted":
        state = "predicted"
    else:
        return dict(state="pending", source="Soccer Data")
    out = {}
    for side, tid in [("home", h), ("away", a)]:
        v = j[side]
        if v["id"] != ids[tid]:
            raise ValueError()

        def people(items):
            return [
                person(
                    d,
                    tid,
                    "sd",
                    p["id"],
                    p["name"],
                    p.get("jersey_number"),
                    p.get("position"),
                )
                for p in items
            ]

        if state == "predicted" and not v.get("starting_xi"):
            return dict(state="pending", source="Soccer Data")
        subs = (
            people(v.get("substitutes", []))
            if state == "confirmed" and j.get("bench_available") is True
            else None
        )
        out[side] = lineup_side(people(v["starting_xi"]), subs, v.get("formation"))
    return dict(state=state, source="Soccer Data", **out)


def esp_lineups(d, h, a, when):
    t = clubs(d)
    expected = {"home": str(t[h]["espn"]), "away": str(t[a]["espn"])}

    def same(c):
        return (
            instant(c["date"]) == when
            and {p["homeAway"]: p["team"]["id"] for p in c["competitors"]} == expected
        )

    events = [
        e
        for e in get(ESPN + "/scoreboard?dates=" + when.strftime("%Y%m%d"), 900)[
            "events"
        ]
        if same(e["competitions"][0])
    ]
    if len(events) != 1:
        raise ValueError("Fixture mapping unavailable")
    eid = events[0]["id"]
    j = get(ESPN + "/summary?event=" + eid, 180)
    head = j["header"]
    c = head["competitions"][0]
    if head["id"] != eid or head["league"]["slug"] != "eng.1" or not same(c):
        raise ValueError()
    if c["status"]["type"]["state"] == "pre":
        return dict(state="pending", source="ESPN")
    out = {}
    for v in j.get("rosters", []):
        which = v["homeAway"]
        tid = h if which == "home" else a
        if v["team"]["id"] != expected[which]:
            raise ValueError()
        xi = []
        bench = []
        for p in v["roster"]:
            player = p["athlete"]
            (xi if p["starter"] else bench).append(
                person(
                    d,
                    tid,
                    "espn",
                    player["id"],
                    player["displayName"],
                    p.get("jersey"),
                    (p.get("position") or {}).get("displayName"),
                )
            )
        out[which] = lineup_side(xi, bench or None, v.get("formation"))
    if set(out) != {"home", "away"}:
        raise ValueError()
    return dict(state="confirmed", source="ESPN", **out)


@router.get("/{year}/lineups")
def lineups(year: int, home: int, away: int, kickoff: str):
    d = season(year)
    try:
        when = instant(kickoff)
    except errors:
        raise HTTPException(400, "Invalid kickoff") from None
    if (
        home == away
        or not {home, away}.issubset(clubs(d))
        or when.year not in (year, year + 1)
    ):
        raise HTTPException(400, "Invalid league fixture")
    if year == max(seasons()) and os.getenv("SOCCER_DATA_KEY"):
        try:
            return sd_lineups(d, home, away, when)
        except errors:
            pass
    try:
        return esp_lineups(d, home, away, when)
    except errors:
        raise HTTPException(503, "Lineup source unavailable") from None
