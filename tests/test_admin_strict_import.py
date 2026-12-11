"""Check that reading the archive has no side effects and only protected requests import."""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from fyp_replay_api import admin_strict_import as routes
from fyp_replay_api.admin_auth import COOKIE_NAME, Identity, SessionStore
from fyp_replay_api.source_archive import SourceArchiveError


def test_archive_import_requires_explicit_bounded_same_origin_admin_upload(monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    sessions = SessionStore()
    origin = 'https://testserver'
    headers = {'Origin': origin, 'X-FYP-Admin': '1', 'Content-Type': 'application/zip'}
    app.state.auth = SimpleNamespace(settings=SimpleNamespace(frontend_origin=origin), sessions=sessions)
    imports = []

    def accept(data, *, verifier=None):
        assert verifier is None
        if data == b'bad':
            raise SourceArchiveError('SOURCE_CAPTURE_PROOF_UNTRUSTED')
        imports.append(data)
        return {'already_accepted': len(imports) > 1}

    app.state.season_archives = SimpleNamespace(status=lambda: {'completed_matches': 100}, import_archive=accept)
    monkeypatch.setattr(routes, 'MAX_UPLOAD_BYTES', 8)
    path = '/api/v1/admin/strict-collections'
    with TestClient(app, base_url=origin) as client:
        assert client.get(path).status_code == 401
        assert client.post(path, headers=headers, content=b'ZIP').status_code == 401
        client.cookies.set(COOKIE_NAME, sessions.create(Identity('viewer', 'user')))
        assert client.get(path).status_code == 403
        assert client.post(path, headers=headers, content=b'ZIP').status_code == 403
        client.cookies.set(COOKIE_NAME, sessions.create(Identity('admin', 'admin')))
        assert client.get(path).json() == {'completed_matches': 100}
        for header, value in [('Origin','https://other.example'), ('X-FYP-Admin',''), ('Content-Type','application/json')]:
            assert client.post(path, headers={**headers, header: value}, content=b'ZIP').status_code == 403
        assert client.post(path+'?source=/local/path', headers=headers, content=b'ZIP').status_code == 400
        assert client.post(path, headers=headers, content=b'').status_code == 400
        assert client.post(path, headers=headers, content=b'123456789').status_code == 413
        assert client.post(path, headers=headers, content=iter([b'12345', b'6789'])).status_code == 413
        rejected = client.post(path, headers=headers, content=b'bad')
        assert rejected.status_code == 409 and rejected.json()['error'] == 'SOURCE_CAPTURE_PROOF_UNTRUSTED'
        assert not imports
        assert client.post(path, headers=headers, content=b'ZIP').json() == {'already_accepted': False}
        assert client.post(path, headers=headers, content=b'ZIP').json() == {'already_accepted': True}
        assert imports == [b'ZIP', b'ZIP']
        del app.state.season_archives
        assert client.get(path).status_code == 404


def test_enrolled_collector_import_checks_signature_body_and_time():
    import hashlib
    import time
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    app = FastAPI()
    app.include_router(routes.router)
    key = Ed25519PrivateKey.generate()
    calls = []
    wakes = []
    second_key = Ed25519PrivateKey.generate()
    def accept(raw, *, verifier):
        calls.append((raw, verifier.key.public_bytes_raw()))
        return {'already_accepted': len(calls) > 1}
    verifiers = [SimpleNamespace(key=k.public_key()) for k in (key, second_key)]
    app.state.season_archives = SimpleNamespace(
        upload_verifiers=[(verifier, verifier) for verifier in verifiers], import_archive=accept)
    app.state.forecast_jobs = SimpleNamespace(archive_accepted=lambda: wakes.append(True))
    url = '/api/v1/admin/strict-collections/collector'
    raw = b'collection'
    digest = hashlib.sha256(raw).hexdigest()
    def headers(stamp, signer):
        stamp = str(stamp)
        return {'Content-Type': 'application/zip', 'X-FYP-Observed-At': stamp,
                'X-FYP-Package-Sha256': digest,
                'X-FYP-Collector-Signature': signer.sign(routes.upload_statement(stamp, digest)).hex()}
    now = int(time.time())
    with TestClient(app) as client:
        assert client.post(url, content=raw, headers=headers(now-400, key)).status_code == 403
        assert client.post(url, content=raw, headers=headers(now, Ed25519PrivateKey.generate())).status_code == 403
        assert client.post(url, content=b'changed', headers=headers(now, key)).status_code == 400
        assert not calls and not wakes
        for signer in (key, second_key):
            assert client.post(url, content=raw, headers=headers(now, signer)).status_code == 200
        assert calls == [(raw, k.public_key().public_bytes_raw()) for k in (key, second_key)] and wakes == [True]
