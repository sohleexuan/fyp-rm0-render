"""Record a Codex timer dispatch separately from collection and Render acceptance."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys

MYT = timezone(timedelta(hours=8))
FIRST_DAILY = datetime(2026, 12, 3, 10, tzinfo=MYT)
ROOT = Path(os.environ['LOCALAPPDATA']) / 'epl-fyp-live' / 'scheduled'
AUTOMATION = 'automation'


def iso_ms(value):
    return datetime.fromtimestamp(value / 1000, MYT).isoformat() if value is not None else None


def schedule_info():
    result = {'observed_at': datetime.now(MYT).isoformat(), 'automation_id': AUTOMATION}
    db = Path.home() / '.codex/sqlite/codex.db'
    try:
        with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=3) as c:
            row = c.execute('SELECT status,last_run_at,next_run_nominal_at,next_run_at,target_thread_id,rrule '
                            'FROM automations WHERE id=?', (AUTOMATION,)).fetchone()
            if row:
                result.update(status=row[0], last_dispatch=iso_ms(row[1]), next_planned=iso_ms(row[2]),
                              next_dispatch_target=iso_ms(row[3]), target_chat=row[4], recurrence=row[5],
                              schedule_timezone='Asia/Kuala_Lumpur')
            events = c.execute('SELECT status,created_at FROM automation_runs WHERE automation_id=? '
                               'ORDER BY created_at DESC LIMIT 12', (AUTOMATION,)).fetchall()
            result['recent_run_events'] = [{'state': state, 'at': iso_ms(at)} for state, at in events]
    except sqlite3.Error as error:
        result['schedule_read_error'] = type(error).__name__
    return result


def save(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    temp.replace(path)


def scheduled_run(slot):
    planned = datetime.fromisoformat(slot)
    if planned.utcoffset() is None:
        raise ValueError('Include the scheduled time zone')
    planned = planned.astimezone(MYT)
    now = datetime.now(MYT)
    if planned < FIRST_DAILY or planned.time() != FIRST_DAILY.time():
        raise ValueError('Use the daily 10:00 Malaysia slot starting 3 December 2026')
    if planned > now + timedelta(minutes=15) or now >= planned + timedelta(days=1):
        raise ValueError('This slot is not due')
    path = ROOT / planned.strftime('%Y%m%d-%H%M-MYT')
    try:
        path.mkdir(parents=True)
    except FileExistsError:
        print('Slot already reserved. Inspect its start.json and receipt.json:', path)
        return 2
    report = dict(planned_at=planned.isoformat(), collector_started_at=now.isoformat(),
                  trigger='Codex heartbeat', scheduler=schedule_info(), state='started')
    save(path/'start.json', report)
    try:
        from refresh_model_archive import refresh
        refresh(path, report)
        uploaded = report.get('import', {}).get('receipt', {})
        report['new_archive'] = bool(report.get('import', {}).get('http') == 200
                                     and uploaded.get('source') == 'postgres'
                                     and uploaded.get('already_accepted') is False
                                     and uploaded.get('accepted_at_utc') and uploaded.get('archive_sha256'))
    except Exception as error:
        code = getattr(error, 'code', None)
        report.update(state='failed', error=code if isinstance(code, (int, str)) else type(error).__name__)
    if 'audit' in report:
        audit = report['audit']
        report['matched_scores'] = audit['finished'] - len(audit['missing']) - len(audit['conflicting_scores'])
    report['finished_at'] = datetime.now(MYT).isoformat()
    save(path/'receipt.json', report)
    print(path/'receipt.json', report['state'])
    return int(report['state'] in ('failed', 'import_failed'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--inspect', action='store_true')
    group.add_argument('--scheduled-for', help='Actual heartbeat only. Nominal ISO time with its offset.')
    args = parser.parse_args()
    if args.inspect:
        print(json.dumps(schedule_info(), ensure_ascii=False, indent=2))
    else:
        sys.exit(scheduled_run(args.scheduled_for))
