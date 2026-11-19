"""Restore a pinned strict forecast archive before starting the hosted service."""
import base64
import hashlib
from io import BytesIO
import lzma
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import tarfile
from tempfile import TemporaryDirectory

from fyp_replay_api.saved_shap_binding import strict_json
from fyp_replay_api.strict_release_config import CONFIG_ENV


BUNDLE_FILE_ENV = 'FYP_STRICT_FORECAST_BUNDLE_FILE'
BUNDLE_SHA256_ENV = 'FYP_STRICT_FORECAST_BUNDLE_SHA256'
MANIFEST = 'strict-forecast.json'
INVENTORY = 'bundle-files.sha256.json'
INVENTORY_SCHEMA = 'strict-forecast-bundle-files-v1'
MAX_SECRET_BYTES = 1_000_000  # Render applies this limit across the service's Secret Files.
MAX_RESTORED_BYTES = 64 * 1024 * 1024
MAX_FILES = 512
_SHA256 = re.compile(r'[0-9a-f]{64}')
_PATH_PART = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._-]*')


def _file_identity(path):
    with path.open('rb') as stream:
        return {'sha256': hashlib.file_digest(stream, 'sha256').hexdigest(),
                'size_bytes': path.stat().st_size}


def _read_bundle(path, expected):
    try:
        with path.open('rb') as stream:
            encoded = stream.read(MAX_SECRET_BYTES + 1)
        if not encoded or len(encoded) > MAX_SECRET_BYTES:
            raise ValueError
        compressed = base64.b64decode(encoded.strip(), validate=True)
    except (OSError, ValueError) as error:
        raise ValueError('STRICT_BUNDLE_FILE_INVALID') from error
    if hashlib.sha256(compressed).hexdigest() != expected:
        raise ValueError('STRICT_BUNDLE_SHA256_MISMATCH')
    return compressed


def _extract_bundle(compressed, staging):
    paths, seen = {}, set()
    total = 0
    try:
        with tarfile.open(fileobj=BytesIO(compressed), mode='r:xz') as archive:
            for member in archive:
                path = PurePosixPath(member.name)
                fold = member.name.casefold()
                if (
                    member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE)
                    or not path.parts or path.as_posix() != member.name
                    or any(_PATH_PART.fullmatch(part) is None or part.endswith('.') for part in path.parts)
                    or PureWindowsPath(member.name).is_reserved()
                    or fold in seen or len(seen) >= MAX_FILES
                    or member.size < 0 or total + member.size > MAX_RESTORED_BYTES
                ):
                    raise ValueError
                total += member.size
                seen.add(fold)
                target = staging.joinpath(*path.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open('xb') as destination:
                    shutil.copyfileobj(source, destination)
                paths[member.name] = _file_identity(target)
        inventory = strict_json((staging / INVENTORY).read_bytes())
        expected = {name: identity for name, identity in paths.items() if name != INVENTORY}
        if MANIFEST not in expected or inventory != {'schema_version': INVENTORY_SCHEMA, 'files': expected}:
            raise ValueError
    except (OSError, EOFError, lzma.LZMAError, tarfile.TarError, ValueError) as error:
        raise ValueError('STRICT_BUNDLE_ARCHIVE_INVALID') from error
    return paths


def _verify_restored(root, expected):
    if root.is_symlink() or not root.is_dir():
        raise ValueError('STRICT_BUNDLE_RESTORED_FILES_MISMATCH')
    observed = {}
    try:
        for path in root.rglob('*'):
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                raise ValueError
            if not path.is_dir():
                relative = path.relative_to(root).as_posix()
                if relative not in expected or not path.is_file():
                    raise ValueError
                # Check length before opening an unexpected large file.
                if path.stat().st_size != expected[relative]['size_bytes']:
                    raise ValueError
                observed[relative] = _file_identity(path)
        if observed != expected:
            raise ValueError
    except (OSError, ValueError) as error:
        raise ValueError('STRICT_BUNDLE_RESTORED_FILES_MISMATCH') from error


def restore_strict_bundle(state_directory):
    """Restore to a content-addressed directory, or verify an existing restore."""
    file = os.environ.get(BUNDLE_FILE_ENV)
    expected = os.environ.get(BUNDLE_SHA256_ENV)
    if file is None and expected is None:
        return None
    config = os.environ.get(CONFIG_ENV)
    if not file or not Path(file).is_absolute() or not expected or not _SHA256.fullmatch(expected):
        raise ValueError('STRICT_BUNDLE_CONFIGURATION_INVALID')
    state = state_directory.resolve()
    root = state / 'strict-forecast' / expected
    manifest = root / MANIFEST
    if (
        not config or not Path(config).is_absolute() or Path(config).resolve() != manifest
        or not root.resolve().is_relative_to(state)
    ):
        raise ValueError('STRICT_BUNDLE_MANIFEST_PATH_INVALID')
    compressed = _read_bundle(Path(file), expected)
    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.restore-', dir=root.parent) as temp:
        staging = Path(temp) / 'archive'
        staging.mkdir()
        files = _extract_bundle(compressed, staging)
        if not root.exists():
            try:
                staging.rename(root)
            except OSError:
                if not root.exists():
                    raise
        _verify_restored(root, files)
    return manifest
