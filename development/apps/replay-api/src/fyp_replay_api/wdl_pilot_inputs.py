"""Fixed-size WDL CSV prefix export; stdlib only, no football feature computation."""
from collections import Counter
from datetime import date,datetime,timezone
import csv
import hashlib
import math
import os
from pathlib import Path
import shutil
import tempfile
from .controlled_models import canonical,digest,sha
from .wdl_history import SUBSET,LINEAGE,POLICY,validate_history,history_digest

CORE=('form_ppg_5','goals_for_avg_5','goals_against_avg_5','venue_ppg_5',
      'venue_goals_for_avg_5','venue_goals_against_avg_5','season_ppg','rest_days_epl','opponent_strength_avg_5')
C=[s+'_'+f for s in ('home','away') for f in CORE]+['form_ppg_diff','season_ppg_diff','rest_days_epl_diff']
EXPERIMENTAL=[s+'_'+f for s in ('home','away') for f in ('shots_avg_5','shots_on_target_avg_5','opponent_adjusted_ppg_5')]
QUALITY=('general_history_count','venue_history_count','opponent_history_count','season_history_count','max_history_date')
FEATURE_FIELDS=['match_id','season','match_date','home_team_id','away_team_id','feature_as_of','availability_basis']+C+EXPERIMENTAL+[
    s+'_'+f for s in ('home','away') for f in QUALITY]+['core_feature_missing_count','experimental_feature_missing_count','feature_missing_count','core_ready']
MATCH_FIELDS=['match_id','competition_id','season','match_date','kickoff_time_source','kickoff_at_utc','time_precision',
    'home_team_id','away_team_id','home_team_name','away_team_name','home_goals','away_goals','result','result_derived',
    'home_shots','away_shots','home_shots_on_target','away_shots_on_target','source_file','source_row']
HEADERS={'splits.csv':['match_id','season','match_date','split','split_status'],'features.csv':FEATURE_FIELDS,
    'matches.csv':MATCH_FIELDS,'labels.csv':['match_id','home_goals','away_goals','result','over_2_5']}
ROWS=3420
MAX_BYTES=4*1024*1024
MAX_LINE=8192
TRAIN_SEASONS=[f'{y}/{str(y+1)[-2:]}' for y in range(2015,2023)]


def safe(path):
    path=Path(path).absolute()
    for p in (path,*path.parents):
        if p.is_symlink() or p.exists() and getattr(p.lstat(),'st_file_attributes',0)&0x400:raise ValueError('WDL_EXPORT_REDIRECTED_PATH')
    return path


def read_prefix(path,header):
    """Exactly header + 3420 single-line records. Never inspect the next byte."""
    path=safe(path);captured=bytearray();rows=[];started=datetime.now(timezone.utc).isoformat()
    with path.open('rb',buffering=0) as stream:
        before=os.fstat(stream.fileno())
        def line():
            raw=bytearray()
            while True:
                b=stream.read(1)
                if not b:raise ValueError('WDL_EXPORT_TRUNCATED_PREFIX')
                raw.extend(b);captured.extend(b)
                if len(raw)>MAX_LINE or len(captured)>MAX_BYTES:raise ValueError('WDL_EXPORT_READ_LIMIT')
                if b==b'\n':break
            if b'\x00' in raw:raise ValueError('WDL_EXPORT_INVALID_CSV')
            value=next(csv.reader([raw.decode('utf-8-sig').rstrip('\r\n')],strict=True))
            if any('\n' in v or '\r' in v for v in value):raise ValueError('WDL_EXPORT_INVALID_CSV')
            return value
        if line()!=header:raise ValueError('WDL_EXPORT_SCHEMA_MISMATCH')
        for _ in range(ROWS):
            values=line()
            if len(values)!=len(header):raise ValueError('WDL_EXPORT_SCHEMA_MISMATCH')
            rows.append(dict(zip(header,values,strict=True)))
        after=os.fstat(stream.fileno());offset=stream.tell()
        stable=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
        if stable(before)!=stable(after) or stable(after)!=stable(path.stat()) or offset!=len(captured):raise ValueError('WDL_EXPORT_SOURCE_CHANGED')
    return rows,dict(rows=ROWS,prefix_bytes=offset,prefix_sha256=hashlib.sha256(captured).hexdigest(),
        read_started_at_utc=started,read_completed_at_utc=datetime.now(timezone.utc).isoformat(),
        source_size_metadata=before.st_size,source_mtime_ns_metadata=before.st_mtime_ns,
        source_file_identity=[before.st_dev,before.st_ino],suffix_bytes_read=0,whole_file_hash_verified=False)


