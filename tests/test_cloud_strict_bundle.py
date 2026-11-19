import base64
import hashlib
from io import BytesIO
import json
import tarfile

import pytest

from cloud_strict_bundle import (
    BUNDLE_FILE_ENV, BUNDLE_SHA256_ENV, INVENTORY, INVENTORY_SCHEMA, MANIFEST, restore_strict_bundle,
)
from fyp_replay_api.strict_release_config import CONFIG_ENV


def package(monkeypatch, tmp_path, *, extra=None, correct_inventory=True):
    files = {MANIFEST: b'{}', 'evidence/history.sqlite': b'archived evidence'}
    inventory = {name: {'sha256': hashlib.sha256(raw).hexdigest(), 'size_bytes': len(raw)}
                 for name, raw in files.items()}
    if not correct_inventory:
        inventory.pop(MANIFEST)
    files[INVENTORY] = json.dumps({'schema_version': INVENTORY_SCHEMA, 'files': inventory}).encode()
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode='w:xz') as archive:
        for name, raw in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(raw)
            archive.addfile(member, BytesIO(raw))
        if extra is not None:
            archive.addfile(extra)
    compressed = stream.getvalue()
    digest = hashlib.sha256(compressed).hexdigest()
    secret = tmp_path / 'strict-forecast.tar.xz.b64'
    secret.write_bytes(base64.b64encode(compressed) + b'\n')
    state = tmp_path / 'state'
    manifest = state / 'strict-forecast' / digest / MANIFEST
    monkeypatch.setenv(BUNDLE_FILE_ENV, str(secret))
    monkeypatch.setenv(BUNDLE_SHA256_ENV, digest)
    monkeypatch.setenv(CONFIG_ENV, str(manifest))
    return state, manifest, secret


def test_restores_and_checks_existing_files_before_reuse(monkeypatch, tmp_path):
    state, manifest, _ = package(monkeypatch, tmp_path)
    assert restore_strict_bundle(state) == manifest
    original = manifest.parent / 'evidence/history.sqlite'
    assert original.read_bytes() == b'archived evidence'
    assert restore_strict_bundle(state) == manifest
    original.write_bytes(b'modified evidence')
    with pytest.raises(ValueError, match='STRICT_BUNDLE_RESTORED_FILES_MISMATCH'):
        restore_strict_bundle(state)
    assert original.read_bytes() == b'modified evidence'


def test_rejects_a_valid_base64_secret_with_the_wrong_digest(monkeypatch, tmp_path):
    state, manifest, secret = package(monkeypatch, tmp_path)
    secret.write_bytes(base64.b64encode(b'wrong compressed bytes'))
    with pytest.raises(ValueError, match='STRICT_BUNDLE_SHA256_MISMATCH'):
        restore_strict_bundle(state)
    assert not manifest.parent.exists()


def test_requires_config_to_point_to_the_pinned_restore(monkeypatch, tmp_path):
    state, _, _ = package(monkeypatch, tmp_path)
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / MANIFEST))
    with pytest.raises(ValueError, match='STRICT_BUNDLE_MANIFEST_PATH_INVALID'):
        restore_strict_bundle(state)
    assert not state.exists()


def test_rejects_missing_inventory_entries(monkeypatch, tmp_path):
    state, manifest, _ = package(monkeypatch, tmp_path, correct_inventory=False)
    with pytest.raises(ValueError, match='STRICT_BUNDLE_ARCHIVE_INVALID'):
        restore_strict_bundle(state)
    assert not manifest.parent.exists()


@pytest.mark.parametrize('name,kind', [('../outside', tarfile.REGTYPE), ('link', tarfile.SYMTYPE)])
def test_rejects_escaping_paths_and_links(monkeypatch, tmp_path, name, kind):
    member = tarfile.TarInfo(name)
    member.type = kind
    member.linkname = 'elsewhere' if kind == tarfile.SYMTYPE else ''
    state, manifest, _ = package(monkeypatch, tmp_path, extra=member)
    with pytest.raises(ValueError, match='STRICT_BUNDLE_ARCHIVE_INVALID'):
        restore_strict_bundle(state)
    assert not manifest.parent.exists()
