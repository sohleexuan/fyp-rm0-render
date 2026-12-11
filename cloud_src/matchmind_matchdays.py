"""Public matchday scorebook, backed by published results and admitted forecasts."""

from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Annotated
import csv
import json

from fastapi import APIRouter, Body, Query, Request
from pydantic import StringConstraints

from fyp_replay_api.development_history_db import HistoryError
from fyp_replay_api.public_predictions import PublicReadError
from fyp_replay_api.upcoming import project


DATA = Path(__file__).resolve().parent
KUALA_LUMPUR = timezone(timedelta(hours=8))
RESULT_FIELDS = (
    'home_goals', 'away_goals', 'home_shots', 'away_shots',
    'home_shots_on_target', 'away_shots_on_target',
)
router = APIRouter(prefix='/api/matchdays')


def _match_id(season, home, away):
    return f"EPL_{season.replace('/', '_')}_{home}_{away}"


def _instant(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


@lru_cache(maxsize=1)
def _current():
    return json.loads((DATA / 'matchmind_current_results.json').read_bytes())


@lru_cache(maxsize=1)
def _scores():
    by_day = defaultdict(list)
    with (DATA / 'matchmind_history.csv').open(encoding='utf-8', newline='') as source:
        for row in csv.DictReader(source):
            day = row.pop('match_date')
            row.update({key: int(row[key]) if row[key] else None for key in RESULT_FIELDS})
            by_day[day].append(dict(row, status='FINISHED'))
    current = _current()
    season, clubs = current['season'], current['clubs']
    for row in current['fixtures']:
        home, away = row['home_team_id'], row['away_team_id']
        day = _instant(row['kickoff']).astimezone(KUALA_LUMPUR).date().isoformat()
        by_day[day].append(dict(
            {key: row[key] for key in RESULT_FIELDS},
            match_id=_match_id(season, home, away), season=season, status='FINISHED',
            kickoff=row['kickoff'], home_team_id=home, away_team_id=away,
            home_team_name=clubs[home], away_team_name=clubs[away],
            provider_match_id=row['provider_match_id'], result_source='fpl_core_insights',
        ))
    return dict(by_day)


def _retained_season(schedule):
    results = getattr(schedule, 'results', None)
    anchor = getattr(schedule, 'anchor', None)
    if results is None or anchor is None:
        return {}
    cached = results.read_cached(anchor)
    if cached.payload is None:
        return {}
    items, _ = project(cached.payload, schedule.aliases)
    return {f.provider_match_id: (f, cached.summary.fetched_at_utc) for f in items}


@lru_cache(maxsize=8)
def _calendar_fixtures(schedule, minute):
    # The accepted schedule remains authoritative inside its published window.
    # Beyond that window, the retained season inventory supplies dated fixtures.
    try:
        retained = _retained_season(schedule)
    except (HistoryError, OSError, ValueError):
        retained = {}
    try:
        view = schedule.fixtures()
    except (HistoryError, OSError, ValueError):
        view = None
    if view is not None and view.state != 'unavailable':
        retained = {
            mid: entry for mid, entry in retained.items()
            if not _inside_window(entry[0], view)
        }
        retained.update({f.provider_match_id: (f, view.retrieved_at_utc) for f in view.items})

    current = _current()
    clubs, provider_clubs = current['clubs'], current['provider_clubs']
    all_rows = defaultdict(list)
    for fixture, observed in retained.values():
        when = fixture.kickoff_at_utc or fixture.provider_utc_date
        if (when is None or when < minute or fixture.status == 'CANCELLED'
                or fixture.season_label != current['season']):
            continue
        home = provider_clubs.get(str(fixture.home_team.provider_id))
        away = provider_clubs.get(str(fixture.away_team.provider_id))
        if home is None or away is None or home == away:
            continue
        day = when.astimezone(KUALA_LUMPUR).date().isoformat()
        row = dict.fromkeys(RESULT_FIELDS)
        row.update(match_id=_match_id(fixture.season_label, home, away), season=fixture.season_label,
                   status=fixture.status, home_team_id=home, away_team_id=away,
                   home_team_name=clubs[home], away_team_name=clubs[away],
                   kickoff=fixture.kickoff_at_utc.isoformat() if fixture.kickoff_at_utc else None,
                   provider_match_id=fixture.provider_match_id)
        if observed is not None:
            row['schedule_as_of'] = observed.isoformat()
        all_rows[day].append((when, row))
    return {day: [row for _, row in sorted(rows, key=lambda entry: entry[0])]
            for day, rows in all_rows.items()}


def _inside_window(fixture, view):
    when = fixture.kickoff_at_utc or fixture.provider_utc_date
    return when is not None and view.window_start_date <= when.date() < view.window_end_date_exclusive


def _load_forecast(state, fixture):
    provider_id, kickoff = fixture.get('provider_match_id'), fixture.get('kickoff')
    if provider_id is None or kickoff is None:
        return None, 'unavailable'
    try:
        record = state.public_predictions.for_fixture(provider_id, _instant(kickoff), state.development_history)
        if record is None:
            return None, 'available'
        tasks = record['tasks']
        if any(tasks[key]['status'] != 'computed' for key in ('wdl', 'ou', 'goals')):
            return None, 'available'
        scorelines = tasks['goals']['output']['top_scorelines']
        if not scorelines:
            return None, 'available'
        models = {key: dict(task['model'], artifact_sha256=None) for key, task in tasks.items()}
        for key in ('wdl', 'ou'):
            output = tasks[key]['output']
            models[key]['probabilities'] = dict(zip(output['labels'], output['probabilities'], strict=True))
        score = max(scorelines, key=lambda line: line['probability'])
        models['goals']['scoreline'] = dict(home=score['home_goals'], away=score['away_goals'], probability=score['probability'])
        return dict(record_id=record['record_id'], saved_at=record['saved_at_utc'],
                    generated_at=record['generated_at_utc'], kickoff=kickoff, models=models), 'available'
    except (HistoryError, PublicReadError, OSError, KeyError, TypeError, ValueError):
        return None, 'unavailable'


def _matches(request, day, team, show_today, *, match_id=None, favourites=None):
    state = request.app.state
    now = datetime.now(timezone.utc)
    today = now.astimezone(KUALA_LUMPUR).date().isoformat()
    upcoming = _calendar_fixtures(state.upcoming_service, now.replace(second=0, microsecond=0))
    archive = _scores()
    completed = {row['match_id'] for rows in archive.values() for row in rows}
    seasons, matching = defaultdict(set), {}
    term = team.strip().casefold()
    for match_day in archive.keys() | upcoming.keys():
        rows = [*archive.get(match_day, ())]
        rows.extend(row for row in upcoming.get(match_day, ()) if row['match_id'] not in completed)
        for item in rows:
            seasons[match_day[:7]].add(item['season'])
        selected_rows = [item for item in rows if (favourites is None or item['match_id'] in favourites)
                         and (not term or any(term in item[f'{side}_team_name'].casefold() for side in ('home', 'away')))]
        if selected_rows:
            matching[match_day] = selected_rows

    dates = sorted(matching)
    requested = day.isoformat() if day else today
    if match_id:
        requested = next((d for d, rows in matching.items() if any(row['match_id'] == match_id for row in rows)), requested)
    selected = dates[min(bisect_left(dates, requested), len(dates) - 1)] if dates else requested
    if show_today:
        selected = today
    fixtures, forecast_status = matching.get(selected, []), 'unavailable'
    if match_id:
        for index, fixture in enumerate(fixtures):
            if fixture['match_id'] == match_id:
                record, forecast_status = _load_forecast(state, fixture)
                if record is not None:
                    fixtures[index] = dict(fixture, forecasts=[record])
                break
    return dict(dates=dates, today=today, day=selected, fixtures=fixtures, forecast_status=forecast_status,
                seasons_by_month={month: sorted(values) for month, values in seasons.items()})


@router.get('/')
def matchday(request: Request, day: date | None = None, team: str = Query('', max_length=80),
             show_today: bool = False, match_id: str | None = Query(None, max_length=120)):
    return _matches(request, day, team, show_today, match_id=match_id)


FavouriteId = Annotated[str, StringConstraints(max_length=120)]


@router.post('/favourites')
def favourite_matchday(request: Request, fixture_ids: Annotated[list[FavouriteId], Body(max_length=5000)],
                       day: date | None = None, team: str = Query('', max_length=80), show_today: bool = False):
    return _matches(request, day, team, show_today, favourites=set(fixture_ids))
