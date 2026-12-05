from contextlib import nullcontext
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace as NS
from uuid import uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from fyp_replay_api import league
from fyp_replay_api.league_stats import snapshot, rankings, CAT
from fyp_replay_api.development_history import HistoryService
from fyp_replay_api.development_history_db import PreviewStore
from fyp_replay_api.forecast_jobs import ForecastJobs, job_id
from fyp_replay_api.public_predictions import PublicPredictionService, router
from test_local_strict_history import document


def test_guest_reads_only_this_occurrence_after_admission(pg_database, document):
    store = PreviewStore(pg_database)
    history = HistoryService(True, store, read_enabled=True)
    service = PublicPredictionService(
        admission_store=store, allowed_records={str(uuid4()): "a" * 64}
    )
    app = FastAPI()
    app.include_router(router)
    app.state.public_predictions = service
    app.state.development_history = history
    rid = store.save(document, lambda: None)["record_id"]
    f = document["fixture"]
    path = f"/api/v1/saved-predictions/by-fixture/{f['provider_match_id']}"
    with TestClient(app) as c:
        assert c.get(path, params={"kickoff": f["kickoff_at_utc"]}).json() is None
        service.allow_general_view(rid, history)
        v = c.get(path, params={"kickoff": f["kickoff_at_utc"]}).json()
        assert (
            v["record_id"] == rid and v["publishable"] is False and len(v["tasks"]) == 3
        )
        assert c.get(path, params={"kickoff": "2099-01-01T00:00:00Z"}).json() is None
        assert (
            c.get(
                path.rsplit("/", 1)[0] + "/999999",
                params={"kickoff": f["kickoff_at_utc"]},
            ).json()
            is None
        )
        assert c.get(path, params={"kickoff": "invalid"}).status_code == 400


def test_exact_sort_zero_missing_and_partial():
    def p(pid, total, covered, games):
        return dict(
            id=pid,
            name=str(pid),
            clubs=[1],
            games=games,
            minutes_verified=True,
            values={"accurate_crosses": [total, covered]} if covered else {},
        )

    d = dict(
        season=2026,
        teams=[],
        updated="",
        matches=[],
        players=[
            p(1, 2, 3, 3),
            p(2, 4, 6, 6),
            p(3, 0, 3, 3),
            p(4, 9, 2, 3),
            p(5, 0, 0, 3),
        ],
    )
    rows = rankings(d, "players", "accurate_crosses")["rows"]
    assert [(r["id"], r["rank"]) for r in rows] == [(1, 1), (2, 1), (3, 3), (4, None)]


def test_snapshot_catalog():
    assert [len(CAT[x]) for x in ("players", "teams")] == [22, 20]
    for y in (2025, 2026):
        d = snapshot(y)
        assert len(d["teams"]) == 20 and len(
            set(m["key"] for m in d["matches"])
        ) == len(d["matches"])
        assert len(d["matches"]) == 380 if y == 2025 else len(d["matches"]) >= 114
    d = snapshot(2026)
    ids = {
        next(p["id"] for p in snapshot(y)["players"] if p["name"] == "Pascal Groß")
        for y in (2025, 2026)
    }
    assert len(ids) == 1
    assists = rankings(d, "players", "assists")["rows"]
    assert len({p["id"] for p in assists}) == len(assists)
    assert not rankings(d, "teams", "penalties_awarded")["rows"]
    assert any(r["rank"] == 1 for r in rankings(d, "players", "assists")["rows"])


@pytest.mark.parametrize(
    "kind,confirmed,state,bench",
    [
        ("predicted", False, "predicted", False),
        ("team_sheet", True, "confirmed", False),
        ("played", True, "confirmed", True),
        ("predicted", True, "pending", False),
    ],
)
def test_explicit_sheet_status(monkeypatch, kind, confirmed, state, bench):
    when = league.instant("2026-12-01T20:00:00Z")
    d = dict(players=[])
    monkeypatch.setattr(league, "sdteams", lambda _: {1: "h", 2: "a"})

    def get(url, ttl):
        if "/matches?" in url:
            return {
                "data": [
                    dict(
                        id="m",
                        competition_id=league.CID,
                        home_team={"id": "h"},
                        away_team={"id": "a"},
                        utc_date=when.isoformat(),
                    )
                ]
            }
        people = lambda prefix, count: [
            dict(id=prefix + str(i), name=prefix + str(i)) for i in range(count)
        ]
        parts = {
            s: dict(
                id=tid, starting_xi=people(tid, 11), substitutes=people("sub" + tid, 2)
            )
            for s, tid in [("home", "h"), ("away", "a")]
        }
        return {
            "data": dict(
                match_id="m",
                type=kind,
                confirmed=confirmed,
                bench_available=bench,
                **parts,
            )
        }

    monkeypatch.setattr(league, "get", get)
    r = league.sd_lineups(d, 1, 2, when)
    assert r["state"] == state
    if state != "pending":
        assert len(r["home"]["starters"]) == 11
        assert (len(r["home"]["bench"]) == 2) if bench else r["home"]["bench"] is None


