"""Read-only execution closure for the fixed reviewed workspace.

This produces evidence only. Trusted startup is a prerequisite: checking an
already running process cannot undo a startup hook that has already executed.
No SQLite connection, process execution or payload access is provided here.
The single fixed six import establishes a lease-bound identity anchor.
"""
from contextlib import contextmanager
from collections.abc import Mapping
from email.parser import BytesParser
from pathlib import Path
from types import MappingProxyType
from types import CodeType, FunctionType, ModuleType
from os import getpid as _process_id
from threading import current_thread as _current_thread, enumerate as _live_threads
from multiprocessing import current_process as _current_process
from sys import path as _sys_path, modules as _modules, version_info, implementation
from sys import prefix, base_prefix, executable, meta_path, path_hooks
from importlib.util import MAGIC_NUMBER, source_hash, spec_from_loader
from importlib.machinery import PathFinder, BuiltinImporter, FrozenImporter, SourceFileLoader, ExtensionFileLoader
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
import csv
import base64
import hashlib
import io
import json
import re
import stat
import struct

from .git_metadata import head_commit, working_tree_dirty, staged_names
from .git_metadata import release_commit_metadata, ReleasePosition
from .release_contract import canonical_bytes, environment_contract, parse_canonical
from .runtime_windows import inspect_workspace, inspect_regular_file, _pin_protected_content, workspace_mutex


ROOT = Path(__file__).resolve().parents[2]
DEPENDENCY_MANIFEST_SHA256 = environment_contract()['installation_manifest']['sha256']
_INSTALLED_FILES = frozenset(('METADATA', 'WHEEL', 'RECORD', 'INSTALLER', 'REQUESTED',
                              'direct_url.json', 'top_level.txt'))
_MIRROR_FILES = frozenset(('PKG-INFO', 'SOURCES.txt', 'requires.txt',
                           'dependency_links.txt', 'top_level.txt'))
_ROOT_FILES = frozenset(('.gitignore', '.python-version', 'pyproject.toml', 'requirements.lock'))
_PROJECT_MODULES = ('epl_pipeline', 'epl_models.features', 'epl_models.frozen_evidence',
                    'epl_models.git_metadata', 'epl_models.release_contract',
                    'epl_models.release_history', 'epl_models.runtime_windows',
                    'epl_models.execution_environment')
_DEPENDENCY_MODULES = ('numpy', 'scipy', 'pandas', 'sklearn', 'xgboost', 'joblib',
                       'matplotlib', 'packaging', 'pytest', 'colorama', 'iniconfig',
                       'pluggy', 'pygments', 'contourpy', 'cycler', 'fontTools',
                       'kiwisolver', 'PIL', 'pyparsing', 'dateutil', 'pytz', 'six',
                       'threadpoolctl', 'tzdata', 'pip')
_BOOTSTRAP_MODULES = frozenset(('epl_models', 'epl_models.execution_environment',
    'epl_models.git_metadata', 'epl_models.release_contract', 'epl_models.runtime_windows',
    'epl_models.frozen_evidence', 'epl_models.release_history', 'epl_models.security_amendment',
    'packaging', 'packaging._elffile', 'packaging._manylinux', 'packaging._musllinux',
    'packaging._parser', 'packaging._ranges', 'packaging._tokenizer', 'packaging.markers',
    'packaging.requirements', 'packaging.specifiers', 'packaging.tags', 'packaging.utils',
    'packaging.version'))


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _protected_content_path(label):
    """Resolve only executable members of the fixed protected roots."""
    if (type(label) is not str
            or re.fullmatch(r'[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+', label) is None
            or any(part in ('.', '..') for part in label.split('/'))):
        raise ValueError('Expected normalized protected executable member')
    token, relative = label.split('/', 1)
    roots = {'VERIFIED_REPOSITORY_SRC': ROOT / 'src',
             'VERIFIED_VENV_PURELIB': ROOT / '.venv/Lib/site-packages'}
    if token not in roots or Path(relative).suffix.lower() not in ('.py', '.pyd', '.dll'):
        raise ValueError('Unapproved protected executable root or kind')
    # Do not resolve away reparse components: the native layer must inspect them.
    return roots[token] / relative


def _loader_lease_active(lease):
    if (not lease['active'] or lease['pid'] != _process_id()
            or lease['process'] is not _current_process() or lease['thread'] is not _current_thread()):
        raise ValueError('Verified loader requires its active process/thread lease')


def _protected_origin_label(origin):
    if type(origin) is not str or not Path(origin).is_absolute():
        raise ValueError('Executable origin must be an absolute file')
    path = Path(origin)
    roots = (('VERIFIED_REPOSITORY_SRC', ROOT / 'src'),
             ('VERIFIED_VENV_PURELIB', ROOT / '.venv/Lib/site-packages'))
    for token, root in roots:
        if path.is_relative_to(root):
            label = token + '/' + path.relative_to(root).as_posix()
            if _protected_content_path(label) != path:
                raise ValueError('Noncanonical protected origin')
            return label
    return None


def _pinned_executable_bytes(lease, label):
    _loader_lease_active(lease)
    expected = lease['executables'].get(label)
    if type(expected) is not str or re.fullmatch('[0-9a-f]{64}', expected) is None:
        raise ValueError('Protected executable absent from reviewed manifest')
    path = _protected_content_path(label)
    retained = lease.setdefault('pinned_labels', set())
    if label not in retained:
        pin = _pin_protected_content(label)
        pin.__enter__()
        lease['pins'].append(pin)
        retained.add(label)
    raw = path.read_bytes()
    if _sha(raw) != expected:
        raise ValueError('Protected executable bytes differ from reviewed manifest')
    return raw


def _pin_manifest_dll_files(lease):
    """Retain listed existing DLL files; this does not constrain native resolution.

    New DLL names and later LoadLibrary searches remain outside these pins.
    The approved startup search environment and native code are trusted.
    """
    for label in sorted(lease['executables']):
        if label.lower().endswith('.dll'):
            _pinned_executable_bytes(lease, label)


class _VerifiedSourceLoader(SourceFileLoader):
    def __init__(self, name, path, lease, label):
        super().__init__(name, path)
        self._lease, self._label = lease, label
        self._spec = None
        self._executed = False
        lease.setdefault('source_loaders', []).append((self, name, path, label))

    def get_code(self, fullname):
        _verify_source_loader(self, fullname)
        raw = _pinned_executable_bytes(self._lease, self._label)
        # Compile immutable verified source directly. Never select/read/write pyc.
        return _SOURCE_COMPILER(self, raw, self.path)

    def exec_module(self, module):
        _verify_source_loader(self, module.__name__)
        if (module.__spec__ is not self._spec or module.__loader__ is not self
                or module.__file__ != self.path or module.__package__ != self._spec.parent):
            raise ValueError('Verified source module registration changed')
        result = _SOURCE_EXECUTOR(self, module)
        self._executed = True
        _verify_source_loader(self, module.__name__)
        return result


# The prescribed bootstrap supplies these exact CPython source-only primitives.
_SOURCE_COMPILER = SourceFileLoader.source_to_code
_SOURCE_EXECUTOR = SourceFileLoader.exec_module
_SOURCE_METHODS = tuple((cls, name, fn, fn.__code__) for cls, name, fn in (
    (SourceFileLoader, 'source_to_code', _SOURCE_COMPILER),
    (SourceFileLoader, 'exec_module', _SOURCE_EXECUTOR),
    (_VerifiedSourceLoader, 'get_code', _VerifiedSourceLoader.get_code),
    (_VerifiedSourceLoader, 'exec_module', _VerifiedSourceLoader.exec_module)))


def _verify_source_loader(loader, fullname):
    if (type(loader) is not _VerifiedSourceLoader
            or set(vars(loader)) != {'name', 'path', '_lease', '_label', '_spec', '_executed'}):
        raise ValueError('Verified source loader substituted or shadowed')
    _loader_lease_active(loader._lease)
    for cls, name, fn, code in _SOURCE_METHODS:
        if getattr(cls, name) is not fn or fn.__code__ is not code:
            raise ValueError('Verified source execution primitive changed')
    records = [r for r in loader._lease['source_loaders'] if r[0] is loader]
    if (len(records) != 1 or records[0][1:] != (fullname, loader.path, loader._label)
            or loader.name != fullname or loader.path != str(_protected_content_path(loader._label))):
        raise ValueError('Verified source loader binding changed')
    spec = loader._spec
    locations = [str(Path(loader.path).parent)] if Path(loader.path).name == '__init__.py' else None
    if (fullname == 'six' and loader._label == 'VERIFIED_VENV_PURELIB/six.py' and loader._executed
            and loader._lease['executables'][loader._label] == environment_contract()['importer_policy']['source_sha256']):
        locations = []
    if (spec is None or spec.name != fullname or spec.origin != loader.path
            or spec.loader is not loader or not spec.has_location
            or spec.submodule_search_locations != locations):
        raise ValueError('Verified source specification changed')


