"""Local A/B host diagnostics; no endpoint, execution authority or payload log.

The unchanged PreviewProcess owns launch, communicate and cleanup. This adapter
observes its transport return values and existing record, then persists only an
allowlisted projection before returning/re-raising to PreviewService.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from threading import Event, Thread
from uuid import UUID

from .preview_process import PreviewProcess


MAX_DOCUMENT_BYTES = 16384
MAX_ERROR_CHARS = 8192
MAX_FRAMES = 12
MAX_TRANSPORT_CALLS = 2
MAX_PROCESS_SAMPLES = 40
MAX_PROCESS_SNAPSHOT = 4096
MAX_PROCESS_CHAIN = 4
_NATIVE_MARKERS = {
    'Windows fatal exception: access violation': 'WINDOWS_ACCESS_VIOLATION',
    'Windows fatal exception: stack overflow': 'WINDOWS_STACK_OVERFLOW',
    'Fatal Python error: Segmentation fault': 'PYTHON_FATAL_SEGMENTATION_FAULT',
    'Fatal Python error: Aborted': 'PYTHON_FATAL_ABORT',
    'Fatal Python error: Illegal instruction': 'PYTHON_FATAL_ILLEGAL_INSTRUCTION',
    'Fatal Python error: Bus error': 'PYTHON_FATAL_BUS_ERROR',
    'Timeout (0:00:30)!': 'FAULTHANDLER_TIMEOUT_30_SECONDS',
}
_WINDOWS_STATUS = {0xc0000005: 'ACCESS_VIOLATION', 0xc00000fd: 'STACK_OVERFLOW',
    0xc000001d: 'ILLEGAL_INSTRUCTION', 0xc0000409: 'STACK_BUFFER_OVERRUN',
    0xc0000374: 'HEAP_CORRUPTION', 0xc0000094: 'INTEGER_DIVIDE_BY_ZERO'}
_CODE = re.compile(r'[A-Z][A-Z0-9_]{0,95}\Z')
_TYPE = re.compile(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*\Z')
_HEX = re.compile(r'[a-f0-9]{64}\Z')
_SAFE_CODES = frozenset(('PREVIEW_CHILD_FAILED', 'PREVIEW_TIMEOUT', 'PREVIEW_BINDING_MISMATCH',
    'PREVIEW_EXECUTION_FAILED', 'PREVIEW_CLEANUP_UNCONFIRMED', 'PREVIEW_RUNTIME_CLOSED',
    'PREVIEW_PROCESS_BUSY', 'FIT_FORBIDDEN', 'INPUT_BINDING_MISMATCH', 'INVALID_COLUMNS',
    'INVALID_VALUES', 'THREAD_LIMIT', 'PROBE_CONTENT_NOT_ALLOWLISTED',
    'PROBE_CAUGHT_RESOURCE_DENIAL', 'TRAINING_CANDIDATE_EXECUTION_NOT_QUALIFIED',
    # Existing literal codes in candidate_runtime_policy/sources/initialization.
    # This static projection list grants no admission and accepts no prefix wildcard.
    'WDL_RUNTIME_ALREADY_CAPTURED', 'WDL_RUNTIME_BYTES_MISMATCH', 'WDL_RUNTIME_CANDIDATE_MISMATCH',
    'WDL_RUNTIME_CAPTURE_MISSING', 'WDL_RUNTIME_DISABLED', 'WDL_RUNTIME_FILE_CHANGED',
    'WDL_RUNTIME_FILE_UNAVAILABLE', 'WDL_RUNTIME_INTERPRETER_MISMATCH', 'WDL_RUNTIME_INVENTORY_MISMATCH',
    'WDL_RUNTIME_JOB_MISMATCH', 'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH', 'WDL_RUNTIME_NAMESPACE_MISMATCH',
    'WDL_RUNTIME_NOT_AUTHORIZED', 'WDL_RUNTIME_PARENT_WORKER_MISMATCH', 'WDL_RUNTIME_POLICY_EXPIRED',
    'WDL_RUNTIME_POLICY_INVALID', 'WDL_RUNTIME_POLICY_UNVERIFIED', 'WDL_RUNTIME_REVIEW_MISMATCH',
    'WDL_RUNTIME_REVIEW_PENDING', 'WDL_RUNTIME_REVIEW_UNVERIFIED', 'WDL_RUNTIME_SOURCE_MAP_INVALID',
    'WDL_RUNTIME_TASK_UNSUPPORTED', 'WDL_RUNTIME_UNSAFE_PATH', 'WDL_RUNTIME_V2_REQUIRED',
    'WDL_RUNTIME_VERSION_INCOMPATIBLE', 'WDL_RUNTIME_FITTING_OR_SERIALIZATION_FORBIDDEN',
    'WDL_RUNTIME_OPERATION_MONITOR_UNAVAILABLE', 'WDL_RUNTIME_PRELOADED_SOURCE',
    'WDL_RUNTIME_SOURCE_WRITE_FORBIDDEN', 'WDL_RUNTIME_UNPINNED_IMPORT',
    'WDL_RUNTIME_DEPENDENCY_INITIALIZATION_UNVERIFIED'))
_SAFE_TYPES = frozenset(('RuntimeError', 'ValueError', 'TypeError', 'KeyError', 'OSError',
    'PermissionError', 'FileNotFoundError', 'TimeoutError', 'TimeoutExpired',
    'PreviewProcessError', 'RuntimePolicyError', 'VersionError', 'ImportError',
    'ModuleNotFoundError', 'AttributeError', 'AssertionError'))


def _code(value):
    return value if isinstance(value, str) and _CODE.fullmatch(value) and value in _SAFE_CODES else None


def _type(value):
    if isinstance(value, str) and len(value) <= 96 and _TYPE.fullmatch(value):
        short = value.rsplit('.', 1)[-1]
        if short in _SAFE_TYPES:
            return short
    return 'unknown'


def _error(value):
    """Never serialize an exception's args, stdout, locals or arbitrary message."""
    if isinstance(value, dict):
        kind, message = value.get('type'), value.get('message')
    else:
        kind, message = type(value).__name__, str(value)
    return {'type': _type(kind),
            'message_code': _code(message), 'arbitrary_message_omitted': True}


