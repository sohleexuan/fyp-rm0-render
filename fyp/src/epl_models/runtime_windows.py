"""Fixed Windows identity, mutex and durable no-replace publication primitives.

Absolute paths stay process-local. Only volume/file identifiers leave this layer.
Handles pin every existing component for the lifetime of an inspection lease.
"""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from pathlib import Path
import hashlib
import re
from types import MappingProxyType
from ctypes import WinDLL as _WinDLL
from ctypes import Structure, POINTER, byref, sizeof, create_unicode_buffer, WinError, get_last_error
from ctypes import c_ubyte, c_ulonglong, c_void_p
from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR, LPWSTR, FILETIME


# Fixed system DLL and exports, loaded only from System32. No caller dispatcher.
_kernel32 = _WinDLL('kernel32.dll', use_last_error=True, winmode=0x00000800)
_kernel32.CreateFileW.argtypes = (LPCWSTR, DWORD, DWORD, c_void_p, DWORD, DWORD, HANDLE)
_kernel32.CreateFileW.restype = HANDLE
_kernel32.CloseHandle.argtypes = (HANDLE,)
_kernel32.CloseHandle.restype = BOOL
_kernel32.GetFileInformationByHandle.argtypes = (HANDLE, c_void_p)
_kernel32.GetFileInformationByHandle.restype = BOOL
_kernel32.GetFileInformationByHandleEx.argtypes = (HANDLE, DWORD, c_void_p, DWORD)
_kernel32.GetFileInformationByHandleEx.restype = BOOL
_kernel32.GetFinalPathNameByHandleW.argtypes = (HANDLE, LPWSTR, DWORD, DWORD)
_kernel32.GetFinalPathNameByHandleW.restype = DWORD
_kernel32.GetDriveTypeW.argtypes = (LPCWSTR,)
_kernel32.GetDriveTypeW.restype = DWORD
_kernel32.CreateMutexW.argtypes = (c_void_p, BOOL, LPCWSTR)
_kernel32.CreateMutexW.restype = HANDLE
_kernel32.WaitForSingleObject.argtypes = (HANDLE, DWORD)
_kernel32.WaitForSingleObject.restype = DWORD
_kernel32.ReleaseMutex.argtypes = (HANDLE,)
_kernel32.ReleaseMutex.restype = BOOL
_kernel32.FlushFileBuffers.argtypes = (HANDLE,)
_kernel32.FlushFileBuffers.restype = BOOL
_kernel32.SetFileInformationByHandle.argtypes = (HANDLE, DWORD, c_void_p, DWORD)
_kernel32.SetFileInformationByHandle.restype = BOOL


class _FileInfo(Structure):
    _fields_ = [('attributes', DWORD), ('creation', FILETIME), ('access', FILETIME),
                ('write', FILETIME), ('volume', DWORD), ('size_high', DWORD),
                ('size_low', DWORD), ('links', DWORD), ('index_high', DWORD), ('index_low', DWORD)]


class _FileId(Structure):
    _fields_ = [('volume', c_ulonglong), ('identifier', c_ubyte * 16)]


class _FileRenameInfo(Structure):
    # Native alignment; BOOLEAN is one byte. The zero-length tail supplies the
    # native FileName offset without imposing a fixed filename capacity.
    _fields_ = [('replace', c_ubyte), ('root', HANDLE), ('length', DWORD),
                ('filename', c_ubyte * 0)]


def _rename_buffer(destination):
    destination = _path(destination)
    encoded = str(destination).encode('utf-16-le')
    if '\x00' in str(destination) or len(encoded) > 0xFFFFFFFF - _FileRenameInfo.filename.offset:
        raise ValueError('Invalid Windows rename destination')
    buffer = (c_ubyte * (_FileRenameInfo.filename.offset + len(encoded) + 2))()
    header = _FileRenameInfo.from_buffer(buffer)
    header.replace = 0
    header.root = None
    header.length = len(encoded)
    buffer[_FileRenameInfo.filename.offset:_FileRenameInfo.filename.offset + len(encoded)] = encoded
    return buffer


@dataclass(frozen=True)
class _Inspection:
    identity: MappingProxyType
    final_path: Path


def validate_run_id(value):
    if (type(value) is not str or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value) is None
            or re.fullmatch(r'(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])', value)):
        raise ValueError('Unsafe run ID')
    return value