class _VerifiedExtensionLoader(ExtensionFileLoader):
    def __init__(self, name, path, lease, label):
        super().__init__(name, path)
        self._lease, self._label = lease, label
        lease.setdefault('extension_loaders', []).append((self, name, path, label))

    def create_module(self, spec):
        _verify_extension_loader(self, spec)
        _pinned_executable_bytes(self._lease, self._label)
        return super().create_module(spec)

    def exec_module(self, module):
        _verify_extension_loader(self, module.__spec__)
        if module.__loader__ is not self or module.__file__ != self.path:
            raise ValueError('Verified extension module registration changed')
        _pinned_executable_bytes(self._lease, self._label)
        return super().exec_module(module)


def _verify_extension_loader(loader, spec):
    if (type(loader) is not _VerifiedExtensionLoader
            or set(vars(loader)) != {'name', 'path', '_lease', '_label'}):
        raise ValueError('Verified extension loader substituted or shadowed')
    _loader_lease_active(loader._lease)
    records = [record for record in loader._lease['extension_loaders'] if record[0] is loader]
    if (len(records) != 1 or records[0][1:] != (loader.name, loader.path, loader._label)
            or loader.path != str(_protected_content_path(loader._label))
            or spec.name != loader.name or spec.origin != loader.path or spec.loader is not loader):
        raise ValueError('Verified extension origin or specification changed')


class _VerifiedFinder:
    def __init__(self, lease):
        self._lease = lease
        self._original = PathFinder
        self._find_spec = getattr(PathFinder.find_spec, '__func__', None)
        if self._find_spec is None:
            raise ValueError('Verified finder requires the prescribed PathFinder method')
        self._find_code = self._find_spec.__code__

    def find_spec(self, fullname, path=None, target=None):
        _verify_finder(self)
        spec = self._original.find_spec(fullname, path, target)
        if spec is None:
            return None
        if spec.origin is None:
            # Exact reviewed namespaces execute no body. Every child still
            # requires the manifest-bound source/extension loader below.
            namespaces = {
                'numpy._core.tests': ('numpy/_core/tests', '_natype.py'),
                'scipy.sparse.linalg._propack': ('scipy/sparse/linalg/_propack', '_spropack.cp312-win_amd64.pyd')}
            if fullname in namespaces:
                relative, child = namespaces[fullname]
                folder = ROOT / '.venv/Lib/site-packages' / relative
                if (spec.loader is None and list(spec.submodule_search_locations or ()) == [str(folder)]
                        and 'VERIFIED_VENV_PURELIB/' + relative + '/' + child in self._lease['executables']):
                    return spec
            for location in spec.submodule_search_locations or ():
                folder = Path(location)
                if any(folder.is_relative_to(root) for root in (ROOT / 'src', ROOT / '.venv/Lib/site-packages')):
                    raise ValueError('Protected namespace package is not approved')
            return spec
        label = _protected_origin_label(spec.origin)
        if label is None:
            origin = Path(spec.origin)
            if (fullname.split('.')[0] in (*_DEPENDENCY_MODULES, 'epl_models', 'epl_pipeline')
                    or not any(origin.is_relative_to(root) for root in
                               (Path(base_prefix) / 'Lib', Path(base_prefix) / 'DLLs'))
                    or type(spec.loader) not in (SourceFileLoader, ExtensionFileLoader)):
                raise ValueError('Origin outside prescribed protected or standard library roots')
            return spec
        if label not in self._lease['executables']:
            raise ValueError('Protected executable absent from reviewed manifest')
        relative = label.split('/', 1)[1]
        stem = fullname.replace('.', '/')
        if relative not in (stem + '.py', stem + '/__init__.py', stem + '.pyd', stem + '.cp312-win_amd64.pyd'):
            raise ValueError('Protected module name and manifest origin disagree')
        loader = spec.loader
        kind = Path(spec.origin).suffix.lower()
        if (spec.name != fullname or type(loader) not in (SourceFileLoader, ExtensionFileLoader)
                or loader.name != fullname or loader.path != spec.origin):
            raise ValueError('Unsupported protected loader or specification')
        if kind == '.py' and type(loader) is SourceFileLoader:
            spec.loader = _VerifiedSourceLoader(fullname, spec.origin, self._lease, label)
            spec.loader._spec = spec
        elif kind == '.pyd' and type(loader) is ExtensionFileLoader:
            spec.loader = _VerifiedExtensionLoader(fullname, spec.origin, self._lease, label)
        else:
            raise ValueError('Unsupported protected executable loader')
        return spec


_FINDER_METHOD = _VerifiedFinder.find_spec
_FINDER_CODE = _FINDER_METHOD.__code__


def _verify_finder(finder):
    if (type(finder) is not _VerifiedFinder
            or set(vars(finder)) != {'_lease', '_original', '_find_spec', '_find_code'}
            or finder._original is not PathFinder
            or getattr(PathFinder.find_spec, '__func__', None) is not finder._find_spec
            or finder._find_spec.__code__ is not finder._find_code
            or _VerifiedFinder.find_spec is not _FINDER_METHOD or _FINDER_METHOD.__code__ is not _FINDER_CODE):
        raise ValueError('Verified finder delegation or method changed')
    _loader_lease_active(finder._lease)


def _install_verified_finder(lease):
    _loader_lease_active(lease)
    expected = (BuiltinImporter, FrozenImporter, PathFinder)
    if not _same_importers(meta_path, expected):
        raise ValueError('Verified finder requires exact bootstrap identities')
    lease['original_importers'] = expected
    _pin_manifest_dll_files(lease)
    finder = _VerifiedFinder(lease)
    lease['finder'] = finder
    meta_path[2] = finder
    if not _same_importers(meta_path, (BuiltinImporter, FrozenImporter, finder)):
        raise ValueError('Verified finder installation changed')


def _restore_verified_finder(lease):
    finder = lease['finder']
    expected = (BuiltinImporter, FrozenImporter, finder)
    if lease.get('anchor') is not None:
        expected += (lease['references'][1][1],)
    intact = (_same_importers(meta_path, expected) and _modules['sys'].meta_path is meta_path
              and getattr(finder, '_original', None) is lease['original_importers'][2])
    failure = None
    try:
        _verify_finder(finder)
    except BaseException as error:
        intact = False
        failure = error
    # Restore even when detecting a substitution. No equality dispatch is used.
    meta_path[:] = lease['original_importers']
    _modules['sys'].meta_path = meta_path
    if not intact or not _same_importers(meta_path, lease['original_importers']):
        raise ValueError('Verified finder identity/order changed before restoration') from failure


def _regular_bytes(path):
    with inspect_regular_file(path):
        before = path.stat()
        raw = path.read_bytes()
        after = path.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_ino, after.st_size, after.st_mtime_ns):
            raise ValueError('File changed during verification')
        return raw


def _walk(root):
    """Enumerate without following a reparse point, including ignored files."""
    with inspect_workspace(root):
        for path in sorted(root.iterdir()):
            info = path.lstat()
            if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError('Reparse component rejected')
            if stat.S_ISDIR(info.st_mode):
                yield from _walk(path)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                yield path
            else:
                raise ValueError('Nonregular or linked component rejected')


def _validate_cache(path):
    match = re.fullmatch(r'(.+)\.cpython-312(?:\.opt-[12]|-pytest-8\.4\.2)?\.pyc', path.name)
    if path.parent.name != '__pycache__' or match is None:
        raise ValueError('Legacy or unapproved bytecode')
    source = path.parent.parent / (match[1] + '.py')
    if (not source.is_file() or source.name in ('sitecustomize.py', 'usercustomize.py')
            or any(p.endswith(('.dist-info', '.egg-info')) for p in source.parts)):
        raise ValueError('Sourceless or startup bytecode')
    raw = _regular_bytes(path)
    source_bytes = _regular_bytes(source)
    if len(raw) < 16 or raw[:4] != MAGIC_NUMBER:
        raise ValueError('Invalid bytecode magic/header')
    flags = struct.unpack('<I', raw[4:8])[0]
    if flags == 0:
        valid = struct.unpack('<II', raw[8:16]) == (
            int(source.stat().st_mtime) & 0xffffffff, len(source_bytes) & 0xffffffff)
    elif flags == 3:
        valid = raw[8:16] == source_hash(source_bytes)
    else:
        valid = False
    if not valid:
        raise ValueError('Bytecode source/header relationship rejected')