def _source(path, roots):
    """Lexical location only; this never grants resource admission or reads it."""
    normalized = path.replace('\\', '/')
    for label, root in roots.items():
        prefix = str(root).replace('\\', '/').rstrip('/') + '/'
        if normalized.casefold().startswith(prefix.casefold()):
            relative = normalized[len(prefix):]
            if (len(relative) <= 180 and '..' not in relative.split('/')
                    and re.fullmatch(r'[A-Za-z0-9_./-]+', relative)):
                return {'root': label, 'relative_source': relative}
    return {'root': 'unknown', 'path_token': hashlib.sha256(path.encode('utf-8')).hexdigest()[:16]}


def project_stderr(text, roots):
    """Keep bounded traceback locations/type/code, never traceback source lines."""
    if not isinstance(text, str):
        return {'available': False}
    sample = text[-MAX_ERROR_CHARS:]
    frames, frame_count, terminal, markers, marker_count = [], 0, None, [], 0
    no_python_frame = False
    for line in sample.splitlines():
        marker = _NATIVE_MARKERS.get(line.strip())
        if marker is not None:
            marker_count += 1
            markers.append(marker)
            del markers[:-4]
        no_python_frame |= line.strip() == '<no Python frame>'
        frame = re.fullmatch(r'\s*File "([^"\r\n]+)", line ([0-9]{1,9})(?:,? in ([A-Za-z0-9_<>.]{1,96}))?\s*', line)
        if frame:
            frame_count += 1
            frames.append({**_source(frame[1], roots), 'line': int(frame[2]), 'function': frame[3]})
            if len(frames) > MAX_FRAMES:
                del frames[0]
        match = re.fullmatch(r'([A-Za-z_][A-Za-z0-9_.]{0,95}(?:Error|Exception))(?:: (.*))?', line)
        if match:
            terminal = {'type': _type(match[1]), 'message_code': _code(match[2])}
    return {'available': True, 'characters': len(text), 'sample_truncated': len(text) > MAX_ERROR_CHARS,
            'frames': frames, 'sample_frame_count': frame_count, 'frames_truncated': frame_count > MAX_FRAMES,
            'terminal_error': terminal, 'native_markers': markers,
            'native_marker_count_in_sample': marker_count, 'native_markers_truncated': marker_count > 4,
            'no_python_frame_reported': no_python_frame, 'non_location_text_omitted': True}


