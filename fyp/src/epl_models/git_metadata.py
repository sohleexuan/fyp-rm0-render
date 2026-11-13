"""Closed, read-only repository metadata. No blob, patch or caller argv access."""
from enum import Enum, auto
import re
from types import MappingProxyType
from subprocess import TimeoutExpired as _SubprocessTimeoutExpired
from subprocess import run as _subprocess_run
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class MetadataOperation(Enum):
    HEAD=auto()
    BRANCH=auto()
    STATUS=auto()
    TRACKED_NAMES=auto()
    STAGED_NAMES=auto()
    SELECTION_NAMES=auto()
    SELECTION_ANCESTRY=auto()
    HISTORICAL_AUTOCRLF=auto()
    HISTORICAL_ATTRIBUTES=auto()
    RELEASE_HEAD=auto()
    RELEASE_PARENT=auto()
    RELEASE_GRANDPARENT=auto()
    RELEASE_GREATGRANDPARENT=auto()
    TREE_HEAD=auto()
    TREE_PARENT=auto()
    TREE_GRANDPARENT=auto()
    TREE_GREATGRANDPARENT=auto()


class ReleasePosition(Enum):
    HEAD=auto()
    PARENT=auto()
    GRANDPARENT=auto()
    GREATGRANDPARENT=auto()


_RELEASE_OPERATIONS=MappingProxyType({
    ReleasePosition.HEAD:(MetadataOperation.RELEASE_HEAD, MetadataOperation.TREE_HEAD),
    ReleasePosition.PARENT:(MetadataOperation.RELEASE_PARENT, MetadataOperation.TREE_PARENT),
    ReleasePosition.GRANDPARENT:(MetadataOperation.RELEASE_GRANDPARENT, MetadataOperation.TREE_GRANDPARENT),
    ReleasePosition.GREATGRANDPARENT:(MetadataOperation.RELEASE_GREATGRANDPARENT, MetadataOperation.TREE_GREATGRANDPARENT)})


_SELECTION='f69a3f2cf4f6569765507dfba7ff9c2955443f49'
_HISTORICAL_TEXT=(
    'reports/increment2-v1/published/core_candidates-v1.json',
    'reports/increment2-v1/published/core_hyperparameters-v1.json',
    'reports/increment2-v1/published/development_baselines-v1.json',
    'reports/increment2-v1/published/experimental_validation_shortlist-v1.json',
    'reports/increment2-v1/published/feature_ablation-v1.json',
    'reports/increment1-v1/quality_summary.json')
_CHECKOUT_ATTRIBUTES=('filter','working-tree-encoding','text','eol','ident','crlf')
_COMMANDS=MappingProxyType({
    MetadataOperation.RELEASE_HEAD:('show','-s','--format=%H%x00%T%x00%P%x00%ct','HEAD'),
    MetadataOperation.RELEASE_PARENT:('show','-s','--format=%H%x00%T%x00%P%x00%ct','HEAD~1'),
    MetadataOperation.RELEASE_GRANDPARENT:('show','-s','--format=%H%x00%T%x00%P%x00%ct','HEAD~2'),
    MetadataOperation.RELEASE_GREATGRANDPARENT:('show','-s','--format=%H%x00%T%x00%P%x00%ct','HEAD~3'),
    MetadataOperation.TREE_HEAD:('ls-tree','-r','-z','HEAD'),
    MetadataOperation.TREE_PARENT:('ls-tree','-r','-z','HEAD~1'),
    MetadataOperation.TREE_GRANDPARENT:('ls-tree','-r','-z','HEAD~2'),
    MetadataOperation.TREE_GREATGRANDPARENT:('ls-tree','-r','-z','HEAD~3'),
    MetadataOperation.HEAD:('rev-parse','HEAD'),
    MetadataOperation.BRANCH:('branch','--show-current'),
    MetadataOperation.STATUS:('status','--porcelain'),
    MetadataOperation.TRACKED_NAMES:('diff','HEAD','--name-only'),
    MetadataOperation.STAGED_NAMES:('diff','--cached','--name-only'),
    MetadataOperation.SELECTION_NAMES:('ls-tree','-r','--name-only',_SELECTION),
    MetadataOperation.SELECTION_ANCESTRY:('merge-base','--is-ancestor',_SELECTION,'HEAD'),
    MetadataOperation.HISTORICAL_AUTOCRLF:('config','--get','core.autocrlf'),
    MetadataOperation.HISTORICAL_ATTRIBUTES:('check-attr','-z',*_CHECKOUT_ATTRIBUTES,'--',*_HISTORICAL_TEXT)})