def _metadata(path):
    value = BytesParser().parsebytes(_regular_bytes(path))
    if value.defects or any(len(value.get_all(k, [])) != 1
                            for k in ('Name', 'Version', 'Requires-Python')):
        raise ValueError('Ambiguous distribution metadata')
    requirements = []
    for raw in value.get_all('Requires-Dist', []):
        requirement = Requirement(raw)
        if requirement.url is not None:
            raise ValueError('Unapproved dependency URL')
        requirements.append([canonicalize_name(requirement.name), sorted(requirement.extras),
                             str(requirement.specifier), str(requirement.marker) if requirement.marker else None])
    return {'name': canonicalize_name(value['Name']), 'version': value['Version'],
            'requires_python': str(SpecifierSet(value['Requires-Python'])),
            'requires_dist': sorted(requirements)}


def _project_search_paths():
    return tuple(_sys_path)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate semantic JSON key')
        result[key] = value
    return result


def _project_registration_manifest():
    purelib = ROOT / '.venv/Lib/site-packages'
    source = ROOT / 'src'
    installed = purelib / 'epl_pipeline-0.1.0.dist-info'
    mirror = source / 'epl_pipeline.egg-info'
    try:
        for root in (purelib, source, installed, mirror):
            with inspect_workspace(root):
                pass
        paths = [Path(p).resolve() for p in _project_search_paths() if p]
        if paths.count(purelib) != 1 or paths.count(source) != 1:
            raise ValueError('Missing, duplicated or aliased registration root')
        if set(p.name for p in installed.iterdir()) != _INSTALLED_FILES:
            raise ValueError('Installed metadata file inventory differs')
        if set(p.name for p in mirror.iterdir()) != _MIRROR_FILES:
            raise ValueError('Source mirror file inventory differs')
        found = []
        for root in (purelib, source):
            for candidate in root.iterdir():
                if candidate.name.endswith(('.dist-info', '.egg-info')):
                    metadata = candidate / ('METADATA' if candidate.name.endswith('.dist-info') else 'PKG-INFO')
                    if metadata.is_file():
                        parsed = BytesParser().parsebytes(_regular_bytes(metadata))
                        if canonicalize_name(parsed.get('Name', '')) == 'epl-pipeline':
                            found.append(candidate)
        if set(found) != {installed, mirror} or len(found) != 2:
            raise ValueError('Expected exactly two explicit project registrations')
        semantic = _metadata(installed / 'METADATA')
        if (semantic != _metadata(mirror / 'PKG-INFO')
                or semantic['name'] != 'epl-pipeline' or semantic['version'] != '0.1.0'):
            raise ValueError('Project registration semantics disagree')
        for folder in (installed, mirror):
            if _regular_bytes(folder / 'top_level.txt') != b'epl_pipeline\n':
                raise ValueError('Unapproved project top-level declaration')
        if _regular_bytes(mirror / 'dependency_links.txt') != b'\n':
            raise ValueError('Unapproved legacy dependency redirection')
        if _regular_bytes(mirror / 'requires.txt') != b'\n[test]\npytest==8.4.2\n':
            raise ValueError('Source requirements differ from reviewed mirror')
        pth = purelib / '__editable__.epl_pipeline-0.1.0.pth'
        startup = [p for p in _walk(purelib) if p.suffix == '.pth']
        if startup != [pth] or _regular_bytes(pth) != (str(source) + '\r\n').encode('utf-8'):
            raise ValueError('Editable startup must be one exact literal source path')
        direct = json.loads(_regular_bytes(installed / 'direct_url.json'), object_pairs_hook=_pairs)
        if direct != {'dir_info': {'editable': True}, 'url': ROOT.as_uri()} or type(direct['dir_info']['editable']) is not bool:
            raise ValueError('Editable direct URL differs from verified root')
        files = {}
        for role, folder in (('installed_dist_info', installed), ('source_egg_info_mirror', mirror)):
            for path in sorted(folder.iterdir()):
                raw = _regular_bytes(path)
                files[role + '/' + path.name] = ({'editable': True, 'root': 'VERIFIED_REPOSITORY_ROOT'}
                    if path.name == 'direct_url.json' else {'sha256': _sha(raw)})
        files['editable_startup/' + pth.name] = {'root': 'VERIFIED_REPOSITORY_SRC', 'policy': 'single_plain_path'}
        return {'registrations': environment_contract()['registrations'], 'semantics': semantic,
                'files': files, 'dependency_authorities': ['installed_dist_info'], 'final_test_authorized': False}
    except (OSError, KeyError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError('Project metadata or startup verification failed') from error


def _dependency_roots():
    return {'VERIFIED_VENV_PURELIB': ROOT / '.venv/Lib/site-packages'}


def _verify_dependency_versions():
    expected = {}
    lock = _regular_bytes(ROOT / 'requirements.lock')
    if _sha(lock) != environment_contract()['dependency_lock']['sha256']:
        raise ValueError('Dependency lock differs from pinned environment contract')
    for line in lock.decode('utf-8').splitlines():
        if not line or line.startswith('#'):
            continue
        match = re.fullmatch(r'([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+-]+)', line)
        if match is None or canonicalize_name(match[1]) in expected:
            raise ValueError('Unapproved dependency lock syntax')
        expected[canonicalize_name(match[1])] = match[2]
    expected.update({'pip': '24.0', 'epl-pipeline': '0.1.0'})
    if expected != environment_contract()['dependency_versions']:
        raise ValueError('Lock inventory differs from gate policy')
    found = {}
    for folder in (ROOT / '.venv/Lib/site-packages').iterdir():
        if folder.name.endswith('.dist-info'):
            message = BytesParser().parsebytes(_regular_bytes(folder / 'METADATA'))
            if len(message.get_all('Name', [])) != 1 or len(message.get_all('Version', [])) != 1:
                raise ValueError('Ambiguous installed distribution')
            name = canonicalize_name(message['Name'])
            if name in found:
                raise ValueError('Duplicate installed distribution')
            found[name] = message['Version']
        elif folder.name.endswith(('.egg-info', '.egg-link')):
            raise ValueError('Additional installed registration')
    if found != expected:
        raise ValueError('Installed dependency set differs from lock')


def _dependency_manifest():
    """Fixed installation roots, exact regular files, validated cache exclusions."""
    entries = {}
    project = _project_registration_manifest()
    special = project['files']
    for role, root in _dependency_roots().items():
        for path in _walk(root):
            if path.suffix == '.pyc':
                _validate_cache(path)
                continue
            relative = path.relative_to(root).as_posix()
            if path.name in ('sitecustomize.py', 'usercustomize.py') or path.suffix == '.egg-link':
                raise ValueError('Unapproved startup machinery')
            if path.suffix == '.pth':
                if path.name != '__editable__.epl_pipeline-0.1.0.pth' or not special:
                    raise ValueError('Additional startup file')
                content = special['editable_startup/' + path.name]
            elif relative == 'epl_pipeline-0.1.0.dist-info/direct_url.json':
                content = special['installed_dist_info/direct_url.json']
            else:
                content = _sha(_regular_bytes(path))
            entries[role + '/' + relative] = content
    for label, content in special.items():
        if label.startswith('source_egg_info_mirror/'):
            entries[label] = content
    # Each installed RECORD is itself pinned above. Validate every owned file,
    # including console launchers outside purelib, and reject overlapping owners.
    if 'VERIFIED_VENV_PURELIB' in _dependency_roots():
        purelib = ROOT / '.venv/Lib/site-packages'
        owned = set()
        for record in sorted(purelib.glob('*.dist-info/RECORD')):
            owner = BytesParser().parsebytes(_regular_bytes(record.parent / 'METADATA'))
            distribution = canonicalize_name(owner['Name'])
            distribution_version = owner['Version']
            for row in csv.reader(io.StringIO(_regular_bytes(record).decode('utf-8'))):
                if len(row) != 3:
                    raise ValueError('Malformed installation RECORD')
                relative, digest, size = row
                if '\\' in relative or Path(relative).is_absolute():
                    raise ValueError('Absolute or noncanonical RECORD path')
                path = (purelib / relative).resolve()
                if not path.is_relative_to(ROOT / '.venv') or path in owned:
                    raise ValueError('Escaped or duplicate installed ownership')
                owned.add(path)
                raw = _regular_bytes(path)
                if path.suffix == '.pyc':
                    _validate_cache(path)
                    continue
                if size and str(len(raw)) != size:
                    raise ValueError('Installed file length differs from RECORD')
                if digest:
                    wanted = 'sha256=' + base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b'=').decode('ascii')
                    if digest != wanted:
                        raise ValueError('Installed file hash differs from RECORD')
                if not path.is_relative_to(purelib):
                    label = 'VERIFIED_VENV/' + path.relative_to(ROOT / '.venv').as_posix()
                    if path.suffix == '.exe':
                        interpreter = b'#!' + str(ROOT / '.venv/Scripts/python.exe').encode('utf-8') + b'\n'
                        if raw.count(interpreter) != 1:
                            raise ValueError('Unapproved console interpreter')
                        stub, payload = raw.split(interpreter)
                        if not stub.startswith(b'MZ') or not payload.startswith(b'\r\nPK\x03\x04'):
                            raise ValueError('Unapproved launcher structure')
                        entries[label] = {'stub_sha256': _sha(stub), 'payload_sha256': _sha(payload),
                                          'interpreter': 'VERIFIED_VENV_PYTHON'}
                    else:
                        entries[label] = _sha(raw)
                else:
                    label = 'VERIFIED_VENV_PURELIB/' + path.relative_to(purelib).as_posix()
                entries[label] = {'distribution': distribution, 'version': distribution_version,
                                  'role': 'installed_dist_info' if path.is_relative_to(purelib / 'epl_pipeline-0.1.0.dist-info') else 'installed_dependency',
                                  'file_type': path.suffix or 'regular', 'content': entries[label]}
        actual = {p for p in _walk(purelib) if p.suffix != '.pyc'}
        if actual != {p for p in owned if p.is_relative_to(purelib) and p.suffix != '.pyc'}:
            raise ValueError('Unowned or missing installation content')
        scripts = ROOT / '.venv/Scripts'
        machinery = {'activate', 'activate.bat', 'Activate.ps1', 'deactivate.bat', 'python.exe', 'pythonw.exe'}
        if {p for p in scripts.iterdir()} != {p for p in owned if p.parent == scripts} | {scripts / p for p in machinery}:
            raise ValueError('Unexpected interpreter or console startup file')
        for name in sorted(machinery):
            raw = _regular_bytes(scripts / name)
            token = str(ROOT / '.venv').encode('utf-8')
            count = {'activate': 2, 'activate.bat': 1}.get(name, 0)
            if raw.count(token) != count:
                raise ValueError('Activation script root binding differs')
            content = ({'verified_root': 'VERIFIED_VENV', 'root_occurrences': count,
                        'template_sha256': _sha(raw.replace(token, b'VERIFIED_VENV'))}
                       if count else {'sha256': _sha(raw)})
            entries['VERIFIED_VENV/Scripts/' + name] = {
                'distribution': 'cpython', 'version': '3.12.2', 'role': 'interpreter_machinery',
                'file_type': 'executable' if name.endswith('.exe') else 'activation_template',
                'content': content}
        cfg = _regular_bytes(ROOT / '.venv/pyvenv.cfg').decode('utf-8')
        expected_cfg = {'home': str(Path(base_prefix)), 'include-system-site-packages': 'false',
                        'version': '3.12.2', 'executable': str(Path(base_prefix) / 'python.exe'),
                        'command': str(Path(base_prefix) / 'python.exe') + ' -m venv ' + str(ROOT / '.venv')}
        pairs = [line.split(' = ', 1) for line in cfg.splitlines()]
        if any(len(pair) != 2 for pair in pairs) or _pairs(pairs) != expected_cfg:
            raise ValueError('Virtual environment origin/startup differs')
        entries['VERIFIED_VENV/pyvenv.cfg'] = {
            'distribution': 'cpython', 'version': '3.12.2', 'role': 'interpreter_machinery',
            'file_type': 'configuration', 'content': {'home': 'VERIFIED_BASE_PYTHON',
                'executable': 'VERIFIED_BASE_PYTHON_EXECUTABLE', 'include-system-site-packages': False,
                'version': '3.12.2', 'command': ['VERIFIED_BASE_PYTHON_EXECUTABLE', '-m', 'venv', 'VERIFIED_VENV']}}
        for label in tuple(entries):
            if label.startswith('source_egg_info_mirror/'):
                entries[label] = {'distribution': 'epl-pipeline', 'version': '0.1.0',
                                  'role': 'source_egg_info_mirror', 'authoritative': False,
                                  'file_type': 'metadata', 'content': entries[label]}
    return entries


