"""Read public ESPN EPL match reports in bulk. Cache completed reports by event ID."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen
import json

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1"


def utc(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return (
        (d if d.tzinfo else d.replace(tzinfo=timezone.utc))
        .astimezone(timezone.utc)
        .isoformat()
    )


def reports(matches, teams, cache):
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)

    def fetch(part, key, val):
        p = cache / (part + "-" + val + ".json")
        if p.is_file():
            return json.loads(p.read_bytes())
        with urlopen(f"{BASE}/{part}?{key}={val}", timeout=35) as resp:
            data = json.load(resp)
        # Daily schedules can change. Cache complete match reports only.
        if (
            part == "summary"
            and data["header"]["competitions"][0]["status"]["type"]["state"] == "post"
        ):
            tmp = p.with_suffix(".part")
            tmp.write_text(json.dumps(data, separators=(",", ":")))
            tmp.replace(p)
        return data

    def sides(c):
        return {p["homeAway"]: p for p in c["competitors"]}

    events = {}
    days = {utc(m["kickoff"])[:10].replace("-", "") for m in matches}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for scoreboard in pool.map(
            lambda day: fetch("scoreboard", "dates", day), sorted(days)
        ):
            for e in scoreboard["events"]:
                c = e["competitions"][0]
                pair = sides(c)
                events[
                    (
                        utc(c["date"]),
                        pair["home"]["team"]["id"],
                        pair["away"]["team"]["id"],
                    )
                ] = e["id"]

    def read(m):
        when = utc(m["kickoff"])
        h = str(teams[m["home"]]["espn"])
        a = str(teams[m["away"]]["espn"])
        eid = events.get((when, h, a))
        if not eid:
            return None
        j = fetch("summary", "event", eid)
        header = j["header"]
        c = header["competitions"][0]
        pair = sides(c)
        if (
            header["id"] != eid
            or header["league"]["slug"] != "eng.1"
            or utc(c["date"]) != when
            or c["status"]["type"]["state"] != "post"
            or [pair[w]["team"]["id"] for w in ["home", "away"]] != [h, a]
            or [int(pair[w]["score"]) for w in ["home", "away"]] != m["score"]
        ):
            return None
        return j

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(read, matches))