def project_exit_status(value, platform=os.name):
    """An exit-status interpretation, never a fault location or root cause."""
    status = value & 0xffffffff if (platform == 'nt' and type(value) is int
        and -(2 ** 31) <= value <= 0xffffffff) else None
    return {'windows_status_hex': None if status is None else f'0x{status:08x}',
            'windows_status_name': _WINDOWS_STATUS.get(status, 'unknown'),
            'fault_module': 'unknown', 'fault_module_version': 'unknown', 'fault_offset': 'unknown'}


def _filetime_utc(value):
    if type(value) is not int or value <= 0:
        raise ValueError('PROCESS_CREATION_TIME_UNAVAILABLE')
    seconds, fraction = divmod(value, 10_000_000)
    stamp = datetime.fromtimestamp(seconds - 11644473600, timezone.utc)
    return stamp.strftime('%Y-%m-%dT%H:%M:%S') + f'.{fraction:07d}Z'


def _validated_process_chain(sample, expected_pid, anchor=None):
    """Validate kernel observations, including exact creation times, not PID alone."""
    if (sample['snapshot_complete'] is not True or type(sample['snapshot_count']) is not int
            or not 0 <= sample['snapshot_count'] <= MAX_PROCESS_SNAPSHOT):
        raise ValueError('PROCESS_SNAPSHOT_INCOMPLETE')
    parent, root, candidates = sample['parent'], sample['root'], sample['descendants']
    for item in (parent, root, *candidates):
        if (any(type(item.get(key)) is not int or item[key] <= 0
                for key in ('pid', 'parent_pid', 'creation_filetime'))
                or type(item.get('image')) is not str or not 0 < len(item['image']) <= 32768):
            raise ValueError('PROCESS_IDENTITY_UNAVAILABLE')
        _filetime_utc(item['creation_filetime'])
    key = (root['pid'], root['creation_filetime'])
    if (root['pid'] != expected_pid or root['parent_pid'] != parent['pid'] or parent['pid'] != os.getpid()
            or root['creation_filetime'] < parent['creation_filetime'] or root['pid'] == parent['pid']
            or key != (sample['root_handle_pid'], sample['root_handle_creation_filetime'])
            or anchor is not None and anchor != key):
        raise ValueError('PROCESS_ROOT_IDENTITY_MISMATCH')
    if len(candidates) > MAX_PROCESS_CHAIN - 1:
        raise ValueError('PROCESS_CHAIN_LIMIT')
    chain, pending, seen, ignored = [root], list(candidates), {parent['pid'], root['pid']}, 0
    while pending:
        ready = [item for item in pending if item['parent_pid'] in {p['pid'] for p in chain}]
        if not ready:
            raise ValueError('PROCESS_PARENT_CHAIN_INCOMPLETE')
        for item in ready:
            pending.remove(item)
            if item['pid'] in seen:
                raise ValueError('PROCESS_DUPLICATE_IDENTITY')
            seen.add(item['pid'])
            previous = next(p for p in chain if p['pid'] == item['parent_pid'])
            if item['creation_filetime'] < previous['creation_filetime']:
                ignored += 1  # This older PID association is not this parent's child.
            else:
                chain.append(item)
    return dict(parent=parent, chain=chain, anchor=key, older_parent_links_ignored=ignored)


