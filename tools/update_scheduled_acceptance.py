"""Rebuild the Chapter 5 addendum from retained receipts and scheduler observations."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from docx import Document
from record_scheduled_sync import FIRST_DAILY, MYT, ROOT, save, schedule_info

OUTPUT = Path.home() / 'Documents/ChatGPT/EPL-acceptance-20261202'
RUNTIME = Path(os.environ['LOCALAPPDATA']) / 'epl-fyp-live'


def read(path):
    return json.loads(path.read_bytes()) if path.is_file() else {}


def local(value):
    return datetime.fromisoformat(value).astimezone(MYT).strftime('%d %b %Y %H:%M:%S MYT')


def observed_dispatch(planned, start, snapshots):
    # Accept a trigger recorded by the scheduler, not a collector's self-description.
    for snapshot in snapshots:
        events = [snapshot.get('last_dispatch')] + [r['at'] for r in snapshot.get('recent_run_events', [])]
        for event in filter(None, events):
            when = datetime.fromisoformat(event)
            if planned - timedelta(minutes=15) <= when < planned + timedelta(hours=3):
                if not start or when <= datetime.fromisoformat(start['collector_started_at']) + timedelta(minutes=1):
                    return event


def main():
    scheduler = schedule_info()
    now = datetime.fromisoformat(scheduler['observed_at'])
    target = OUTPUT/'Scheduled acceptance.json'
    previous = read(target)
    initial = previous.get('initial_schedule', scheduler)
    past = {s['planned_at']: s for s in previous.get('slots', [])}
    old = read(OUTPUT/'Model automation evidence.json')
    # Keep the old plan as a historical observation, including the undelivered 17:15 slot.
    history = [dict(s) for s in past.values() if datetime.fromisoformat(s['planned_at']) < FIRST_DAILY]
    for entry in history:
        if entry['state'] == 'scheduled' and not entry['timer_dispatch_at'] and not entry['collector_started_at']:
            entry['state'] = 'superseded'
    slots = []
    planned = FIRST_DAILY
    horizon = max(now, datetime.fromisoformat(scheduler['next_planned'])) if scheduler.get('next_planned') else now
    while planned <= horizon:
        key = planned.isoformat()
        directory = ROOT / planned.strftime('%Y%m%d-%H%M-MYT')
        start = read(directory/'start.json')
        receipt = read(directory/'receipt.json')
        proof = read(directory/'after-scan.json') or read(directory/'public-proof.json')
        guests = read(directory/'guest-status.json')
        event = past.get(key, {}).get('timer_dispatch_at') or observed_dispatch(
            planned, start, [start.get('scheduler', {}), scheduler])
        if start:
            state = receipt.get('state', 'collector_started_no_receipt')
        elif event:
            state = 'timer_dispatch_observed_no_collector_start'
        elif scheduler.get('schedule_read_error') or not scheduler.get('status'):
            state = 'scheduler_state_unavailable'
        elif planned > now:
            state = 'scheduled'
        elif now < planned + timedelta(minutes=15):
            state = 'awaiting_dispatch_evidence'
        else:
            state = 'no_timer_start_observed'
        slots.append(dict(planned_at=key, timer_dispatch_at=event, state=state,
                          collector_started_at=start.get('collector_started_at'), receipt=receipt,
                          publication=proof, guest_checks=guests or [],
                          runtime_observations=read(directory/'runtime-observations.json').get('observations', []),
                          evidence_directory=str(directory) if directory.exists() else None))
        planned += timedelta(days=1)
    signed = old['signed_commissioning_run']
    before = sorted(RUNTIME.glob('560663-before-timer-*.json'))
    first_run = next((s for s in slots if s['timer_dispatch_at'] and s['collector_started_at']), None)
    accepted = [s for s in slots if s['timer_dispatch_at'] and s['receipt'].get('new_archive')]
    complete_archives = [s for s in accepted if not s['receipt']['audit']['missing']]
    published = [s for s in accepted if s['publication']]
    evidence = dict(initial_schedule=initial, scheduler=scheduler, slots=history + slots,
                    daily_schedule_first_observed=previous.get('daily_schedule_first_observed', scheduler),
                    manual_commissioning=signed, previous_worker=old['deployed_worker'],
                    old_archive_ack=old['signed_import_already_active'],
                    incomplete_archive_rejection=old['signed_import_incomplete'],
                    before_timer_browser=read(before[-1]) if before else old['live_browser'],
                    first_timer=first_run and first_run['timer_dispatch_at'],
                    first_new_archive=complete_archives[0]['receipt']['import'] if complete_archives else None,
                    first_publication=published[0]['publication'] if published else None)
    save(target, evidence)
    doc = Document(OUTPUT/'Model automation follow-up.docx')
    doc.add_page_break()
    doc.add_heading('Chapter 5  Scheduled acceptance observations', 1)
    doc.add_paragraph('Times in this addendum use Malaysia time (UTC+8). The Windows timer, '
                      'the signed archive import and the Render forecast worker have separate receipts.')
    doc.add_heading('Starting evidence', 2)
    doc.add_paragraph('At ' + local(signed['checked_at_utc']) + ', the commissioning run matched 120 of '
                      '121 completed fixtures. The CSV lacked Coventry City v Ipswich Town (560668) on '
                      '1 December. The 110-match archive received an already-accepted acknowledgement. '
                      'Render rejected the incomplete replacement with HTTP 409.')
    ui = evidence['before_timer_browser']
    doc.add_paragraph('An anonymous visitor opened Liverpool v Sunderland (560663) through Upcoming '
                      'matches at ' + local(ui.get('checked_at_utc') or ui['at']) +
                      '. The fixture request returned HTTP 200 and the page displayed no public prediction.')
    doc.add_heading('Observed outcomes', 2)
    doc.add_paragraph('First daily 10:00 timer launch: ' + (local(evidence['first_timer']) if first_run else
                      'awaiting a scheduler dispatch and a matching collector start.'))
    a = evidence['first_new_archive']
    doc.add_paragraph('First complete new archive: ' + (f"{a['receipt']['completed_matches']} completed matches, "
                      f"accepted {local(a['receipt']['accepted_at_utc'])}. SHA-256 {a['receipt']['archive_sha256']}."
                      if a else 'awaiting a new signed collection accepted by Render.'))
    p = evidence['first_publication']
    doc.add_paragraph('First new public forecast traced to a daily upload: ' + (f"fixture {p['match_id']}, execution "
                      f"{p['execution_id']}, record {p['record_id']}. The model completed at {local(p['completed'])}, "
                      f"the database saved it at {local(p['saved'])} and kickoff was scheduled for "
                      f"{local(p['kickoff'])}. Later scan result: {p['phase'].replace('_', ' ')}." if p
                      else 'awaiting linked worker, database and anonymous browser evidence.'))
    doc.add_heading('Timer observations', 2)
    descriptions = {'scheduled':'scheduled, awaiting dispatch', 'incomplete_results':'collector ran; source results incomplete',
                    'no_timer_start_observed':'no timer start observed', 'accepted':'collector received an import receipt'}
    descriptions['superseded'] = 'superseded before dispatch by the daily 10:00 schedule'
    for s in history + slots:
        r = s['receipt']
        details = descriptions.get(s['state'], s['state'].replace('_', ' '))
        if s['timer_dispatch_at']:
            details += '; timer dispatched at ' + local(s['timer_dispatch_at'])
        if s['collector_started_at']:
            details += '; collector started at ' + local(s['collector_started_at'])
        if r.get('audit'):
            details += f". Matched {r['matched_scores']} of {r['audit']['finished']} fixtures"
            missing = [str(m['match_id']) for m in r['audit']['missing']]
            if missing:
                details += '. Missing: ' + ', '.join(missing)
        if r.get('new_archive'):
            archive = r['import']['receipt']
            details += '. Render accepted the signed archive at ' + local(archive['accepted_at_utc'])
        guests = s.get('guest_checks', [])
        if guests:
            existing = sum(x['saved_before_today_import'] for x in guests)
            available = sum(x['public'] for x in guests)
            details += (f'. Anonymous browser checks found {available} public records for {len(guests)} fixtures. '
                        f'{existing} records predated this import')
        doc.add_paragraph(local(s['planned_at']) + ' — ' + details + '.')
        for observation in s.get('runtime_observations', []):
            doc.add_paragraph(observation['summary'])
    dest = OUTPUT/'Scheduled acceptance.docx'
    temporary = dest.with_suffix('.tmp.docx')
    doc.save(temporary)
    temporary.replace(dest)
    print(target, dest)


if __name__ == '__main__':
    main()