class MetadataError(RuntimeError):
    """Git metadata could not be determined; never treated as clean/false."""


def _execute(operation):
    if type(operation) is not MetadataOperation:raise ValueError('Expected closed MetadataOperation')
    if not any(operation is member for member in MetadataOperation.__members__.values()):
        raise ValueError('Expected declared MetadataOperation member')
    args=['git',*_COMMANDS[operation]]
    try:
        result=_subprocess_run(args,cwd=ROOT,shell=False,timeout=30,check=False,
                              capture_output=True,text=True,encoding='utf-8',errors='strict')
    except (OSError,_SubprocessTimeoutExpired,UnicodeError) as exc:
        raise MetadataError('Git metadata execution failed: '+operation.name) from exc
    if operation is MetadataOperation.SELECTION_ANCESTRY and result.returncode in (0,1):
        return result.returncode==0
    if result.returncode!=0:raise MetadataError('Git metadata failed: '+operation.name+' exit '+str(result.returncode))
    return result.stdout.strip()


def head_commit():return _execute(MetadataOperation.HEAD)
def current_branch():return _execute(MetadataOperation.BRANCH)
def working_tree_dirty():return bool(_execute(MetadataOperation.STATUS))
def tracked_changed_names():return tuple(_execute(MetadataOperation.TRACKED_NAMES).splitlines())
def staged_names():return tuple(_execute(MetadataOperation.STAGED_NAMES).splitlines())
def selection_tracked_names():return tuple(_execute(MetadataOperation.SELECTION_NAMES).splitlines())
def selection_is_ancestor():return _execute(MetadataOperation.SELECTION_ANCESTRY)


def historical_checkout_crlf():
    """Recognize only the diagnosed six-path checkout configuration."""
    if _execute(MetadataOperation.HISTORICAL_AUTOCRLF) != 'true':
        raise ValueError('Historical CRLF checkout is not explained by core.autocrlf')
    expected=''.join(p+'\0'+a+'\0unspecified\0'
                     for p in _HISTORICAL_TEXT for a in _CHECKOUT_ATTRIBUTES)
    if _execute(MetadataOperation.HISTORICAL_ATTRIBUTES) != expected:
        raise ValueError('Historical checkout attributes differ from diagnosed configuration')
    return True


def release_commit_metadata(position):
    """Four fixed ancestry positions; no caller revision, path or argument list."""
    if (type(position) is not ReleasePosition
            or not any(position is member for member in ReleasePosition.__members__.values())):
        raise ValueError('Expected declared ReleasePosition member')
    commit_operation, tree_operation = _RELEASE_OPERATIONS[position]
    fields = _execute(commit_operation).split('\0')
    if (len(fields) != 4 or any(re.fullmatch('[0-9a-f]{40}', value) is None for value in fields[:3])
            or re.fullmatch('[0-9]+', fields[3]) is None):
        raise ValueError('Malformed release OID, parent or commit time')
    raw = _execute(tree_operation)
    if not raw.endswith('\0'): raise ValueError('Incomplete tree metadata')
    entries = {}
    for line in raw[:-1].split('\0'):
        match = re.fullmatch(r'(100644|100755) blob ([0-9a-f]{40})\t([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)', line)
        if match is None: raise ValueError('Unexpected release tree metadata')
        mode, oid, path = match.groups()
        if path in entries or any(part in ('.', '..', '.git') for part in path.split('/')):
            raise ValueError('Duplicate or redirected tree entry')
        entries[path] = (mode, oid)
    return {'commit': fields[0], 'tree': fields[1], 'parent': fields[2],
            'committed_at_unix': int(fields[3]), 'entries': entries}