def _verify_runtime():
    if implementation.name != 'cpython' or tuple(version_info[:3]) != (3, 12, 2):
        raise ValueError('Wrong reviewed interpreter')
    if Path(prefix) != ROOT / '.venv' or Path(executable) != ROOT / '.venv/Scripts/python.exe':
        raise ValueError('Wrong interpreter origin')
    # Reading the pinned DLL bytes grants no SQLite execution capability.
    for relative, digest in environment_contract()['runtime_binary_sha256'].items():
        if _sha(_regular_bytes(Path(base_prefix) / relative)) != digest:
            raise ValueError('Reviewed Python/SQLite runtime bytes differ')


def _verify_startup_paths():
    runtime = _modules['sys']
    if (runtime.path is not _sys_path or runtime.path_hooks is not path_hooks
            or runtime.meta_path is not meta_path or runtime.modules is not _modules):
        raise ValueError('Interpreter import registries were replaced')
    base = Path(base_prefix)
    allowed = {ROOT / 'src', ROOT / '.venv', ROOT / '.venv/Lib/site-packages',
               base, base / 'Lib', base / 'DLLs', base / 'python312.zip'}
    paths = []
    for entry in _sys_path:
        if not entry or not Path(entry).is_absolute():
            raise ValueError('Working-directory import root')
        path = Path(entry).resolve()
        if path not in allowed or path in paths:
            raise ValueError('External, working-directory, runtime or duplicate import root')
        paths.append(path)
    if any(name in _modules for name in ('sitecustomize', 'usercustomize')):
        raise ValueError('Startup customization loaded')
    hooks = tuple(getattr(item, '__qualname__', '') for item in path_hooks)
    if hooks != ('zipimporter', 'FileFinder.path_hook.<locals>.path_hook_for_FileFinder'):
        raise ValueError('Unreviewed file import hook')
    for directory in (base, base / 'Lib', ROOT / 'src', ROOT / '.venv/Lib/site-packages'):
        if any((directory / name).exists() for name in ('sitecustomize.py', 'sitecustomize.pyc',
                                                        'usercustomize.py', 'usercustomize.pyc')):
            raise ValueError('Unreviewed startup customization file')


def _verify_startup():
    _verify_startup_paths()
    if not _same_importers(meta_path, (BuiltinImporter, FrozenImporter, PathFinder)):
        raise ValueError('Unreviewed meta path hook')


def _same_importers(actual, expected):
    return len(actual) == len(expected) and all(a is b for a, b in zip(actual, expected, strict=True))


def _importer_prefix():
    if _active_leases and _active_leases[0].get('finder') is not None:
        lease = _active_leases[0]
        _loader_lease_active(lease)
        return (BuiltinImporter, FrozenImporter, lease['finder'])
    return (BuiltinImporter, FrozenImporter, PathFinder)


def _validate_installation_manifest(manifest):
    """Validate exact canonical evidence before using any executable record."""
    policy = environment_contract()['installation_manifest']
    if type(manifest) is not dict or len(manifest) != policy['entry_count']:
        raise ValueError('Installation manifest entry inventory differs')
    executables = {}
    for label, entry in manifest.items():
        if (type(label) is not str or type(entry) is not dict
                or set(entry) != ({'content', 'distribution', 'version', 'role', 'file_type'}
                                 | ({'authoritative'} if label.startswith('source_egg_info_mirror/') else set()))):
            raise ValueError('Malformed canonical installation record')
        if label.startswith('VERIFIED_VENV_PURELIB/') and Path(label).suffix.lower() in ('.py', '.pyd', '.dll'):
            _protected_content_path(label)
            if (entry['role'] != 'installed_dependency' or entry['file_type'] != Path(label).suffix
                    or type(entry['content']) is not str
                    or re.fullmatch('[0-9a-f]{64}', entry['content']) is None):
                raise ValueError('Malformed protected executable record')
            executables[label] = entry['content']
    if (_sha(canonical_bytes(manifest)) != policy['sha256']
            or policy['sha256'] != DEPENDENCY_MANIFEST_SHA256):
        raise ValueError('Pinned installation manifest differs')
    if executables.get('VERIFIED_VENV_PURELIB/six.py') != environment_contract()['importer_policy']['source_sha256']:
        raise ValueError('Required first-load source absent from installation manifest')
    return executables


