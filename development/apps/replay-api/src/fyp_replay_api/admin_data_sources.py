"""FR39 fixed, read-only business metadata projection. No acquisition/runtime imports."""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import stat

CONFIG = 'config/pipeline.json'
MANIFEST = 'data/raw/football-data-20260914/manifest.json'
REPORT = 'reports/increment1-v1/quality_summary.json'
SNAPSHOT = 'football-data-20260914'
DATASET = 'increment1-v1'
MAX_BYTES = 262144
METADATA_ONLY = 'Metadata only: CSV integrity, database import and online availability have not been checked.'


def season(value):
    return (isinstance(value, str) and re.fullmatch(r'20\d{2}/\d{2}', value) is not None
            and int(value[-2:]) == (int(value[:4]) + 1) % 100)


def utc(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', value):
        return None
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    except (ValueError, OverflowError):
        return None


def day(value):
    try:
        if not isinstance(value, str) or re.fullmatch(r'\d{4}-\d{2}-\d{2}', value) is None:
            return None
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def reject_constant(value):
    raise ValueError()


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError()
        value[key] = item
    return value


class DataSourceService:
    """The server selects the root; HTTP callers cannot select paths or versions.

    Default: the sibling business checkout, three named files only. A trusted
    injected root supports temporary fixtures; manifest fields never select files.
    """
    def __init__(self, root=None):
        self.root = (Path(root) if root is not None else Path(__file__).parents[5] / 'fyp').absolute()

    def _read(self, relative):
        path = self.root / relative
        try:
            current = self.root
            for component in (None, *Path(relative).parts):
                if component is not None:
                    current = current / component
                info = current.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                    return None, 'unreadable'
            if not stat.S_ISREG(info.st_mode):
                return None, 'unreadable'
            with path.open('rb') as stream:
                body = stream.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                return None, 'invalid'
            value = json.loads(body.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=reject_constant)
            return (value, 'valid') if isinstance(value, dict) else (None, 'invalid')
        except FileNotFoundError:
            return None, 'missing'
        except OSError:
            return None, 'unreadable'
        except (ValueError, UnicodeError, RecursionError):
            return None, 'invalid'

    def status(self):
        # Read on an authorized request only. No directory discovery, mtime, CSVs or network.
        config, config_state = self._read(CONFIG)
        manifest, manifest_state = self._read(MANIFEST)
        report, report_state = self._read(REPORT)
        warnings = [METADATA_ONLY]
        configured, recorded, collected, ranges = [], [], [], []
        version, processed = None, None

        if config is not None:
            candidate = config.get('seasons')
            version = config.get('configuration_version')
            if not isinstance(version, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', version):
                version = None
                config_state = 'incomplete'
            if config.get('source_base_url') is None:
                config_state = 'incomplete'
            elif config['source_base_url'] != 'https://www.football-data.co.uk/mmz4281':
                config_state = 'invalid'
                version = None
            if (isinstance(candidate, list) and 0 < len(candidate) <= 64
                    and all(season(s) for s in candidate) and len(set(candidate)) == len(candidate)):
                if config_state != 'invalid':
                    configured = sorted(candidate)
            else:
                config_state = 'incomplete' if config_state != 'invalid' else 'invalid'

        if manifest is not None:
            if manifest.get('snapshot_id') not in (None, SNAPSHOT) or (version is not None
                    and manifest.get('configuration_version') not in (None, version)):
                manifest_state = 'invalid'
                warnings.append('Acquisition metadata does not match the selected business configuration/snapshot.')
            else:
                if (manifest.get('snapshot_id') is None or manifest.get('configuration_version') is None
                        or manifest.get('complete') is not True):
                    manifest_state = 'incomplete'
                entries = manifest.get('sources')
                if not isinstance(entries, list) or not 0 < len(entries) <= 64:
                    manifest_state = 'incomplete'
                else:
                    for entry in entries:
                        if not isinstance(entry, dict) or not season(entry.get('season')):
                            manifest_state = 'incomplete'
                            continue
                        label = entry['season']
                        if label in recorded or (configured and label not in configured):
                            manifest_state = 'incomplete'
                            continue
                        recorded.append(label)
                        timestamp = utc(entry.get('retrieved_at_utc'))
                        if timestamp is None:
                            manifest_state = 'incomplete'
                        else:
                            collected.append(timestamp)
                if configured and sorted(recorded) != configured:
                    manifest_state = 'incomplete'

        if report is not None:
            if (report.get('snapshot_id') not in (None, SNAPSHOT) or report.get('dataset_version') not in (None, DATASET)
                    or (version is not None and report.get('configuration_version') not in (None, version))):
                report_state = 'invalid'
                warnings.append('Processing metadata does not match the selected business configuration/snapshot/dataset.')
            else:
                if any(report.get(key) is None for key in ('snapshot_id', 'dataset_version', 'configuration_version')):
                    report_state = 'incomplete'
                processed = utc(report.get('created_at_utc'))
                if processed is None:
                    report_state = 'incomplete'
                entries = report.get('seasons')
                seen = set()
                if not isinstance(entries, list) or not 0 < len(entries) <= 64:
                    report_state = 'incomplete'
                else:
                    for entry in entries:
                        if not isinstance(entry, dict) or not season(entry.get('season')):
                            report_state = 'incomplete'
                            continue
                        label = entry['season']
                        start, end = day(entry.get('date_min')), day(entry.get('date_max'))
                        if (label in seen or (configured and label not in configured) or start is None
                                or end is None or start > end):
                            report_state = 'incomplete'
                            continue
                        seen.add(label)
                        ranges.append((start, end))
                if configured and sorted(seen) != configured:
                    report_state = 'incomplete'

        states = {'configuration': config_state, 'acquisition_manifest': manifest_state, 'processing_report': report_state}
        names = {'configuration': 'Business configuration', 'acquisition_manifest': 'Acquisition manifest', 'processing_report': 'Processing report'}
        explanations = {
            'missing': 'is missing; its information is not recorded.',
            'invalid': 'contains invalid or unmatched metadata; affected information is not used.',
            'incomplete': 'is incomplete; only validated, explicitly recorded fields are displayed.',
            'unreadable': 'cannot be safely read; affected information is unknown.',
        }
        warnings.extend(f'{names[key]} {explanations[value]}' for key, value in states.items() if value != 'valid')
        if ranges:
            warnings.append('Date coverage uses recorded source calendar dates; UTC kickoff and continuous coverage are not inferred.')
        historical = {
            'id': 'historical-csv', 'name': 'Football-Data.co.uk historical EPL CSV',
            'purpose': 'Historical EPL data preparation; selected immutable snapshot metadata.',
            'configured_seasons': configured, 'recorded_seasons': sorted(recorded),
            'date_coverage': {'from': min(r[0] for r in ranges) if ranges else None,
                              'to': max(r[1] for r in ranges) if ranges else None,
                              'basis': 'source_calendar_dates' if ranges else 'not_recorded'},
            'times': {'collection_first_at_utc': min(collected, key=datetime.fromisoformat) if collected else None,
                      'collection_last_at_utc': max(collected, key=datetime.fromisoformat) if collected else None,
                      'processing_report_created_at_utc': processed,
                      'imported_at_utc': None, 'provider_updated_at_utc': None},
            'metadata': states, 'online': {'status': 'not_checked', 'checked_at_utc': None}, 'warnings': warnings,
        }
        online = {
            'id': 'upcoming-provider', 'name': 'Football-Data.org EPL fixtures',
            'purpose': 'Upcoming EPL fixture information; the existing public fixtures adapter uses this provider.',
            'configured_seasons': [], 'recorded_seasons': [],
            'date_coverage': {'from': None, 'to': None, 'basis': 'not_recorded'},
            'times': dict.fromkeys(historical['times']),
            'metadata': dict.fromkeys(states, 'not_applicable'),
            'online': {'status': 'not_checked', 'checked_at_utc': None},
            'warnings': ['Online provider has not been checked. Configuration and previous tests do not establish current availability.',
                         'Live coverage, collection, import and provider-update times are not recorded by this metadata-only view.'],
        }
        return {'schema_version': 'admin-data-sources-v1', 'sources': [historical, online]}
