"""Load server-owned strict fixture bindings for the packaged application."""
import os
from pathlib import Path
import sqlite3

from .collected_history import CollectedHistorySource, _accepted
from .freshness_policy import DATABASE as POLICY_DATABASE
from .saved_shap_binding import strict_json
from .strict_history import StrictFixtureSelection, StrictFixtureSource
from .transport_proof import TransportVerifier, instant


CONFIG_ENV = 'FYP_STRICT_FORECAST_CONFIG'
CONFIG_SCHEMA = 'strict-forecast-release-v1'


def _fields(value, expected):
    if type(value) is not dict or set(value) != set(expected.split()):
        raise ValueError('STRICT_RELEASE_CONFIG_INVALID')
    return value


def _path(root, value, *, directory=False):
    if type(value) is not str or not value.strip():
        raise ValueError('STRICT_RELEASE_CONFIG_INVALID')
    path = (root / value).resolve()
    if not (path.is_dir() if directory else path.is_file()):
        raise ValueError('STRICT_RELEASE_PATH_UNAVAILABLE')
    return path


def load_strict_source(configuration):
    """Build the offline fixture source using paths relative to the config or mounts."""
    path = Path(configuration).resolve()
    try:
        config = _fields(strict_json(path.read_bytes()),
                         'schema_version capture_directory transport completion_archive schedule_fixture_id fixtures')
    except (OSError, ValueError) as error:
        raise ValueError('STRICT_RELEASE_CONFIG_INVALID') from error
    if config['schema_version'] != CONFIG_SCHEMA:
        raise ValueError('STRICT_RELEASE_CONFIG_INVALID')
    root = path.parent
    capture = _path(root, config['capture_directory'], directory=True)
    _path(capture, 'captures.sqlite')

    transport = _fields(config['transport'], 'public_key ca_bundle')
    key = _path(root, transport['public_key'])
    roots = _path(root, transport['ca_bundle'])
    if any(path.is_relative_to(capture) for path in (key, roots)):
        raise ValueError('STRICT_RELEASE_TRANSPORT_INVALID')
    try:
        verifier = TransportVerifier(key, roots)
    except (OSError, ValueError, ImportError, TypeError) as error:
        raise ValueError('STRICT_RELEASE_TRANSPORT_INVALID') from error

    archive = _fields(config['completion_archive'], 'ledger binding_directory capture_directory')
    bindings = _path(root, archive['binding_directory'], directory=True)
    originals = _path(root, archive['capture_directory'], directory=True)
    _path(bindings, 'evidence.sqlite')
    _path(originals, 'archive.sqlite')
    completion = (_path(root, archive['ledger']), bindings, originals)

    fixtures = config['fixtures']
    if type(fixtures) is not list or not fixtures:
        raise ValueError('STRICT_RELEASE_CONFIG_INVALID')
    selections = {}
    for row in fixtures:
        _fields(row, 'provider_match_id information_cutoff_utc history_directory accepted_schedules freshness_policy')
        match_id = row['provider_match_id']
        if type(match_id) is not int or match_id <= 0 or match_id in selections:
            raise ValueError('STRICT_RELEASE_FIXTURE_INVALID')
        history = _path(root, row['history_directory'], directory=True)
        _path(history, 'history.sqlite')
        schedules = _path(root, row['accepted_schedules'])
        _path(schedules.parent, 'export-receipt.json')
        policy = _path(root, row['freshness_policy'], directory=True)
        _path(policy, POLICY_DATABASE)
        try:
            cutoff = instant(row['information_cutoff_utc'])
            document, accepted = _accepted(history)
            fixture = document['fixture']
            if fixture['provider_match_id'] != match_id or not (
                    instant(accepted) <= cutoff < instant(fixture['kickoff_at_utc'])):
                raise ValueError('STRICT_RELEASE_FIXTURE_INVALID')
        except (OSError, sqlite3.Error, TypeError, ValueError, KeyError) as error:
            raise ValueError('STRICT_RELEASE_FIXTURE_INVALID') from error
        source = CollectedHistorySource(capture, history_directory=history, accepted_schedules=schedules,
                                        freshness_policy=policy, completion_archive=completion, verifier=verifier)
        selections[match_id] = StrictFixtureSelection(source, cutoff)

    schedule_id = config['schedule_fixture_id']
    if type(schedule_id) is not int or schedule_id not in selections:
        raise ValueError('STRICT_RELEASE_FIXTURE_INVALID')
    return StrictFixtureSource(selections, schedule_source=selections[schedule_id].source)


def configured_strict_source():
    configuration = os.environ.get(CONFIG_ENV)
    return load_strict_source(configuration) if configuration is not None else None
