"""Authoritative immutable SHAP retention for the hosted demonstration.

Original SavedShapService owns computation and every binding, explanation and
cleanup check. Neon owns publication. Local files are a validated working cache
and are never used as evidence of a committed result on their own.
"""
import os
from pathlib import Path
import tempfile
from threading import Lock

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from fyp_replay_api.controlled_models import canonical, digest
from fyp_replay_api.saved_shap import (
    MAX_RESULT, SavedShapService, read_json, safe_path,
)
from fyp_replay_api.saved_shap_binding import Unavailable, record_binding, require


class NeonSavedShapService(SavedShapService):
    def __init__(self, root=None, *, database, **options):
        super().__init__(root, **options)
        self.database = database
        self._publication_lock = Lock()

    @staticmethod
    def _store_error():
        return Unavailable('CLOUD_SHAP_STORE_UNAVAILABLE')

    def _discard(self, path):
        if path is not None:
            safe_path(path).unlink(missing_ok=True)

    def _validated_document(self, document, content_sha256, record, task, binding):
        require(type(document) is dict and document.get('content_sha256') == content_sha256,
                'EXPLANATION_RETENTION_CHANGED')
        require(document.get('schema_version') == 'saved-shap-retention-v1'
                and digest(document['content']) == content_sha256,
                'EXPLANATION_RETENTION_CHANGED')
        require(document['content']['binding'] == binding,
                'CLOUD_SHAP_BINDING_CONFLICT')
        raw = canonical(document)
        require(len(raw) <= MAX_RESULT, 'EVIDENCE_TOO_LARGE')
        directory = safe_path(self.directory)
        directory.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(prefix='neon-validate-', suffix='.json',
                                             dir=directory, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            explanation = self._read(temporary, record, task, binding)
            return raw, explanation
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _install(self, path, raw):
        path = safe_path(path)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(prefix='neon-hydrate-', suffix='.json',
                                             dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _hydrate(self, record, task, binding, path):
        try:
            with self.database.connect() as connection:
                connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                row = connection.execute(
                    'SELECT content_sha256, document FROM fr3_preview.saved_shap_results '
                    'WHERE binding_sha256=%s', (digest(binding),),
                ).fetchone()
        except Exception:
            raise self._store_error() from None
        if row is None:
            self._discard(path)
            return False
        raw, _ = self._validated_document(row[1], row[0], record, task, binding)
        self._install(path, raw)
        return True

    def _publish(self, document, record, task, binding, history, publish_guard):
        self._validated_document(document, document['content_sha256'], record, task, binding)
        try:
            with self.database.connect() as connection:
                row = connection.execute(
                    'INSERT INTO fr3_preview.saved_shap_results '
                    '(binding_sha256, content_sha256, document) VALUES (%s,%s,%s) '
                    'ON CONFLICT (binding_sha256) DO NOTHING '
                    'RETURNING content_sha256, document',
                    (digest(binding), document['content_sha256'], Jsonb(document)),
                ).fetchone()
                if row is None:
                    row = connection.execute(
                        'SELECT content_sha256, document FROM fr3_preview.saved_shap_results '
                        'WHERE binding_sha256=%s', (digest(binding),),
                    ).fetchone()
                require(row is not None, 'CLOUD_SHAP_STORE_CONFLICT')
                raw, explanation = self._validated_document(row[1], row[0], record, task, binding)
                require(record_binding(history.detail(record['record_id']), task,
                                       binding['background_sha256']) == binding,
                        'SAVED_RECORD_BINDING_MISMATCH')
                require(not self.closed, 'SAVED_SHAP_DISABLED')
                publish_guard()
            # Connection context exit commits before the result can be returned.
            return raw, explanation
        except (HTTPException, Unavailable):
            raise
        except Exception:
            raise self._store_error() from None

    def status(self, record_id, task, history):
        response = self._base(record_id, task, history)
        if response['state'] == 'disabled':
            return response
        if not self._publication_lock.acquire(blocking=False):
            response['reason_code'] = 'SHAP_BUSY'
            return response
        try:
            record, _, _, _, binding, path = self._scope(record_id, task, history)
            if self._hydrate(record, task, binding, path):
                response.update(state='available', reason_code=None,
                                explanation=self._read(path, record, task, binding))
        except Exception as error:
            response['reason_code'] = self._reason(error)
        finally:
            self._publication_lock.release()
        return response

    def compute(self, record_id, task, history, *, publish_guard=lambda: None):
        response = self._base(record_id, task, history)
        if response['state'] == 'disabled':
            return response
        if not self.authorized:
            response.update(reason_code='SAVED_SHAP_NOT_AUTHORIZED', compute_enabled=False)
            return response
        if not self._publication_lock.acquire(blocking=False):
            response['reason_code'] = 'SHAP_BUSY'
            return response
        pending_path = None
        try:
            record, _, _, _, binding, path = self._scope(record_id, task, history)
            if self._hydrate(record, task, binding, path):
                return super().compute(record_id, task, history, publish_guard=publish_guard)
            pending_path = path
            computed = super().compute(record_id, task, history, publish_guard=publish_guard)
            if computed['state'] != 'available':
                self._discard(pending_path)
                return computed
            document = read_json(path, MAX_RESULT)
            raw, explanation = self._publish(document, record, task, binding, history, publish_guard)
            self._install(path, raw)
            response.update(state='available', reason_code=None, explanation=explanation)
            pending_path = None
        except HTTPException:
            self._discard(pending_path)
            raise
        except Exception as error:
            self._discard(pending_path)
            response['reason_code'] = self._reason(error)
        finally:
            self._publication_lock.release()
        return response