@pytest.mark.parametrize(
    "case", ["valid", "missing", "changed", "manual", "late", "unavailable_schedule"]
)
def test_scheduled_job_reuses_eligible_receipt(case):
    now = datetime.now(timezone.utc)
    f = NS(
        season_id=1,
        provider_match_id=101,
        kickoff_at_utc=now + timedelta(hours=3),
        status="TIMED",
        home_team=NS(provider_id=1, name="Home"),
        away_team=NS(provider_id=2, name="Away"),
    )
    eid = job_id(f)
    stored = {}
    public = {}
    calls = []

    def generate(mid, scheduled_execution_id):
        calls.append(scheduled_execution_id)
        if case == "manual":
            return dict(state="complete", execution_id="manual")
        doc = dict(
            fixture=dict(
                provider_match_id=mid, kickoff_at_utc=f.kickoff_at_utc.isoformat()
            ),
            preview=dict(
                completed_at_utc=now.isoformat(),
                tasks={k: {"status": "computed"} for k in ("wdl", "ou", "goals")},
            ),
            evidence_kind="local_strict_prediction",
            local_strict_prediction={"snapshot_checks_passed": True},
        )
        stored[eid] = dict(
            record_id="saved",
            execution_id=eid,
            provider_match_id=mid,
            saved_at_utc=now.isoformat(),
            document=doc,
        )
        return dict(state="running", execution_id=eid)

    listing = NS(
        state="unavailable" if case == "unavailable_schedule" else "available",
        issue=None,
    )
    prev = NS(
        clock=lambda: f.kickoff_at_utc if case == "late" else now,
        status=lambda _: dict(state="idle"),
        generate=generate,
        wait_for_scheduled=lambda _: None,
        resolve=lambda _: (f, listing, "CHANGED" if case == "changed" else None),
    )
    prep = NS(
        needs_preparation=lambda _: False,
        inspect=lambda _: NS(snapshot_checks_passed=case != "missing", checks={}),
    )
    jobs = ForecastJobs(
        prev,
        prep,
        NS(store=NS(execution=stored.get)),
        NS(
            for_fixture=lambda *args: public or None,
            allow_general_view=lambda rid, _: public.update(id=rid),
        ),
        enabled=True,
    )
    jobs.claim = lambda _: nullcontext(True)
    jobs.process(f)
    if case == "valid":
        assert public["id"] == "saved"
        jobs.process(f)
        public.clear()
        jobs.process(f)
        assert calls == [eid] and public["id"] == "saved"
    else:
        assert not public


def test_new_archive_rescans_missing_fixture_without_manual_retry(caplog):
    now = datetime.now(timezone.utc)
    f = NS(provider_match_id=101, competition_code='PL', status='TIMED',
           kickoff_at_utc=now + timedelta(hours=4), home_team=NS(name='Home'), away_team=NS(name='Away'))
    listing = NS(items=[f], state='available', issue=None)
    preview = NS(clock=lambda: now, schedule=NS(fixtures=lambda: listing))
    jobs = ForecastJobs(preview, None, None, None, enabled=True)
    calls = []
    jobs.process = lambda fixture, retry: calls.append((fixture.provider_match_id, retry))
    jobs.record(f, 'failed', 'STRICT_SIGNED_TIME_COVERAGE_UPDATE_REQUIRED')
    jobs.tick()
    assert not calls
    jobs.archive_accepted()
    jobs.tick()
    jobs.tick()
    assert calls == [(101, False)]
    assert 'previously_available=' not in caplog.text
    jobs.record(f, 'available')
    with caplog.at_level('INFO', logger='uvicorn.error'):
        jobs.tick()
    assert 'previously_available=101' in caplog.text
    assert calls == [(101, False)]

def test_scheduled_claim_outlasts_the_database_idle_default(pg_database):
    from time import sleep
    from types import SimpleNamespace

    def connect_with_short_idle_timeout():
        connection = pg_database.connect()
        connection.execute("SET idle_in_transaction_session_timeout = '300ms'")
        connection.commit()
        return connection

    database = SimpleNamespace(connect=connect_with_short_idle_timeout)
    history = SimpleNamespace(store=SimpleNamespace(database=database))
    jobs = ForecastJobs(None, None, history, None, enabled=True)
    with jobs.claim(560681) as acquired:
        assert acquired
        sleep(0.6)
        with jobs.claim(560681) as duplicate:
            assert not duplicate
    with jobs.claim(560681) as reacquired:
        assert reacquired