def _path(value):
    raw = str(value)
    path = Path(value)
    if (not path.is_absolute() or re.fullmatch('[A-Za-z]:', path.drive) is None
            or raw.startswith('\\\\') or '/' in raw or any(p in ('.', '..') for p in raw.split('\\'))
            or any(p.endswith(('.', ' ')) or ':' in p
                   or re.fullmatch(r'(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', p)
                   for p in path.parts[1:])):
        raise ValueError('Unsafe or ambiguous Windows path')
    if _kernel32.GetDriveTypeW(path.anchor) != 3:
        raise ValueError('Local fixed volume required')
    return path


@contextmanager
def _handle(path):
    # READ_ATTRIBUTES, share READ/WRITE but not DELETE; open the reparse point itself.
    handle = _kernel32.CreateFileW(str(path), 0x80, 3, None, 3, 0x02200000, None)
    if handle == c_void_p(-1).value: raise WinError()
    try:
        yield handle
    except BaseException as original:
        try:
            _close_handle(handle)
        except BaseException as cleanup:
            _raise_body_with_cleanup(original, [cleanup])
        raise
    else:
        _close_handle(handle)


def _close_handle(handle):
    if not _kernel32.CloseHandle(handle):
        # use_last_error=True stores the code in ctypes' thread-local copy.
        error = WinError(get_last_error())
        error.add_note('CloseHandle failed')
        raise error


def _raise_body_with_cleanup(original, failures):
    # Nested native contexts must accumulate, not replace, earlier causes.
    prior = original.__cause__
    if prior is not None:
        failures = [prior, *failures]
    raise original from BaseExceptionGroup('Windows lease cleanup failures', failures)


def _cleanup_mutex(handle, acquired):
    errors = []
    try:
        if acquired and not _kernel32.ReleaseMutex(handle):
            error = WinError(get_last_error())
            error.add_note('ReleaseMutex failed')
            errors.append(error)
    except BaseException as error:
        errors.append(error)
    try:
        _close_handle(handle)
    except BaseException as error:
        errors.append(error)
    if len(errors) == 1: raise errors[0]
    if errors: raise BaseExceptionGroup('Windows mutex cleanup failed', errors)


def _inspect(handle, path, directory, *, single_link=True):
    info = _FileInfo()
    if not _kernel32.GetFileInformationByHandle(handle, byref(info)): raise WinError()
    if info.attributes & 0x400: raise ValueError('Windows reparse point rejected')
    if bool(info.attributes & 0x10) != directory: raise ValueError('Wrong Windows path kind')
    if not directory and single_link and info.links != 1: raise ValueError('Windows hard-link rejected')
    identity = _FileId()
    if not _kernel32.GetFileInformationByHandleEx(handle, 18, byref(identity), sizeof(identity)): raise WinError()
    buffer = create_unicode_buffer(32768)
    size = _kernel32.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
    if not size: raise WinError()
    if size >= len(buffer) or not buffer.value.startswith('\\\\?\\'):
        raise ValueError('Unsupported final Windows path')
    final = Path(buffer.value[4:])
    if str(final).casefold() != str(path).casefold(): raise ValueError('Redirected Windows path')
    return _Inspection(MappingProxyType({'volume_serial_number': format(identity.volume, '016x'),
                                        'file_id': bytes(identity.identifier).hex()}), final)


@contextmanager
def _inspect_path(value, directory):
    path = _path(value)
    with ExitStack() as stack:
        for component in (*reversed(path.parents), path):
            handle = stack.enter_context(_handle(component))
            inspected = _inspect(handle, component, directory if component == path else True)
        yield inspected


def inspect_workspace(path):
    """Pin a local directory and every ancestor; reject redirected components."""
    return _inspect_path(path, True)


def inspect_regular_file(path):
    """Pin a regular, single-link file and every ancestor."""
    return _inspect_path(path, False)


class _ContentPin:
    """Opaque lifetime marker. Native handles stay in the issuing context only."""
    __slots__ = ()

    def __new__(cls):
        raise TypeError('Content pins are issued only by protected inspection')

    def __setattr__(self, name, value):
        raise TypeError('Immutable content pin')

    def __reduce_ex__(self, protocol):
        raise TypeError('Content pins cannot be serialized or cloned')

    def __copy__(self):
        raise TypeError('Content pins cannot be cloned')

    def __deepcopy__(self, memo):
        raise TypeError('Content pins cannot be cloned')


