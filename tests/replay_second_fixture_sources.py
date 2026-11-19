"""Compose the two local strict fixture bindings over their shared authenticated captures."""
import json
from pathlib import Path

from fyp_replay_api.collected_history import CollectedHistorySource
from fyp_replay_api.source_archive import _utc
from fyp_replay_api.strict_history import StrictFixtureSelection, StrictFixtureSource


def build_source(second_report_dir):
    second = Path(second_report_dir).resolve()
    reports = second.parent
    captures = reports/'strict-source-authentication-560643-20261118-01'
    first = reports/'strict-joint-560643-20261119-01'
    completion = (reports/'strict-completion-ledger-20261118-01/ledger.sqlite3',
                  reports/'strict-completion-bindings-20261118-01',
                  reports/'oddspapi-fixtures-20261118-01')
    older = CollectedHistorySource(captures, accepted_schedules=first/'accepted-schedules.json',
                                  freshness_policy=reports/'strict-freshness-cycle-560643-20261118-01/policy',
                                  completion_archive=completion)
    newer = CollectedHistorySource(captures, history_directory=second/'history',
                                  accepted_schedules=second/'accepted-schedules.json',
                                  freshness_policy=second/'policy', completion_archive=completion)

    def selection(source, cutoff_file):
        receipt = json.loads(cutoff_file.read_bytes())
        return StrictFixtureSelection(source, _utc(receipt['information_cutoff_utc']))

    return StrictFixtureSource({
        560642: selection(newer, second/'cutoff.json'),
        560643: selection(older, captures/'cutoff.json'),
    }, schedule_source=newer)
