"""Fixed local display admission. No environment/request/DB-derived publication."""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[4]
CONFIG = ROOT / 'apps/replay-api/config/local-readonly.json'
CONFIG_SHA256 = 'cc0c4e12819e1f43d80e8258ab0f132b557d3b7bfacc89583c96e6750093f244'
ADMISSION_SHA256 = '906ac679ec78303bca3f9f008c69b79a89ee830ce4c1882954c083c7c84beab4'
TASKS = {'wdl', 'ou', 'goals'}


def require(condition):
    if not condition:
        raise ValueError('LOCAL_READONLY_CONFIGURATION_INVALID')


def sha(value):
    return type(value) is str and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def relative(root, value):
    require(type(value) is str and bool(value) and '\\' not in value)
    path = Path(value)
    require(not path.is_absolute() and '..' not in path.parts and ':' not in value)
    return Path(root) / path


@dataclass(frozen=True)
class ReadonlyConfig:
    root: Path
    value: dict

    @property
    def public_predictions(self):
        return deepcopy(self.value['public_predictions'])

    @property
    def public_forecasts(self):
        return deepcopy(self.value['public_forecasts'])

    def path(self, value):
        return relative(self.root, value)


def validate_config(value, root=ROOT):
    require(type(value) is dict and set(value) == {'schema_version', 'history_config', 'schedule_cache',
        'public_predictions', 'public_forecasts', 'saved_shap', 'historical_replay', 'execution'})
    require(value['schema_version'] == 'local-readonly-application-v1')
    for field in ('history_config', 'schedule_cache'):
        relative(root, value[field])
    public, forecasts = value['public_predictions'], value['public_forecasts']
    require(type(public) is dict and len(public) == 1 and type(forecasts) is dict and len(forecasts) == 2)
    require(not set(public) & set(forecasts))
    for group, fields in ((public, {'content_sha256', 'artifact_sha256', 'pin_sha256'}),
                          (forecasts, {'content_sha256', 'artifact_sha256'})):
        for record_id, entry in group.items():
            require(type(record_id) is str and str(UUID(record_id)) == record_id)
            require(type(entry) is dict and set(entry) == fields and sha(entry['content_sha256']))
            require(type(entry['artifact_sha256']) is dict and set(entry['artifact_sha256']) == TASKS
                    and all(sha(h) for h in entry['artifact_sha256'].values()))
            if 'pin_sha256' in fields:
                require(sha(entry['pin_sha256']))
    require(hashlib.sha256(json.dumps({'public_predictions': public, 'public_forecasts': forecasts},
        sort_keys=True, separators=(',', ':')).encode()).hexdigest() == ADMISSION_SHA256)
    saved = value['saved_shap']
    require(type(saved) is dict and set(saved) == {'directory', 'background_inventory', 'inventory_sha256', 'keys'})
    for field in ('directory', 'background_inventory'):
        relative(root, saved[field])
    require(sha(saved['inventory_sha256']) and saved['keys'] == ['wdl-B', 'ou-B', 'goals-B'])
    require(value['historical_replay'] == {'state': 'separate_application',
        'web_url': 'http://127.0.0.1:5174/?view=replay', 'api_url': 'http://127.0.0.1:8000', 'evidence_mode': 'synthetic'})
    flags = value['execution']
    require(type(flags) is dict and set(flags) == {'prediction', 'training', 'activation', 'result_linking', 'source_refresh', 'shap'}
            and all(flag is False for flag in flags.values()))
    return ReadonlyConfig(Path(root), deepcopy(value))


def load_config():
    raw = CONFIG.read_bytes()
    require(len(raw) <= 65536 and hashlib.sha256(raw).hexdigest() == CONFIG_SHA256)
    value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique,
                       parse_constant=lambda _: require(False))
    return validate_config(value)