def _verify_loaded_protected_modules(lease, *, bootstrap=False):
    """Bind trusted bootstrap identities, then require issued loaders for new imports."""
    bound = lease.setdefault('loaded_modules', {})
    for name, module in tuple(_modules.items()):
        origin = getattr(module, '__file__', None)
        if not isinstance(origin, str) or not Path(origin).is_absolute():
            continue
        label = _protected_origin_label(origin)
        if label is None:
            continue
        spec = getattr(module, '__spec__', None)
        loader = getattr(module, '__loader__', None)
        canonical_name = {'_csparsetools': 'scipy.sparse._csparsetools',
                          '_moduleTNC': 'scipy.optimize._moduleTNC',
                          '_ni_label': 'scipy.ndimage._ni_label',
                          '_cyutility': 'sklearn._cyutility'}.get(name, name)
        if canonical_name != name:
            expected_label = 'VERIFIED_VENV_PURELIB/' + canonical_name.replace('.', '/') + '.cp312-win_amd64.pyd'
            if (_modules.get(canonical_name) is not module or type(loader) is not _VerifiedExtensionLoader
                    or label != expected_label):
                raise ValueError('Reviewed native alias identity/origin changed')
        if (spec is None or spec.name != canonical_name or spec.origin != origin or spec.loader is not loader
                or label not in lease['executables']):
            raise ValueError('Loaded protected origin or specification differs: ' + name)
        if name in bound:
            old = bound[name]
            if module is not old[0] or spec is not old[1] or loader is not old[2] or origin != old[3]:
                raise ValueError('Loaded protected module identity changed: ' + name)
        elif bootstrap:
            if name not in _BOOTSTRAP_MODULES or type(loader) is not SourceFileLoader:
                raise ValueError('Unapproved protected module present at bootstrap: ' + name)
        elif type(loader) is _VerifiedSourceLoader:
            _verify_source_loader(loader, name)
        elif type(loader) is _VerifiedExtensionLoader:
            if loader._lease is not lease or loader._label != label or loader.path != origin:
                raise ValueError('Loaded native origin not bound to issuing lease')
        else:
            raise ValueError('Protected module did not use an issued verified loader: ' + name)
        _pinned_executable_bytes(lease, label)
        bound[name] = (module, spec, loader, origin)
    for name, (module, spec, loader, origin) in bound.items():
        if (_modules.get(name) is not module or getattr(module, '__spec__', None) is not spec
                or getattr(module, '__loader__', None) is not loader
                or getattr(module, '__file__', None) != origin
                or spec.origin != origin or spec.loader is not loader):
            raise ValueError('Protected module binding was removed or replaced: ' + name)
        if type(loader) is _VerifiedSourceLoader:
            _verify_source_loader(loader, name)
        elif type(loader) is _VerifiedExtensionLoader:
            _verify_extension_loader(loader, spec)


def _load_approved_dependencies(lease):
    # Fixed reviewed dependency sequence. No caller-supplied name or dispatcher.
    _begin_approved_dependency_transition(lease)
    import pandas
    import dateutil.tz
    import sklearn
    import xgboost
    import six.moves
    import six.moves._thread
    import six.moves.winreg
    import six.moves.configparser
    import six.moves.urllib.parse
    _finish_approved_dependency_transition(lease)
    verify_loaded_dependency_importers(lease['anchor'])


def _import_origins():
    origins = {}
    for name in (*_PROJECT_MODULES, *_DEPENDENCY_MODULES):
        root = ROOT / ('src/epl_models' if name.startswith('epl_models.') else
                       'src' if name == 'epl_pipeline' else '.venv/Lib/site-packages')
        spec = PathFinder.find_spec(name, [str(root)])
        origin = None if spec is None or not spec.has_location else spec.origin
        loaded = _modules.get(name)
        if loaded is not None:
            loaded_spec = getattr(loaded, '__spec__', None)
            if loaded_spec is None or loaded_spec.origin != origin or getattr(loaded, '__file__', None) != origin:
                raise ValueError('Loaded module and fixed discovery disagree')
        origins[name] = origin
    return origins


def _verify_import_origins(manifest):
    origins = _import_origins()
    if not origins:
        raise ValueError('Missing fixed import origins')
    for name, value in origins.items():
        if value is None or not Path(value).is_absolute():
            raise ValueError('Missing or namespace-only import origin')
        path = Path(value)
        if '.runtime' in path.parts or not path.is_file():
            raise ValueError('Runtime or nonexistent import origin')
        if name.startswith(('epl_models.', 'epl_pipeline')):
            if not path.is_relative_to(ROOT / 'src'):
                raise ValueError('External project import')
        else:
            matches = [label + '/' + path.relative_to(root).as_posix()
                       for label, root in _dependency_roots().items() if path.is_relative_to(root)]
            if len(matches) != 1 or matches[0] not in manifest:
                raise ValueError('Unreviewed dependency import')
        _regular_bytes(path)


def _repository_state():
    return head_commit(), bool(working_tree_dirty() or staged_names())


def _reviewed_tree(expected_head):
    metadata = release_commit_metadata(ReleasePosition.HEAD)
    if metadata['commit'] != expected_head:
        raise ValueError('Implementation commit differs from fixed Git evidence')
    return metadata['entries']


def validate_runtime_layout():
    """B1 has no journal: runtime must be absent and never read as configuration."""
    if (ROOT / '.runtime').exists() or (ROOT / '.runtime').is_symlink():
        raise ValueError('B1 requires an absent runtime directory')


def _six_constant(c):
    if type(c) is CodeType:
        return _six_code(c)
    if type(c) is bytes:
        return {'bytes': c.hex()}
    if type(c) is tuple:
        return {'tuple': [_six_constant(x) for x in c]}
    if type(c) is frozenset:
        return {'frozenset': sorted((_six_constant(x) for x in c), key=lambda v: json.dumps(v, sort_keys=True))}
    if c is None or type(c) in (str, int, bool, float):
        return c
    raise ValueError('Unsupported constant')

def _six_code(c):
    return {'argcount': c.co_argcount, 'posonlyargcount': c.co_posonlyargcount, 'kwonlyargcount': c.co_kwonlyargcount, 'nlocals': c.co_nlocals, 'stacksize': c.co_stacksize, 'flags': c.co_flags, 'code': c.co_code.hex(), 'consts': [_six_constant(x) for x in c.co_consts], 'names': list(c.co_names), 'varnames': list(c.co_varnames), 'freevars': list(c.co_freevars), 'cellvars': list(c.co_cellvars), 'exceptiontable': c.co_exceptiontable.hex()}

def _six_descriptor(value, six):
    if not type(value) in (six.MovedModule, six.MovedAttribute):
        raise ValueError('Unreviewed six structure or binding')
    return {'type': type(value).__name__, 'name': value.name, 'module': value.mod, **({'attribute': value.attr} if type(value) is six.MovedAttribute else {})}