def _read_windows_processes(child):
    """Local read-only kernel queries; no shell, WMI, audit setting or child launch."""
    if os.name != 'nt':
        raise OSError('WINDOWS_PROCESS_OBSERVATION_UNAVAILABLE')
    import ctypes as ct
    from ctypes import wintypes as w
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    ntdll = ct.WinDLL('ntdll', use_last_error=True)

    class Entry(ct.Structure):
        _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD),
            ('heap', ct.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
            ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD), ('exe', w.WCHAR * 260)]

    class Basic(ct.Structure):
        _fields_ = [('exit_status', w.LONG), ('peb', ct.c_void_p),
                   ('affinity', ct.c_size_t), ('base_priority', w.LONG),
                   ('pid', ct.c_size_t), ('parent', ct.c_size_t)]

    signatures = {
        'CreateToolhelp32Snapshot': ([w.DWORD, w.DWORD], w.HANDLE),
        'Process32FirstW': ([w.HANDLE, ct.POINTER(Entry)], w.BOOL),
        'Process32NextW': ([w.HANDLE, ct.POINTER(Entry)], w.BOOL),
        'OpenProcess': ([w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
        'GetProcessId': ([w.HANDLE], w.DWORD), 'CloseHandle': ([w.HANDLE], w.BOOL),
        'GetProcessTimes': ([w.HANDLE] + [ct.POINTER(w.FILETIME)] * 4, w.BOOL),
        'QueryFullProcessImageNameW': ([w.HANDLE, w.DWORD, w.LPWSTR, ct.POINTER(w.DWORD)], w.BOOL),
    }
    for name, (args, result) in signatures.items():
        fn = getattr(kernel, name); fn.argtypes, fn.restype = args, result
    basic = ntdll.NtQueryInformationProcess
    basic.argtypes = [w.HANDLE, w.ULONG, ct.c_void_p, w.ULONG, ct.POINTER(w.ULONG)]
    basic.restype = w.LONG

    def identity(handle, pid):
        info, length = Basic(), w.ULONG()
        times = [w.FILETIME() for _ in range(4)]
        path, size = ct.create_unicode_buffer(32768), w.DWORD(32768)
        if (kernel.GetProcessId(handle) != pid or basic(handle, 0, ct.byref(info), ct.sizeof(info), ct.byref(length)) < 0
                or length.value != ct.sizeof(info) or info.pid != pid
                or not kernel.GetProcessTimes(handle, *(ct.byref(t) for t in times))
                or not kernel.QueryFullProcessImageNameW(handle, 0, path, ct.byref(size))):
            raise OSError('PROCESS_IDENTITY_QUERY_FAILED')
        return dict(pid=pid, parent_pid=info.parent,
            creation_filetime=(times[0].dwHighDateTime << 32) | times[0].dwLowDateTime, image=path.value)

    def opened_identity(pid):
        handle = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION, never terminate/write.
        if not handle:
            raise OSError('PROCESS_IDENTITY_ACCESS_FAILED')
        try:
            return identity(handle, pid)
        finally:
            if not kernel.CloseHandle(handle):
                raise OSError('PROCESS_QUERY_HANDLE_CLOSE_FAILED')

    root = identity(int(child._handle), child.pid)  # Borrow this exact Popen handle; never close it.
    parent = opened_identity(os.getpid())
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot in (None, ct.c_void_p(-1).value):
        raise OSError('PROCESS_SNAPSHOT_FAILED')
    rows = {}
    try:
        entry = Entry(); entry.size = ct.sizeof(entry)
        more = kernel.Process32FirstW(snapshot, ct.byref(entry))
        while more:
            if len(rows) >= MAX_PROCESS_SNAPSHOT or entry.pid in rows:
                raise OSError('PROCESS_SNAPSHOT_LIMIT')
            rows[entry.pid] = entry.parent
            more = kernel.Process32NextW(snapshot, ct.byref(entry))
        if ct.get_last_error() != 18:  # ERROR_NO_MORE_FILES is the sole successful end.
            raise OSError('PROCESS_SNAPSHOT_INCOMPLETE')
    finally:
        if not kernel.CloseHandle(snapshot):
            raise OSError('PROCESS_SNAPSHOT_HANDLE_CLOSE_FAILED')
    descendants, frontier, seen = [], [root], {root['pid']}
    while frontier:
        next_level = []
        for previous in frontier:
            for pid, ppid in rows.items():
                if ppid != previous['pid'] or pid in seen:
                    continue
                if len(descendants) >= MAX_PROCESS_CHAIN - 1:
                    raise OSError('PROCESS_CHAIN_LIMIT')
                item = opened_identity(pid)
                if item['parent_pid'] != ppid:
                    raise OSError('PROCESS_PARENT_IDENTITY_CHANGED')
                seen.add(pid); descendants.append(item)
                if item['creation_filetime'] >= previous['creation_filetime']:
                    next_level.append(item)
        frontier = next_level
    return dict(parent=parent, root=root, root_handle_pid=child.pid,
        root_handle_creation_filetime=root['creation_filetime'], descendants=descendants,
        snapshot_count=len(rows), snapshot_complete=True)


class _ProcessObservation:
    """Bounded best-effort identity evidence, with no execution authority."""
    def __init__(self, child, owner):
        self.child, self.owner, self.pid = child, owner, child.pid
        self.anchor = self.result = None
        self.attempts, self.failed, self.stopped, self.started = 0, False, True, False
        self.stop_event, self.thread = Event(), None
        self.observed_at = None
        self.popen_observed_at = datetime.now(timezone.utc).isoformat()
        self.sample()

    def error(self, code):
        self.failed = True
        try:
            self.owner.note_diagnostic_error(code)
        except BaseException:
            pass  # An observer failure must never replace the child exception.

    def sample(self):
        if self.failed or self.attempts >= MAX_PROCESS_SAMPLES:
            return
        self.attempts += 1
        try:
            value = _validated_process_chain(_read_windows_processes(self.child), self.pid, self.anchor)
            self.anchor, self.result = value['anchor'], value
            self.observed_at = datetime.now(timezone.utc).isoformat()
        except BaseException:
            self.error('PROCESS_OBSERVATION_FAILED')

    def start(self):
        if self.started:
            return
        self.started = True
        if self.failed or self.result is not None and len(self.result['chain']) > 1:
            return
        self.sample()  # The launcher may have created its native child since Popen returned.
        if self.failed or self.result is None or len(self.result['chain']) > 1:
            return
        def watch():
            try:
                while self.attempts < MAX_PROCESS_SAMPLES and not self.stop_event.wait(0.05):
                    self.sample()
                    if self.failed or self.result is not None and len(self.result['chain']) > 1:
                        break
            finally:
                if self.stop_event.is_set():
                    self.child = None
        try:
            self.thread = Thread(target=watch, name='fr42-parent-process-observer', daemon=True)
            self.stopped = False
            self.thread.start()
        except BaseException:
            self.error('PROCESS_OBSERVER_START_FAILED')
            if self.thread is not None and self.thread.ident is None and not self.thread.is_alive():
                self.thread = None
                self.stopped = True

    def stop(self):
        self.stop_event.set()
        try:
            if self.thread is not None:
                self.thread.join(0.25)
            self.stopped = self.thread is None or not self.thread.is_alive()
            if self.stopped:
                self.child = None
            else:
                self.error('PROCESS_OBSERVER_JOIN_UNCONFIRMED')
        except BaseException:
            self.stopped = False
            self.error('PROCESS_OBSERVER_JOIN_UNCONFIRMED')

    def document(self):
        def projected(item):
            return {key: item[key] for key in ('pid', 'parent_pid', 'creation_filetime')} | {
                'creation_utc': _filetime_utc(item['creation_filetime']),
                'image': _source(item['image'], self.owner.source_roots)}
        value = self.result
        verified = value is not None and not self.failed
        chain = [] if value is None else [projected(item) for item in value['chain']]
        # A verified relationship does not make an arbitrary descendant the worker.
        # The known Windows venv form is one launcher and exactly one base-Python
        # child. Ambiguous branches and unknown images remain explicitly unknown.
        worker = 'unknown'
        if (verified and len(chain) == 2 and chain[1]['parent_pid'] == chain[0]['pid']
                and chain[0]['image'] == {'root': 'runtime', 'relative_source': 'Scripts/python.exe'}
                and chain[1]['image'] == {'root': 'python_base', 'relative_source': 'python.exe'}):
            worker = chain[1]
        return dict(popen_pid=self.pid, api_parent='unknown' if value is None else projected(value['parent']),
            popen_observed_at_utc=self.popen_observed_at, observed_at_utc=self.observed_at,
            chain=chain, lineage_verified=verified,
            launcher_child_observed=verified and len(chain) > 1,
            worker_identity=worker, complete=verified and worker != 'unknown' and self.stopped,
            sample_attempts=self.attempts, sample_limit=MAX_PROCESS_SAMPLES,
            sample_limit_reached=self.attempts >= MAX_PROCESS_SAMPLES, snapshot_limit=MAX_PROCESS_SNAPSHOT,
            chain_limit=MAX_PROCESS_CHAIN, older_parent_links_ignored=0 if value is None else value['older_parent_links_ignored'],
            observer_stopped=self.stopped, child_reference_cleared=self.child is None,
            scope='observed process lineage only; not worker-stage or model-completion proof')


class _ObservedChild:
    def __init__(self, child, owner):
        self._child, self._owner = child, owner
        self.process_observation = None
        try:
            self.process_observation = _ProcessObservation(child, owner)
        except BaseException:
            self.diagnostic_failure('PROCESS_OBSERVATION_FAILED')

    def diagnostic_failure(self, code):
        try:
            self._owner.note_diagnostic_error(code)
        except BaseException:
            pass

    def __getattr__(self, name):
        return getattr(self._child, name)

    def communicate(self, *args, **kwargs):
        # Return the original tuple and re-raise the original exception object.
        outcome = None
        try:
            if self.process_observation is not None:
                try:
                    self.process_observation.start()
                except BaseException:
                    self.process_observation.failed = True
                    self.diagnostic_failure('PROCESS_OBSERVER_START_FAILED')
            outcome = self._child.communicate(*args, **kwargs)
            return outcome
        finally:
            if self.process_observation is not None:
                try:
                    self.process_observation.stop()
                except BaseException:
                    self.process_observation.failed = True
                    self.process_observation.stopped = False
                    self.diagnostic_failure('PROCESS_OBSERVER_JOIN_UNCONFIRMED')
            try:
                observed = {'returncode': self._child.returncode,
                            'exit_status': project_exit_status(self._child.returncode),
                            'pipes': {name: ('not_piped' if getattr(self._child, name) is None
                                           else 'closed' if getattr(self._child, name).closed else 'open')
                                      for name in ('stdin', 'stdout', 'stderr')}}
                if outcome is not None:
                    stdout, stderr = outcome
                    observed.update(stdout_characters=len(stdout), stderr_characters=len(stderr),
                                    stderr_projection=project_stderr(stderr, self._owner.source_roots))
                self._owner.observe_transport(observed)
            except BaseException:
                self.diagnostic_failure('TRANSPORT_OBSERVATION_FAILED')


def write_diagnostic(directory, identity, document):
    """One exclusive file per server execution ID; no overwrite or symlinks."""
    execution_id = identity['execution_id']
    if (not isinstance(execution_id, str) or str(UUID(execution_id)) != execution_id
            or any(document.get(key) != identity.get(key) for key in ('execution_id', 'input_revision', 'pin_sha256'))):
        raise ValueError('DIAGNOSTIC_DOCUMENT_IDENTITY_MISMATCH')
    raw = json.dumps(document, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise ValueError('DIAGNOSTIC_SIZE_LIMIT')
    directory = Path(directory)
    for node in (directory, *directory.parents):
        if node.is_symlink() or (hasattr(node, 'is_junction') and node.is_junction()):
            raise ValueError('DIAGNOSTIC_PATH_REDIRECTED')
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / (identity['execution_id'] + '.json')).open('xb') as output:
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())


class DiagnosticPreviewProcess(PreviewProcess):
    def __init__(self, root, *, candidate_policy, identity_reader, directory):
        self._observed_child = None
        self._process_observation = None
        self._popen_pid = None
        self.transport_observations = []
        self.diagnostic_errors = []
        self.diagnostic_errors_truncated = False
        super().__init__(root, candidate_policy=candidate_policy)
        self.identity_reader, self.directory = identity_reader, Path(directory)
        self.source_roots = {'runtime': self.root / '.fr3-provider-inference/runtime',
                             'python_base': Path(sys.base_prefix),
                             'development': self.root, 'original': self.root.parent / 'fyp'}

    @property
    def child(self):
        return self._observed_child

    @child.setter
    def child(self, value):
        if value is not None:
            self._popen_pid = value.pid
        self._observed_child = None if value is None else _ObservedChild(value, self)
        if value is not None:
            self._process_observation = self._observed_child.process_observation

    def note_diagnostic_error(self, code):
        if len(self.diagnostic_errors) < 8:
            self.diagnostic_errors.append(code)
        else:
            self.diagnostic_errors_truncated = True

    def observe_transport(self, observation):
        if len(self.transport_observations) < MAX_TRANSPORT_CALLS:
            self.transport_observations.append(observation)
        else:
            self.note_diagnostic_error('TRANSPORT_OBSERVATION_LIMIT')

    def _identity(self, pin):
        value = self.identity_reader()
        execution_id, revision = value['execution_id'], value['revision']
        if (not isinstance(execution_id, str) or str(UUID(execution_id)) != execution_id
                or not isinstance(revision, str) or not _HEX.fullmatch(revision)):
            raise ValueError('DIAGNOSTIC_JOB_IDENTITY_INVALID')
        held = value.get('version_pin')
        if pin is not None and (not isinstance(pin, dict) or not _HEX.fullmatch(pin.get('pin_sha256', ''))
                                or not isinstance(held, dict) or held.get('pin_sha256') != pin['pin_sha256']):
            raise ValueError('DIAGNOSTIC_PIN_IDENTITY_MISMATCH')
        if pin is None and held is not None:
            raise ValueError('DIAGNOSTIC_PIN_IDENTITY_MISMATCH')
        return {'execution_id': execution_id, 'input_revision': revision,
                'pin_sha256': None if pin is None else pin['pin_sha256']}

    def __call__(self, evidence, *, version_pin=None):
        identity, original = None, None
        record_start = len(self.records)
        self.transport_observations = []
        self.diagnostic_errors = []
        self.diagnostic_errors_truncated = False
        self._process_observation = None
        self._popen_pid = None
        try:
            identity = self._identity(version_pin)
        except Exception:
            self.note_diagnostic_error('JOB_IDENTITY_OBSERVATION_FAILED')
        try:
            return super().__call__(evidence, version_pin=version_pin)
        except BaseException as error:
            original = error
            raise
        finally:
            try:
                # Never associate a preceding job's record after a pre-record refusal.
                record = self.records[-1] if len(self.records) == record_start + 1 else {}
                if identity is not None:
                    document = {'schema_version': 'fr42-parent-worker-diagnostic-v1', **identity,
                                'recorded_at_utc': datetime.now(timezone.utc).isoformat(),
                                'parent_failed': original is not None,
                                'parent_error': None if original is None else _error(original),
                                'original_error': _error(record['original_error']) if 'original_error' in record else None,
                                'parent_failure_code': _code(record.get('failure')),
                                'transport': self.transport_observations,
                                'process_observation': {'popen_pid': self._popen_pid or 'unknown', 'lineage_verified': False}
                                    if self._process_observation is None else self._process_observation.document(),
                                'worker_error': project_stderr(record.get('worker_diagnostic'), self.source_roots),
                                'cleanup': {'parent_confirmed': record.get('cleanup_confirmed'),
                                            'child_reference_cleared': self.child is None,
                                            'active_call_ended': self._active is False,
                                            'temporary_directory_reference_cleared': self._folder is None,
                                            'errors': [_error(e) for e in record.get('cleanup_errors', [])[:8]],
                                            'errors_truncated': len(record.get('cleanup_errors', [])) > 8},
                                'observation_errors': self.diagnostic_errors,
                                'observation_errors_truncated': self.diagnostic_errors_truncated}
                    write_diagnostic(self.directory, identity, document)
            except Exception:
                self.note_diagnostic_error('DIAGNOSTIC_PERSISTENCE_FAILED')


def attach_parent_diagnostics(app, root):
    """Only the explicit three-job host calls this, with no new env/HTTP option."""
    service = app.state.development_preview
    original = service.runner
    if original is None:
        return app
    if type(original) is not PreviewProcess or original.child is not None or original.records:
        raise ValueError('DIAGNOSTIC_RUNNER_MUST_BE_UNUSED_PARENT')

    def identity():
        with service._lock:
            job = service.active
            return {} if job is None else {key: job.get(key) for key in ('execution_id', 'revision', 'version_pin')}

    service.runner = DiagnosticPreviewProcess(root, candidate_policy=original.candidate_policy,
        identity_reader=identity, directory=Path(root) / '.runtime/fr42-ab-parent-diagnostics')
    original.close()
    return app