def integer(value):
    if not isinstance(value,str) or not value.isascii() or not value.isdigit():raise ValueError('WDL_EXPORT_INTEGER_INVALID')
    return int(value)


def number(value):
    if value=='':return None
    parsed=float(value)
    if not math.isfinite(parsed):raise ValueError('WDL_EXPORT_NONFINITE_FEATURE')
    return parsed


def build_export(spec,source,target,grant,*,enabled=False):
    """Trusted injected filesystem seam; public tools supply only fixed paths.

    Tests call this with authored temporary CSVs. It grants no execution authority.
    """
    if enabled is not True:raise ValueError('WDL_PILOT_EXPORT_DISABLED')
    if (not isinstance(grant,dict) or not isinstance(grant.get('authorization_id'),str) or not grant['authorization_id'].strip()
        or not isinstance(grant.get('authorized_identity'),str) or not grant['authorized_identity'].strip()
        or not sha(grant.get('source_qualification_sha256'))):raise ValueError('WDL_PILOT_INPUT_AUTHORIZATION_MISSING')
    from .wdl_training_contract import validate_subsets,FILES
    if spec['feature_names']!=C:raise ValueError('WDL_EXPORT_FEATURE_ORDER')
    tables={};captures={}
    for name,header in HEADERS.items():tables[name],captures[name]=read_prefix(Path(source)/name,header)
    parts={'train':[],'validation_selection':[]};seen=set();seasons=Counter();role_counts=Counter();previous=None
    # Only counts/last dates are checked. No football feature is recomputed.
    prior={};pending=[];current_day=None
    for s,f,m,label in zip(*(tables[n] for n in HEADERS),strict=True):
        mid=s['match_id'];season=s['season'];day=s['match_date'];parsed=date.fromisoformat(day)
        if (not mid or mid.strip()!=mid or len(mid)>200 or mid in seen or season not in [*TRAIN_SEASONS,'2023/24']
            or parsed.isoformat()!=day or not date(int(season[:4]),7,1)<=parsed<=date(int(season[:4])+1,8,31)):raise ValueError('WDL_EXPORT_MEMBERSHIP_INVALID')
        key=(season,day,mid)
        if previous is not None and key<=previous:raise ValueError('WDL_EXPORT_ORDER_INVALID')
        if any(row['match_id']!=mid for row in (f,m,label)) or any(row[k]!=s[k] for row in (f,m) for k in ('season','match_date')):raise ValueError('WDL_EXPORT_ALIGNMENT_INVALID')
        if m['competition_id']!='EPL' or any(m[k]!=f[k] or not m[k] for k in ('home_team_id','away_team_id')) or m['home_team_id']==m['away_team_id']:raise ValueError('WDL_EXPORT_TEAM_INVALID')
        if s['split']!=('train' if season in TRAIN_SEASONS else 'validation'):raise ValueError('WDL_EXPORT_SPLIT_INVALID')
        if f['feature_as_of']!=day+' start-of-date; source calendar' or f['availability_basis']!='reconstructed_prior_date_not_publication_verified':raise ValueError('WDL_EXPORT_HISTORY_UNKNOWN')
        if current_day!=(season,day):
            for team,last in pending:
                count,_=prior.get(team,(0,None));prior[team]=(count+1,last)
            pending=[];current_day=(season,day)
        h,a=integer(label['home_goals']),integer(label['away_goals'])
        outcome='H' if h>a else 'A' if h<a else 'D'
        if (label['result']!=outcome or integer(label['over_2_5'])!=int(h+a>=3)
            or any(m[k]!=label[k] for k in ('home_goals','away_goals','result'))):raise ValueError('WDL_EXPORT_LABEL_INVALID')
        values=[number(f[n]) for n in C];history={}
        for side in ('home','away'):
            count=integer(f[side+'_season_history_count']);last=f[side+'_max_history_date'] or None
            team=(season,m[side+'_team_id'])
            if (count,last)!=prior.get(team,(0,None)):raise ValueError('WDL_EXPORT_HISTORY_UNKNOWN')
            general=integer(f[side+'_general_history_count']);venue=integer(f[side+'_venue_history_count']);opposed=integer(f[side+'_opponent_history_count'])
            if general!=min(count,5) or not 0<=venue<=general or not 0<=opposed<=general:raise ValueError('WDL_EXPORT_HISTORY_UNKNOWN')
            if venue==0 and any(f[side+'_'+n]!='' for n in CORE[3:6]):raise ValueError('WDL_EXPORT_HISTORY_UNKNOWN')
            if opposed==0 and f[side+'_opponent_strength_avg_5']!='':raise ValueError('WDL_EXPORT_HISTORY_UNKNOWN')
            history[side]=dict(season_history_count=count,last_history_date=last);pending.append((team,day))
        last_dates=[h['last_history_date'] for h in history.values() if h['last_history_date'] is not None]
        row=dict(match_id=mid,season=season,match_date=day,result=outcome,values=values,history=history,max_history_date=max(last_dates) if last_dates else None)
        validate_history(row,C)
        role='train' if season in TRAIN_SEASONS else 'validation_selection' if day>='2024-01-01' else 'unused_calibration'
        if role in parts:parts[role].append(row)
        role_counts[role]+=1;seasons[season]+=1;seen.add(mid);previous=key
    if seasons!=dict.fromkeys([*TRAIN_SEASONS,'2023/24'],380) or role_counts!={'train':3040,'validation_selection':184,'unused_calibration':196}:raise ValueError('WDL_EXPORT_COUNTS_INVALID')
    spec['subset_schema_version']=SUBSET;spec['history_policy']=POLICY;spec['input_hashes']={};bodies={};associations={}
    for role,rows in parts.items():
        bodies[role]=canonical(dict(schema_version=SUBSET,role=role,feature_names=C,rows=rows))
        spec['input_hashes'][role]=hashlib.sha256(bodies[role]).hexdigest()
        associations[role]=dict(sha256=spec['input_hashes'][role],rows=len(rows),
            roster_sha256=digest([[r['match_id'],r['season'],r['match_date']] for r in rows]),history_sha256=history_digest(rows))
    bodies['lineage']=canonical(dict(schema_version=LINEAGE,dataset_snapshot_id=spec['dataset_snapshot_id'],
        parent_dataset_hashes=spec['parent_dataset_hashes'],feature_configuration_sha256=spec['feature_configuration_sha256'],
        split_source_sha256=spec['split_source_sha256'],history_policy=POLICY,partitions=associations,
        capture=captures,input_authorization_id=grant['authorization_id'],authorized_identity=grant['authorized_identity'],
        source_qualification_sha256=grant['source_qualification_sha256'],
        provenance_limit='Captured aligned prefix; recorded whole-file hashes not reverified; original publication/membership not independently authenticated.'))
    spec['input_hashes']['lineage']=hashlib.sha256(bodies['lineage']).hexdigest()
    validate_subsets(spec,bodies)
    manifest=dict(schema_version='wdl-pilot-export-v1',scope='training_and_validation_selection_only',
        input_hashes=spec['input_hashes'],history_policy=POLICY,capture=captures,qualification='not_model_qualification')
    target=safe(target)
    if target.exists():raise ValueError('WDL_EXPORT_EXISTS')
    target.parent.mkdir(parents=True,exist_ok=True);lock=target.with_name(target.name+'.lock');fd=None;temporary=None
    try:
        fd=os.open(lock,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        if target.exists():raise ValueError('WDL_EXPORT_EXISTS')
        temporary=Path(tempfile.mkdtemp(prefix='wdl-export-',dir=target.parent))
        for key,name in FILES.items():(temporary/name).write_bytes(bodies[key])
        (temporary/'export-manifest.json').write_bytes(canonical(manifest))
        os.rename(temporary,target);temporary=None
    finally:
        if temporary is not None:shutil.rmtree(temporary)
        if fd is not None:os.close(fd);lock.unlink()
    return manifest