def _six_fingerprint(six):
    h = six._importer
    if not (_same_importers(meta_path[:3], _importer_prefix()) and len(meta_path) == 4):
        raise ValueError('Unreviewed six structure or binding')
    if not (meta_path[3] is h and type(h) is six._SixMetaPathImporter):
        raise ValueError('Unreviewed six structure or binding')
    if not (set(vars(h)) == {'name', 'known_modules'} and h.name == 'six' and (type(h.known_modules) is dict)):
        raise ValueError('Unreviewed six structure or binding')
    if not len(h.known_modules) == 55:
        raise ValueError('Unreviewed six structure or binding')
    known = {}
    for name, value in sorted(h.known_modules.items()):
        if not (type(name) is str and (name == 'six.moves' or name.startswith('six.moves.'))):
            raise ValueError('Unreviewed six structure or binding')
        if type(value) is six.MovedModule:
            target = _six_descriptor(value, six)
        else:
            if not (isinstance(value, ModuleType) and type(value).__module__ == 'six'):
                raise ValueError('Unreviewed six structure or binding')
            attrs = vars(type(value)).get('_moved_attributes', [])
            target = {'type': type(value).__name__, 'name': vars(value)['__name__'], 'attributes': [_six_descriptor(x, six) for x in attrs]}
        known[name] = target
    classes = tuple(obj for label, obj in _six_protocol_objects(six) if label.startswith('class.') and label.count('.') == 1)
    methods = {}
    for cls in classes:
        for name, fn in sorted(vars(cls).items()):
            if type(fn) is FunctionType:
                if not fn.__globals__ is vars(six):
                    raise ValueError('Unreviewed six structure or binding')
                if fn.__closure__ is not None:
                    if not (fn.__code__.co_freevars == ('__class__',) and len(fn.__closure__) == 1 and (fn.__closure__[0].cell_contents is cls)):
                        raise ValueError('Unreviewed six structure or binding')
                methods[cls.__name__ + '.' + name] = {'code': _six_code(fn.__code__), 'defaults': _six_constant(fn.__defaults__), 'kwdefaults': fn.__kwdefaults__, 'closure_class': cls.__name__ if fn.__closure__ else None, 'module': fn.__module__, 'qualname': fn.__qualname__}
    fn = six._import_module
    if not (type(fn) is FunctionType and fn.__globals__ is vars(six) and (fn.__closure__ is None)):
        raise ValueError('Unreviewed six structure or binding')
    methods['_import_module'] = {'code': _six_code(fn.__code__), 'defaults': _six_constant(fn.__defaults__)}
    if not (six.spec_from_loader is spec_from_loader and six.sys is _modules['sys'] and (six.types is _modules['types']) and (six.PY3 is True)):
        raise ValueError('Unreviewed six structure or binding')
    b = vars(six)['__builtins__']
    if not type(b) is dict:
        raise ValueError('Unreviewed six structure or binding')
    for name in ('__import__', 'getattr', 'setattr', 'delattr', 'hasattr', 'isinstance', 'super', 'KeyError', 'ImportError', 'AttributeError'):
        if not b[name] is vars(_modules['builtins'])[name]:
            raise ValueError('Unreviewed six structure or binding')
    globals_record = {'sys': 'trusted sys', 'sys.modules_same': six.sys.modules is _modules, 'types': 'trusted types', 'PY3': True, 'spec_from_loader': _six_code(spec_from_loader.__code__), 'builtins': {name: vars(_modules['builtins'])[name].__module__ + '.' + vars(_modules['builtins'])[name].__qualname__ for name in ('__import__', 'getattr', 'setattr', 'delattr', 'hasattr', 'isinstance', 'super', 'KeyError', 'ImportError', 'AttributeError')}}
    globals_record['spec_from_loader_defaults'] = _six_constant(spec_from_loader.__defaults__)
    globals_record['spec_from_loader_kwdefaults'] = dict(spec_from_loader.__kwdefaults__)
    layouts = {cls.__name__: {'bases': [base.__module__ + '.' + base.__qualname__ for base in cls.__bases__],
               'fields': sorted(set(vars(cls)) - _six_transition_fields('class.' + cls.__name__)),
               'package_marker': vars(cls).get('__path__')}
               for cls in classes}
    return (known, {'hook_is_module_importer': True, 'exact_type': True, 'count': 1, 'index': 3,
                   'methods': methods, 'globals': globals_record, 'class_layouts': layouts,
                   'dispatch_policy': 'closed_identity_inventories_with_one_fixed_pre_yield_lazy_transition'})

def _six_identities():
    s = _modules['six']
    h = s._importer
    refs = [('module', s), ('importer', h), ('class', s._SixMetaPathImporter), ('mapping', h.known_modules)]
    for key, value in sorted(h.known_modules.items()):
        refs.extend([(key + '.key', key), (key + '.value', value), (key + '.type', type(value))])
        if type(value) is not s.MovedModule:
            refs.append((key + '.class', vars(s)[type(value).__name__]))
    for clsname in ('_SixMetaPathImporter', 'MovedModule', 'MovedAttribute', '_LazyDescr'):
        cls = vars(s)[clsname]
        refs.append((clsname, cls))
        for name, fn in sorted(vars(cls).items()):
            if type(fn) is FunctionType:
                refs.extend([(clsname + '.' + name, fn), (clsname + '.' + name + '.code', fn.__code__), (clsname + '.' + name + '.globals', fn.__globals__)])
                if fn.__closure__:
                    refs.append((clsname + '.' + name + '.closure', fn.__closure__))
                    refs.extend(((clsname + '.' + name + '.cell' + str(i), c.cell_contents) for i, c in enumerate(fn.__closure__)))
    for name in ('_import_module', 'spec_from_loader', 'sys', 'types', 'PY3', '__builtins__'):
        refs.append(('global.' + name, vars(s)[name]))
    for name in ('__import__', 'getattr', 'setattr', 'delattr', 'hasattr', 'isinstance', 'super', 'KeyError', 'ImportError', 'AttributeError'):
        refs.append(('builtin.' + name, vars(s)['__builtins__'][name]))
    refs.extend(_six_dispatch_references(s))
    return refs


def _six_protocol_objects(six):
    classes = ('_SixMetaPathImporter', 'MovedModule', 'MovedAttribute', '_LazyDescr',
               '_LazyModule', '_MovedItems', 'Module_six_moves_urllib_parse',
               'Module_six_moves_urllib_error', 'Module_six_moves_urllib_request',
               'Module_six_moves_urllib_response', 'Module_six_moves_urllib_robotparser',
               'Module_six_moves_urllib')
    objects = [('class.' + name, vars(six)[name]) for name in classes]
    objects.extend(('known.' + name, value) for name, value in sorted(six._importer.known_modules.items()))
    for label, obj in tuple(objects):
        for descriptor in vars(obj).get('_moved_attributes', ()):
            objects.append((label + '.descriptor.' + descriptor.name, descriptor))
    return objects


def _six_transition_fields(label):
    # Only these fields change in the fixed pre-yield dependency sequence.
    return {
        'class._MovedItems': frozenset(('_thread', 'winreg')),
        'known.six.moves': frozenset(('__loader__', '__package__', '__spec__', '_thread', 'winreg', 'configparser', 'urllib')),
        'known.six.moves.urllib': frozenset(('__loader__', '__package__', '__spec__', 'parse')),
        'known.six.moves.urllib_parse': frozenset(('__loader__', '__package__', '__spec__')),
        'known.six.moves.urllib.parse': frozenset(('__loader__', '__package__', '__spec__')),
    }.get(label, frozenset())


def _six_dispatch_references(six):
    """Retain dispatch inventories, containers and function bindings by identity.

    The few omitted fields are separately checked at the single bounded lazy
    transition and then frozen. No arbitrary instance-level cache is permitted.
    """
    refs = []
    def retain(label, value):
        refs.append((label, value))
        if type(value) in (tuple, list):
            for index, child in enumerate(value): retain(label + '.' + str(index), child)
        elif type(value) is dict:
            for key, child in sorted(value.items()):
                refs.append((label + '.key.' + key, key))
                retain(label + '.value.' + key, child)
    def function(label, fn):
        retain(label, fn)
        for field in ('__code__', '__defaults__', '__kwdefaults__', '__closure__'):
            retain(label + field, getattr(fn, field))
        retain(label + '.globals', fn.__globals__)
        for index, cell in enumerate(fn.__closure__ or ()):
            retain(label + '.cell.' + str(index), cell.cell_contents)
        for name in sorted(set(fn.__code__.co_names)):
            refs.append((label + '.global_present.' + name, name in fn.__globals__))
            if name in fn.__globals__: retain(label + '.global.' + name, fn.__globals__[name])
            elif name in vars(_modules['builtins']): retain(label + '.builtin.' + name, vars(_modules['builtins'])[name])
    for label, obj in _six_protocol_objects(six):
        refs.append((label, obj))
        if isinstance(obj, type): retain(label + '.bases', obj.__bases__)
        for key, value in sorted(vars(obj).items()):
            if key in _six_transition_fields(label): continue
            retain(label + '.' + key, value)
            if type(value) is FunctionType: function(label + '.' + key, value)
            elif type(value) is property:
                for part in ('fget', 'fset', 'fdel'):
                    fn = getattr(value, part)
                    if fn is not None: function(label + '.' + key + '.' + part, fn)
    function('six._import_module', six._import_module)
    function('six.spec_from_loader', six.spec_from_loader)
    for field in ('__path__', '__package__', '__loader__', '__spec__', 'moves'):
        retain('six.' + field, vars(six)[field])
    return refs


def _six_lazy_references(six):
    refs = []
    for label, obj in _six_protocol_objects(six):
        for key in sorted(_six_transition_fields(label)):
            refs.append((label + '.' + key + '.present', key in vars(obj)))
            if key in vars(obj):
                value = vars(obj)[key]
                refs.append((label + '.' + key, value))
                if key == '__spec__' and value is not None:
                    for field, item in sorted(vars(value).items()):
                        refs.append((label + '.spec.' + field, item))
                        if type(item) is list:
                            refs.extend((label + '.spec.' + field + '.' + str(i), v) for i, v in enumerate(item))
    refs.extend(('registered.' + name, module) for name, module in sorted(tuple(_modules.items()))
                if name == 'six' or name.startswith('six.'))
    return tuple(refs)