@contextmanager
def _pin_protected_content(label):
    # This exact private dependency consumes the existing root derivation.
    from .execution_environment import _protected_content_path
    path = _path(_protected_content_path(label))
    parents = []
    handle = None
    original = None
    traceback = None
    failures = []
    try:
        for component in reversed(path.parents):
            manager = _handle(component)
            parent = manager.__enter__()
            parents.append(manager)
            _inspect(parent, component, True)
        # READ_DATA | READ_ATTRIBUTES, share READ only; no inherited handle.
        handle = _kernel32.CreateFileW(str(path), 0x81, 1, None, 3, 0x02200000, None)
        if handle == c_void_p(-1).value:
            handle = None
            raise WinError(get_last_error())
        before = _inspect(handle, path, False, single_link=False)
        try:
            yield object.__new__(_ContentPin)
        except BaseException as error:
            original, traceback = error, error.__traceback__
        try:
            after = _inspect(handle, path, False, single_link=False)
            if after.identity != before.identity:
                raise ValueError('Protected content identity changed')
        except BaseException as error:
            failures.append(error)
    except BaseException as error:
        original, traceback = error, error.__traceback__
    finally:
        if handle is not None:
            try:
                _close_handle(handle)
            except BaseException as error:
                failures.append(error)
        for manager in reversed(parents):
            try:
                # Never let lower-level cleanup replace the body exception.
                manager.__exit__(None, None, None)
            except BaseException as error:
                failures.append(error)
    if original is not None:
        if failures:
            _raise_body_with_cleanup(original.with_traceback(traceback), failures)
        raise original.with_traceback(traceback)
    if len(failures) == 1:
        raise failures[0]
    if failures:
        raise BaseExceptionGroup('Content pin exit failures', failures)


@contextmanager
def workspace_mutex(workspace):
    if type(workspace) is not _Inspection: raise ValueError('Inspected workspace required')
    # A global namespace also excludes a second session on the trusted machine.
    key = workspace.identity['volume_serial_number'] + workspace.identity['file_id']
    name = 'Global\\EPLFinalTest-' + hashlib.sha256(key.encode('ascii')).hexdigest()
    handle = _kernel32.CreateMutexW(None, False, name)
    if not handle: raise WinError()
    acquired = False
    try:
        result = _kernel32.WaitForSingleObject(handle, 0)
        acquired = result in (0, 0x80)
        if result == 0xFFFFFFFF: raise WinError()
        if result != 0: raise RuntimeError('Workspace mutex unavailable or abandoned')
        yield
    except BaseException as original:
        try:
            _cleanup_mutex(handle, acquired)
        except BaseException as cleanup:
            _raise_body_with_cleanup(original, [cleanup])
        raise
    else:
        _cleanup_mutex(handle, acquired)


@contextmanager
def _publication_handle(path):
    # WRITE | DELETE | READ_ATTRIBUTES; share READ only. Keep this exact handle
    # through inspection, flush, rename and post-rename inspection.
    handle = _kernel32.CreateFileW(str(path), 0x40010080, 1, None, 3, 0x80200000, None)
    if handle == c_void_p(-1).value: raise WinError(get_last_error())
    try:
        yield handle
    except BaseException as original:
        try:
            _close_handle(handle)
        except OSError as cleanup:
            raise cleanup from original
        raise
    else:
        _close_handle(handle)


def _publish(source, destination):
    with _publication_handle(source) as handle:
        before = _inspect(handle, source, False)
        if not _kernel32.FlushFileBuffers(handle): raise WinError(get_last_error())
        buffer = _rename_buffer(destination)
        if not _kernel32.SetFileInformationByHandle(handle, 3, buffer, sizeof(buffer)):
            raise WinError(get_last_error())
        after = _inspect(handle, destination, False)
        if after.identity != before.identity:
            raise ValueError('Published file identity changed on retained handle')
    with inspect_regular_file(destination) as reopened:
        if reopened.identity != before.identity:
            raise ValueError('Published file identity changed after reopening')


def publish_new_file(source, destination):
    """Publish the inspected file object with a same-directory no-replace rename.

    Parent handles prevent redirection. A write-through source handle is flushed
    and retained through rename and identity verification. These operations do
    not establish power-loss durability on arbitrary storage/hardware; durability
    remains a separate verification concern. No rollback follows a successful
    rename if verification or cleanup later fails; leave the destination for review.
    """
    source, destination = _path(source), _path(destination)
    if source.parent != destination.parent or source == destination:
        raise ValueError('Publication must use distinct names in the same directory')
    with inspect_workspace(source.parent):
        _publish(source, destination)
