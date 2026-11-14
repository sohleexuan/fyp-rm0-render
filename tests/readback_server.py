"""Loopback-only saved-record server used by the process restart regression."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'development/apps/replay-api/src'), str(ROOT / 'fyp/src'),
               str(ROOT.parents[2] / '.nfr4/venv/Lib/site-packages'), str(ROOT / 'tests')]

from fastapi import FastAPI, HTTPException, Request
import uvicorn
from conftest import LocalDatabase
from fyp_replay_api.admin_auth import Identity, require_admin
from fyp_replay_api.development_history import HistoryService, router
from fyp_replay_api.development_history_db import PreviewStore


def create_app(database, token):
    app = FastAPI()
    app.state.development_history = HistoryService(False, PreviewStore(database), read_enabled=True)

    def test_admin(request: Request):
        if request.headers.get('X-Local-Test-Token') != token:
            raise HTTPException(401)
        return Identity('local-restart-test', 'admin')

    app.dependency_overrides[require_admin] = test_admin
    app.include_router(router)
    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--database-port', type=int, required=True)
    parser.add_argument('--database-name', required=True)
    parser.add_argument('--cluster-name', required=True)
    parser.add_argument('--token', required=True)
    args = parser.parse_args()
    database = LocalDatabase(args.database_port, args.database_name, args.cluster_name)
    uvicorn.run(create_app(database, args.token), host='127.0.0.1', port=args.port,
                log_level='warning')