def _same_references(actual, expected):
    return (len(actual) == len(expected) and all(a == e and value is original
            for (a, value), (e, original) in zip(actual, expected, strict=True)))


def _begin_approved_dependency_transition(lease):
    if lease['lazy_state'] != 'first_load':
        raise ValueError('Approved dependency transition was already attempted')
    verify_loaded_dependency_importers(lease['anchor'])
    lease['lazy_state'] = 'loading'


def _finish_approved_dependency_transition(lease):
    _loader_lease_active(lease)
    if lease['lazy_state'] != 'loading':
        raise ValueError('Expected the one active dependency transition')
    # Spend the transition even when validation fails; retry cannot bless drift.
    lease['lazy_state'] = 'failed'
    six = lease['references'][0][1]
    if not _same_references(tuple(_six_identities()), lease['references']):
        raise ValueError('Static importer state changed during dependency imports')
    known = six._importer.known_modules
    expected = {'six': six, 'six.moves': six.moves,
                'six.moves._thread': _modules.get('_thread'), 'six.moves.winreg': _modules.get('winreg'),
                'six.moves.configparser': _modules.get('configparser'),
                'six.moves.urllib': known['six.moves.urllib'],
                'six.moves.urllib.parse': known['six.moves.urllib.parse']}
    actual = {name: module for name, module in tuple(_modules.items()) if name == 'six' or name.startswith('six.')}
    if (set(actual) != set(expected) or any(value is None or actual[name] is not value for name, value in expected.items())
            or any(name in vars(six._MovedItems) for name in ('_thread', 'winreg'))):
        raise ValueError('Unknown or incomplete six lazy registrations')
    for name in ('_thread', 'winreg', 'configparser', 'urllib'):
        if vars(six.moves).get(name) is not expected['six.moves.' + name]:
            raise ValueError('Substituted resolved six identity')
    if vars(expected['six.moves.urllib']).get('parse') is not expected['six.moves.urllib.parse']:
        raise ValueError('Substituted urllib resolution')
    for name in ('six.moves', 'six.moves.urllib', 'six.moves.urllib.parse'):
        module = expected[name]
        spec = vars(module).get('__spec__')
        package = name if name != 'six.moves.urllib.parse' else 'six.moves.urllib'
        locations = None if name == 'six.moves.urllib.parse' else []
        if (vars(module).get('__loader__') is not six._importer or vars(module).get('__package__') != package
                or spec is None or spec.name != name or spec.loader is not six._importer
                or spec.origin is not None or spec.submodule_search_locations != locations):
            raise ValueError('Unapproved lazy package specification')
    lease['lazy_references'] = _six_lazy_references(six)
    lease['lazy_state'] = 'resolved'
    verify_loaded_dependency_importers(lease['anchor'])


# Only active leases retain identities. No serialized object can rejoin this list.
_active_leases = []


class _DependencyImportAnchor:
    """Opaque, process-local evidence; never payload or release authority."""
    __slots__ = ()

    def __new__(cls, *args, **kwargs):
        raise TypeError('Import anchors are issued only by an active environment lease')

    @property
    def final_test_authorized(self):
        return False

    def __setattr__(self, name, value):
        raise TypeError('Immutable import anchor')

    def __reduce_ex__(self, protocol):
        raise TypeError('Import anchors cannot be serialized or cloned')

    def __copy__(self):
        raise TypeError('Import anchors cannot be cloned')

    def __deepcopy__(self, memo):
        raise TypeError('Import anchors cannot be cloned')


def _active_lease(value, field):
    for lease in _active_leases:
        if lease[field] is value and lease['active']:
            if (lease['pid'] != _process_id() or lease['process'] is not _current_process()
                    or lease['thread'] is not _current_thread()):
                raise ValueError('Environment lease belongs to another process or thread')
            return lease
    raise ValueError('Expected evidence issued by the active environment lease')


def _review_six_source(lease=None):
    policy = environment_contract()['importer_policy']
    purelib = ROOT / '.venv/Lib/site-packages'
    path = purelib / 'six.py'
    spec = PathFinder.find_spec('six', [str(purelib)])
    selected = PathFinder.find_spec('six')
    if (spec is None or spec.name != 'six' or not spec.has_location
            or spec.origin != str(path) or type(spec.loader) is not SourceFileLoader
            or spec.loader.name != 'six' or spec.loader.path != str(path)
            or selected is None or selected.origin != str(path)
            or type(selected.loader) is not SourceFileLoader
            or selected.loader.name != 'six' or selected.loader.path != str(path)):
        raise ValueError('Unreviewed six origin or source loader')
    raw = (_pinned_executable_bytes(lease, policy['normalized_path']) if lease is not None
           else _regular_bytes(path))
    if _sha(raw) != policy['source_sha256']:
        raise ValueError('Unreviewed six source bytes')
    # Header hygiene is independent of execution; the verified loader ignores pyc bodies.
    for cache in sorted((purelib / '__pycache__').glob('six.*.pyc')):
        _validate_cache(cache)
    metadata = BytesParser().parsebytes(_regular_bytes(purelib / 'six-1.17.0.dist-info/METADATA'))
    if (metadata.get_all('Name') != [policy['distribution']]
            or metadata.get_all('Version') != [policy['version']]):
        raise ValueError('Unreviewed six distribution or version')
    return path


def _require_six_fingerprints(six):
    try:
        values = _six_fingerprint(six)
        hashes = tuple(_sha(canonical_bytes(value)) for value in values)
    except (AttributeError, KeyError, TypeError, RecursionError) as error:
        raise ValueError('Malformed six importer state') from error
    policy = environment_contract()['importer_policy']
    if hashes != (policy['known_module_sha256'], policy['runtime_method_sha256']):
        raise ValueError('Six structural fingerprints differ')
    return hashes


def establish_dependency_import_anchor(environment):
    """One verified first load in a single-threaded, active environment lease."""
    if type(environment) is not EnvironmentClosure:
        raise ValueError('Expected issued environment evidence')
    lease = _active_lease(environment, 'environment')
    if lease['attempted']:
        raise ValueError('Import anchor establishment was already attempted')
    lease['attempted'] = True
    if len(_live_threads()) != 1:
        raise ValueError('Import anchor establishment requires one live Python thread')
    _verify_startup_paths()
    if not _same_importers(meta_path, _importer_prefix()) or lease.get('finder') is None:
        raise ValueError('First load requires the issued protected finder')
    if any(name == 'six' or name.startswith('six.') for name in _modules):
        raise ValueError('Six must not be loaded before anchor establishment')
    path = _review_six_source(lease)
    # Fixed first load through the issued source-only loader and retained pin.
    import six
    if (_modules.get('six') is not six or type(six) is not ModuleType
            or six.__file__ != str(path) or six.__spec__.origin != str(path)
            or type(six.__loader__) is not _VerifiedSourceLoader
            or six.__loader__ is not six.__spec__.loader
            or six.__loader__.name != 'six' or six.__loader__.path != str(path)):
        raise ValueError('Loaded six disagrees with reviewed source loader')
    try:
        references = tuple(_six_identities())
        fingerprints = _require_six_fingerprints(six)
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError('Invalid first-load six identities') from error
    anchor = object.__new__(_DependencyImportAnchor)
    lease['references'] = references
    lease['fingerprints'] = fingerprints
    lease['anchor'] = anchor
    lease['lazy_state'] = 'first_load'
    lease['lazy_references'] = _six_lazy_references(six)
    verify_loaded_dependency_importers(anchor)
    return anchor


def verify_loaded_dependency_importers(anchor):
    """Verify persistent anchored state at this boundary; performs no imports."""
    if type(anchor) is not _DependencyImportAnchor:
        raise ValueError('Expected issued import anchor')
    lease = _active_lease(anchor, 'anchor')
    _verify_finder(lease['finder'])
    references = lease['references']
    try:
        six, importer, importer_class, known = (references[i][1] for i in range(4))
        if (_modules.get('six') is not six or type(six) is not ModuleType
                or vars(six).get('_importer') is not importer
                or vars(six).get('_SixMetaPathImporter') is not importer_class
                or type(importer) is not importer_class
                or vars(importer).get('known_modules') is not known
                or type(known) is not dict or any(type(key) is not str for key in known)
                or _modules['sys'].meta_path is not meta_path):
            raise ValueError('Six module, importer or registry identity changed')
        actual = tuple(_six_identities())
        if len(actual) != len(references):
            raise ValueError('Six identity inventory changed')
        for (label, expected), (actual_label, value) in zip(references, actual, strict=True):
            if label != actual_label or value is not expected:
                raise ValueError('Six anchored identity changed: ' + label)
        importer = references[1][1]
        if (len(meta_path) != 4
                or any(actual is not expected for actual, expected in zip(
                    meta_path, (*_importer_prefix(), importer), strict=True))):
            raise ValueError('Anchored importer order or count changed')
        six = references[0][1]
        if (lease['lazy_state'] not in ('first_load', 'resolved')
                or not _same_references(_six_lazy_references(six), lease['lazy_references'])):
            raise ValueError('Unapproved, reversed or incomplete six lazy transition')
        if _require_six_fingerprints(six) != lease['fingerprints']:
            raise ValueError('Anchored six structure changed')
        path = _review_six_source(lease)
        if six.__file__ != str(path) or six.__spec__.origin != str(path):
            raise ValueError('Anchored six origin changed')
    except (AttributeError, KeyError, TypeError, RecursionError) as error:
        raise ValueError('Malformed anchored six state') from error


def _lease_repository_unchanged(lease):
    if _repository_state() != lease['repository']:
        raise ValueError('Repository changed during verification lease')


def _lease_importers_unchanged(lease):
    if lease['anchor'] is None:
        if not _same_importers(meta_path, (BuiltinImporter, FrozenImporter, PathFinder)):
            raise ValueError('Unreviewed meta path hook at lease exit')
    else:
        verify_loaded_dependency_importers(lease['anchor'])
        _verify_loaded_protected_modules(lease)


def _lease_paths_unchanged(lease):
    _verify_startup_paths()
    if (tuple(_sys_path) != lease['paths']
            or len(path_hooks) != len(lease['path_hooks'])
            or any(a is not b for a, b in zip(path_hooks, lease['path_hooks'], strict=True))):
        raise ValueError('Import roots or path hooks changed during lease')


def _close_environment_lease(lease):
    failures = []
    try:
        # Run every independent check, even when another check already failed.
        for check in (_lease_repository_unchanged, _lease_paths_unchanged,
                      _lease_importers_unchanged):
            try:
                _active_lease(lease['environment'], 'environment')
                check(lease)
            except BaseException as error:
                failures.append(error)
        if lease.get('finder') is not None:
            try:
                _restore_verified_finder(lease)
            except BaseException as error:
                failures.append(error)
        for pin in reversed(lease.get('pins', [])):
            try:
                pin.__exit__(None, None, None)
            except BaseException as error:
                failures.append(error)
    finally:
        lease['pins'] = []
        lease['active'] = False
        _active_leases.remove(lease)
    return failures


class EnvironmentClosure(Mapping):
    """Immutable evidence. No consumer accepts this as authorization."""
    __slots__ = ('_record',)

    def __new__(cls, *args, **kwargs):
        raise TypeError('EnvironmentClosure is issued only by verification')

    def __getitem__(self, key):
        return self._record[key]

    def __iter__(self):
        return iter(self._record)

    def __len__(self):
        return len(self._record)

    def __setattr__(self, name, value):
        raise TypeError('Immutable verification evidence')

    @property
    def dependency_import_anchor(self):
        lease = _active_lease(self, 'environment')
        if lease['anchor'] is None:
            raise ValueError('Dependencies have not been anchored')
        return lease['anchor']


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(child) for key, child in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(child) for child in value)
    return value


def _verify_environment_inputs(expected_head, reviewed_closure):
    """Fixed repository and installation inspection, without issuing a lease."""
    validate_runtime_layout()
    current, dirty = _repository_state()
    if current != expected_head or dirty:
        raise ValueError('Dirty, staged or wrong implementation checkout')
    tree = _reviewed_tree(expected_head)
    protected = {p: entry for p, entry in tree.items()
                 if p.startswith(('src/', 'config/')) or p in _ROOT_FILES}
    if set(reviewed_closure) != set(protected):
        raise ValueError('Incomplete or excessive protected inventory')
    actual = set()
    for root in (ROOT / 'src', ROOT / 'config'):
        for path in _walk(root):
            relative = path.relative_to(ROOT).as_posix()
            if path.suffix == '.pyc':
                _validate_cache(path)
                continue
            if path.is_relative_to(ROOT / 'src/epl_pipeline.egg-info'):
                continue  # Validated completely by the registration manifest below.
            actual.add(relative)
    actual.update(p for p in _ROOT_FILES if (ROOT / p).exists())
    if actual != set(protected):
        raise ValueError('Missing, extra or ignored protected input')
    source_hashes = {}
    for relative, entry in protected.items():
        if (re.fullmatch(r'[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*', relative) is None
                or any(p in ('.', '..') for p in relative.split('/'))
                or entry[0] not in ('100644', '100755')):
            raise ValueError('Unreviewed path or Git mode')
        raw = _regular_bytes(ROOT / relative)
        blob = hashlib.sha1(b'blob ' + str(len(raw)).encode('ascii') + b'\0' + raw).hexdigest()
        if blob != entry[1] or _sha(raw) != reviewed_closure[relative]:
            raise ValueError('Reviewed blob/content mismatch')
        source_hashes[relative] = _sha(raw)
    _verify_runtime()
    _verify_startup()
    _verify_dependency_versions()
    manifest = _dependency_manifest()
    digest = _sha(canonical_bytes(manifest))
    if digest != DEPENDENCY_MANIFEST_SHA256:
        raise ValueError('Pinned installation manifest differs')
    _verify_import_origins(manifest)
    return current, dirty, source_hashes, manifest


@contextmanager
def verify_environment(expected_head, reviewed_closure):
    """Validate and automatically anchor the fixed checkout before yielding evidence."""
    if type(expected_head) is not str or re.fullmatch('[0-9a-f]{40}', expected_head) is None:
        raise ValueError('Expected complete implementation object ID')
    if type(reviewed_closure) is not dict or not reviewed_closure:
        raise ValueError('Expected reviewed source/configuration closure')
    if _active_leases:
        raise ValueError('An environment lease is already active')
    resources, failures, lease = [], [], None
    original = None
    traceback = None
    try:
        workspace_manager = inspect_workspace(ROOT)
        workspace = workspace_manager.__enter__()
        resources.append(workspace_manager)
        mutex = workspace_mutex(workspace)
        mutex.__enter__()
        resources.append(mutex)
        parse_canonical(_regular_bytes(ROOT / 'config/experiments/final_test_gate-v2.json'), 'final-test-gate-v2')
        current, dirty, source_hashes, manifest = _verify_environment_inputs(expected_head, reviewed_closure)
        executables = _validate_installation_manifest(manifest)
        executables.update({'VERIFIED_REPOSITORY_SRC/' + name.removeprefix('src/'): digest
                            for name, digest in source_hashes.items() if name.startswith('src/') and name.endswith('.py')})
        record = {'source_hashes': source_hashes, 'dependency_hashes': manifest,
                  'dependency_manifest_sha256': _sha(canonical_bytes(manifest)), 'final_test_authorized': False}
        evidence = object.__new__(EnvironmentClosure)
        object.__setattr__(evidence, '_record', _freeze(record))
        lease = {'environment': evidence, 'active': True, 'attempted': False, 'anchor': None,
                 'pid': _process_id(), 'process': _current_process(), 'thread': _current_thread(),
                 'repository': (current, dirty), 'paths': tuple(_sys_path),
                 'path_hooks': tuple(path_hooks), 'executables': executables, 'pins': []}
        _active_leases.append(lease)
        _verify_loaded_protected_modules(lease, bootstrap=True)
        _install_verified_finder(lease)
        establish_dependency_import_anchor(evidence)
        _load_approved_dependencies(lease)
        _verify_loaded_protected_modules(lease)
        verify_loaded_dependency_importers(lease['anchor'])
        yield evidence
    except BaseException as error:
        original, traceback = error, error.__traceback__
    finally:
        if lease is not None:
            try:
                failures.extend(_close_environment_lease(lease))
            except BaseException as error:
                failures.append(error)
        for resource in reversed(resources):
            try:
                resource.__exit__(None, None, None)
            except BaseException as error:
                failures.append(error)
    if original is not None:
        if failures:
            if original.__cause__ is not None:
                failures.insert(0, original.__cause__)
            raise original.with_traceback(traceback) from BaseExceptionGroup('Environment lease exit failures', failures)
        raise original.with_traceback(traceback)
    if len(failures) == 1:
        raise failures[0]
    if failures:
        raise BaseExceptionGroup('Environment lease exit failures', failures)
